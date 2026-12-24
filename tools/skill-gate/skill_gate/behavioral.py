"""Tier 3 behavioral evaluator: With-Skill vs Baseline A/B, Skill Lift, Negative Transfer & pass^k.

Supports two execution modes:
1. Live runner mode (`--runner-cmd`): invokes any local CLI/agent harness (e.g. claude,
   hermes, python wrapper, local Ollama/vLLM script) passing prompt & skill path via env vars:
   SKILL_GATE_PROMPT, SKILL_GATE_SKILL_MD (empty in baseline mode), SKILL_GATE_CASE_ID.
2. Replay / fixture verification mode (`--replay-dir` or embedded mock responses): replays
   saved model transcripts to deterministically compute Skill Lift, pass^k, and contract checks
   inside offline CI without spending API tokens.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any


def _resolve_safe_script_path(skill_dir: Path, script_rel: str) -> tuple[Path | None, str | None]:
    """Ensure assertion script resides strictly inside skill_dir with no symlinks or traversal."""
    if not script_rel or not script_rel.strip():
        return None, "empty script path"
    rel_p = Path(script_rel)
    if rel_p.is_absolute() or ".." in rel_p.parts:
        return None, f"script path escapes skill directory: {script_rel}"
    skill_root = skill_dir.resolve()
    cur = skill_dir
    for part in rel_p.parts:
        cur = cur / part
        if cur.is_symlink():
            return None, f"refusing symlink in script path: {script_rel}"
    resolved = cur.resolve()
    try:
        resolved.relative_to(skill_root)
    except ValueError:
        return None, f"script path escapes skill directory: {script_rel}"
    if not resolved.is_file():
        return None, f"script not found: {script_rel}"
    return resolved, None


def grade_assertion(output: str, assertion: dict[str, Any], skill_dir: Path) -> tuple[bool, str]:
    """Evaluate a single deterministic assertion against an agent output."""
    atype = assertion.get("type", "")
    try:
        if atype == "contains":
            val = str(assertion["value"])
            ok = val in output
            return ok, f"contains({val!r}) -> {ok}"

        if atype == "not_contains":
            val = str(assertion["value"])
            ok = val not in output
            return ok, f"not_contains({val!r}) -> {ok}"

        if atype == "regex":
            pat = str(assertion["pattern"])
            ok = re.search(pat, output, re.MULTILINE | re.DOTALL) is not None
            return ok, f"regex({pat!r}) -> {ok}"

        if atype == "not_regex":
            pat = str(assertion["pattern"])
            ok = re.search(pat, output, re.MULTILINE | re.DOTALL) is None
            return ok, f"not_regex({pat!r}) -> {ok}"

        if atype == "match_count":
            pat = str(assertion["pattern"])
            cnt = len(re.findall(pat, output, re.MULTILINE))
            lo = int(assertion.get("min", 0))
            hi = int(assertion.get("max", 10**9))
            ok = lo <= cnt <= hi
            return ok, f"match_count({pat!r})={cnt} in [{lo}, {hi}] -> {ok}"

        if atype == "max_chars":
            limit = int(assertion["value"])
            ok = len(output) <= limit
            return ok, f"len={len(output)} <= {limit} -> {ok}"

        if atype == "min_chars":
            limit = int(assertion["value"])
            ok = len(output) >= limit
            return ok, f"len={len(output)} >= {limit} -> {ok}"

        if atype == "script":
            script_rel = str(assertion["path"])
            script_path, err = _resolve_safe_script_path(skill_dir, script_rel)
            if err or script_path is None:
                return False, err or f"invalid script path: {script_rel}"
            extra_args = [str(a) for a in assertion.get("args", [])]
            try:
                proc = subprocess.run(
                    ["python3", str(script_path), *extra_args],
                    input=output,
                    text=True,
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
            except (subprocess.TimeoutExpired, OSError) as exc:
                return False, f"script({script_rel}) -> False ({exc})"
            ok = proc.returncode == 0
            msg = proc.stdout.strip() or proc.stderr.strip() or f"exit={proc.returncode}"
            return ok, f"script({script_rel}) -> {ok} ({msg[:120]})"
    except (KeyError, re.error, ValueError, TypeError) as exc:
        return False, f"invalid assertion ({atype}): {exc}"

    return False, f"Unknown assertion type: {atype}"


def compute_pass_pow_k(n: int, c: int, k: int) -> float:
    """Compute pass^k = (c / n)^k (self-consistency probability across k independent runs)."""
    if n <= 0 or k <= 0:
        return 0.0
    p = c / float(n)
    return p ** k


def compute_pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased pass@k estimator: 1 - C(n-c, k) / C(n, k)."""
    if n <= 0 or k <= 0 or k > n:
        return 0.0
    if n - c < k:
        return 1.0
    return 1.0 - (math.comb(n - c, k) / math.comb(n, k))


def _invoke_runner(
    runner_cmd: str,
    prompt: str,
    skill_md_path: Path | None,
    case_id: str,
    run_idx: int,
    timeout_sec: int = 120,
) -> tuple[str, float]:
    env = os.environ.copy()
    env["SKILL_GATE_PROMPT"] = prompt
    env["SKILL_GATE_SKILL_MD"] = str(skill_md_path) if skill_md_path else ""
    env["SKILL_GATE_MODE"] = "with_skill" if skill_md_path else "baseline"
    env["SKILL_GATE_CASE_ID"] = case_id
    env["SKILL_GATE_RUN_IDX"] = str(run_idx)

    argv = shlex.split(runner_cmd)
    t0 = time.monotonic()
    proc = subprocess.run(
        argv,
        input=prompt,
        text=True,
        capture_output=True,
        env=env,
        timeout=timeout_sec,
        check=False,
    )
    elapsed = time.monotonic() - t0
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(f"Runner failed (exit={proc.returncode}): {proc.stderr[:300]}")
    return proc.stdout, elapsed


def _evaluate_suite_cases(
    *,
    skill_dir: Path,
    cases: list[dict[str, Any]],
    runner_cmd: str | None,
    replay_data: dict[str, Any],
    runs: int,
    k: int,
    min_lift: float,
    max_neg_transfer: float,
    redacted: bool = False,
) -> dict[str, Any]:
    skill_md = skill_dir / "SKILL.md"
    target_with = target_base = target_total = 0
    nontarget_with = nontarget_base = nontarget_total = 0
    chars_with_pass = 0
    chars_base_pass = 0
    chars_with_fail = 0
    with_pass_runs = base_pass_runs = with_fail_runs = 0

    case_reports: list[dict[str, Any]] = []

    for case in cases:
        cid = str(case["id"])
        prompt = str(case["prompt"])
        is_nontarget = bool(case.get("non_target", False))
        assertions = case.get("assertions", [])

        base_passes = 0
        with_passes = 0
        base_details: list[dict[str, Any]] = []
        with_details: list[dict[str, Any]] = []
        failed_assertion_types: list[str] = []

        for r_idx in range(runs):
            if runner_cmd:
                b_out, b_sec = _invoke_runner(runner_cmd, prompt, None, cid, r_idx)
                w_out, w_sec = _invoke_runner(runner_cmd, prompt, skill_md, cid, r_idx)
            else:
                if cid not in replay_data or not isinstance(replay_data[cid], dict):
                    raise ValueError(f"Replay fixture missing case entry: {cid!r}")
                entry = replay_data[cid]
                b_list = entry.get("baseline")
                w_list = entry.get("with_skill")
                if isinstance(b_list, str):
                    b_out = b_list
                elif isinstance(b_list, list) and r_idx < len(b_list):
                    b_out = str(b_list[r_idx])
                else:
                    raise ValueError(
                        f"Replay fixture case {cid!r} missing baseline run {r_idx} (requires >= {runs} runs)"
                    )
                if isinstance(w_list, str):
                    w_out = w_list
                elif isinstance(w_list, list) and r_idx < len(w_list):
                    w_out = str(w_list[r_idx])
                else:
                    raise ValueError(
                        f"Replay fixture case {cid!r} missing with_skill run {r_idx} (requires >= {runs} runs)"
                    )
                b_sec = w_sec = 0.0

            b_res = [grade_assertion(b_out, a, skill_dir) for a in assertions]
            w_res = [grade_assertion(w_out, a, skill_dir) for a in assertions]
            b_ok = all(ok for ok, _ in b_res) if assertions else True
            w_ok = all(ok for ok, _ in w_res) if assertions else True

            if b_ok:
                base_passes += 1
                chars_base_pass += len(b_out)
                base_pass_runs += 1
            if w_ok:
                with_passes += 1
                chars_with_pass += len(w_out)
                with_pass_runs += 1
            else:
                chars_with_fail += len(w_out)
                with_fail_runs += 1
                for assertion, (ok, _) in zip(assertions, w_res):
                    if not ok:
                        atype = str(assertion.get("type", "unknown"))
                        if atype not in failed_assertion_types:
                            failed_assertion_types.append(atype)

            if not redacted:
                base_details.append({"run": r_idx, "passed": b_ok, "chars": len(b_out), "sec": round(b_sec, 2), "checks": [m for _, m in b_res]})
                with_details.append({"run": r_idx, "passed": w_ok, "chars": len(w_out), "sec": round(w_sec, 2), "checks": [m for _, m in w_res]})

        if is_nontarget:
            nontarget_total += runs
            nontarget_base += base_passes
            nontarget_with += with_passes
        else:
            target_total += runs
            target_base += base_passes
            target_with += with_passes

        if redacted:
            report_entry: dict[str, Any] = {
                "id": cid,
                "non_target": is_nontarget,
                "baseline_pass_rate": round(base_passes / runs, 4),
                "with_skill_pass_rate": round(with_passes / runs, 4),
                "pass_at_k": round(compute_pass_at_k(runs, with_passes, min(k, runs)), 4),
                "pass_pow_k": round(compute_pass_pow_k(runs, with_passes, min(k, runs)), 4),
                "failed_assertion_types": failed_assertion_types,
            }
            if isinstance(case.get("category"), str) and case["category"].strip():
                report_entry["category"] = case["category"].strip()
            if isinstance(case.get("tags"), list):
                report_entry["tags"] = [str(t) for t in case["tags"]]
            if failed_assertion_types and isinstance(case.get("redacted_hint"), str) and case["redacted_hint"].strip():
                report_entry["redacted_hint"] = case["redacted_hint"].strip()
            case_reports.append(report_entry)
        else:
            case_reports.append(
                {
                    "id": cid,
                    "non_target": is_nontarget,
                    "baseline_pass_rate": round(base_passes / runs, 4),
                    "with_skill_pass_rate": round(with_passes / runs, 4),
                    "pass_at_k": round(compute_pass_at_k(runs, with_passes, min(k, runs)), 4),
                    "pass_pow_k": round(compute_pass_pow_k(runs, with_passes, min(k, runs)), 4),
                    "baseline_runs": base_details,
                    "with_skill_runs": with_details,
                }
            )

    p_base = target_base / target_total if target_total > 0 else 0.0
    p_with = target_with / target_total if target_total > 0 else 0.0
    skill_lift = p_with - p_base
    norm_gain = (skill_lift / (1.0 - p_base)) if p_base < 1.0 else (0.0 if skill_lift == 0 else skill_lift)

    nt_base = nontarget_base / nontarget_total if nontarget_total > 0 else 1.0
    nt_with = nontarget_with / nontarget_total if nontarget_total > 0 else 1.0
    neg_transfer_delta = nt_with - nt_base  # < 0 means regression

    avg_chars_with_pass = chars_with_pass / with_pass_runs if with_pass_runs else 0.0
    avg_chars_base_pass = chars_base_pass / base_pass_runs if base_pass_runs else 0.0
    avg_chars_with_fail = chars_with_fail / with_fail_runs if with_fail_runs else 0.0

    # Upskill "false efficiency" warning: failing runs look shorter/cheaper than passing runs
    false_efficiency_warning = (
        with_fail_runs > 0 and avg_chars_with_fail < avg_chars_with_pass * 0.65
    )

    mean_pass_pow_k = (
        sum(c["pass_pow_k"] for c in case_reports if not c["non_target"])
        / max(1, sum(1 for c in case_reports if not c["non_target"]))
    )

    passed = (skill_lift >= min_lift) and (neg_transfer_delta >= -max_neg_transfer)

    return {
        "target_metrics": {
            "baseline_pass_rate": round(p_base, 4),
            "with_skill_pass_rate": round(p_with, 4),
            "skill_lift_abs": round(skill_lift, 4),
            "normalized_gain_g": round(norm_gain, 4),
            "mean_pass_pow_k": round(mean_pass_pow_k, 4),
        },
        "negative_transfer": {
            "non_target_runs": nontarget_total,
            "baseline_pass_rate": round(nt_base, 4),
            "with_skill_pass_rate": round(nt_with, 4),
            "delta": round(neg_transfer_delta, 4),
            "regressed": neg_transfer_delta < -max_neg_transfer,
        },
        "efficiency": {
            "avg_chars_baseline_pass": round(avg_chars_base_pass, 1),
            "avg_chars_with_skill_pass": round(avg_chars_with_pass, 1),
            "char_overhead_ratio": round(
                (avg_chars_with_pass - avg_chars_base_pass) / avg_chars_base_pass, 4
            )
            if avg_chars_base_pass > 0
            else None,
            "false_efficiency_warning": false_efficiency_warning,
        },
        "passed": passed,
        "cases": case_reports,
    }


def _load_cases(epath: Path) -> list[dict[str, Any]]:
    if not epath.is_file():
        raise FileNotFoundError(f"Behavioral eval suite not found: {epath}")
    suite = json.loads(epath.read_text(encoding="utf-8"))
    if isinstance(suite, list):
        cases: list[dict[str, Any]] = suite
    elif isinstance(suite, dict):
        cases = list(suite.get("cases") or [])
    else:
        raise ValueError(f"Invalid evals.json root type: {type(suite).__name__}")
    if not cases:
        raise ValueError(f"Behavioral eval suite has no test cases: {epath}")
    if not any(not bool(c.get("non_target", False)) for c in cases):
        raise ValueError(f"Behavioral eval suite must contain at least one target case: {epath}")
    return cases


def _load_replay(replay_path: Path) -> dict[str, Any]:
    if not replay_path.is_file():
        raise FileNotFoundError(f"Replay fixture not found: {replay_path}")
    loaded_replay = json.loads(replay_path.read_text(encoding="utf-8"))
    if not isinstance(loaded_replay, dict):
        raise ValueError(f"Replay fixture must be a JSON object: {replay_path}")
    return loaded_replay


def run_behavioral_eval(
    skill_dir: Path,
    evals_path: Path | None = None,
    runner_cmd: str | None = None,
    replay_path: Path | None = None,
    holdout_path: Path | None = None,
    holdout_replay_path: Path | None = None,
    redacted: bool = False,
    max_generalization_gap: float = 0.15,
    model_id: str = "unspecified-model",
    temperature: float = 0.0,
    runs: int = 1,
    k: int = 1,
    min_lift: float = 0.0,
    max_neg_transfer: float = 0.02,
) -> dict[str, Any]:
    """Execute Tier 3 With-Skill vs Baseline behavioral evaluation (with optional holdout & redaction)."""
    if runs < 1:
        raise ValueError(f"--runs must be >= 1, got {runs}")
    if k < 1:
        raise ValueError(f"--k must be >= 1, got {k}")
    if k > runs:
        raise ValueError(f"--k ({k}) must be <= --runs ({runs})")
    if runner_cmd and (replay_path is not None or holdout_replay_path is not None):
        raise ValueError("Cannot specify both --runner-cmd and --replay/--holdout-replay simultaneously.")
    if holdout_replay_path is not None and holdout_path is None:
        raise ValueError("--holdout-replay requires --holdout to be specified.")

    epath = evals_path or (skill_dir / "evals" / "evals.json")
    cases = _load_cases(epath)

    replay_data: dict[str, Any] = {}
    if replay_path is not None:
        replay_data = _load_replay(replay_path)
    elif runner_cmd is None:
        raise ValueError("Must provide either --runner-cmd or --replay for Tier 3 behavioral eval.")

    primary = _evaluate_suite_cases(
        skill_dir=skill_dir,
        cases=cases,
        runner_cmd=runner_cmd,
        replay_data=replay_data,
        runs=runs,
        k=k,
        min_lift=min_lift,
        max_neg_transfer=max_neg_transfer,
        redacted=redacted,
    )

    result: dict[str, Any] = {
        "skill_name": skill_dir.name,
        "proof_level": "L4:verified (reproducible deterministic grader over live/replay runs)",
        "redacted": redacted,
        "model_attribution": {
            "model_id": model_id,
            "temperature": temperature,
            "runs_per_case": runs,
            "k": min(k, runs),
            "mode": "live_runner" if runner_cmd else "replay_fixture",
        },
        "target_metrics": primary["target_metrics"],
        "negative_transfer": primary["negative_transfer"],
        "efficiency": primary["efficiency"],
        "passed": primary["passed"],
        "cases": primary["cases"],
    }

    if holdout_path is not None:
        h_cases = _load_cases(holdout_path)
        if runner_cmd is None:
            if holdout_replay_path is None:
                raise ValueError("Offline replay mode with --holdout requires --holdout-replay.")
            h_replay = _load_replay(holdout_replay_path)
        else:
            h_replay = {}

        holdout_res = _evaluate_suite_cases(
            skill_dir=skill_dir,
            cases=h_cases,
            runner_cmd=runner_cmd,
            replay_data=h_replay,
            runs=runs,
            k=k,
            min_lift=min_lift,
            max_neg_transfer=max_neg_transfer,
            redacted=True if redacted else False,
        )
        gen_gap = round(
            primary["target_metrics"]["with_skill_pass_rate"]
            - holdout_res["target_metrics"]["with_skill_pass_rate"],
            4,
        )
        overfit_warning = gen_gap > max_generalization_gap
        result["holdout"] = {
            "target_metrics": holdout_res["target_metrics"],
            "negative_transfer": holdout_res["negative_transfer"],
            "efficiency": holdout_res["efficiency"],
            "generalization_gap": gen_gap,
            "max_generalization_gap": max_generalization_gap,
            "overfit_warning": overfit_warning,
            "passed": holdout_res["passed"],
            "cases": holdout_res["cases"],
        }
        result["passed"] = bool(primary["passed"] and holdout_res["passed"])

    return result
