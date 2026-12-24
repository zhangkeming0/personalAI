"""Command-line entry point for skill-gate."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .behavioral import run_behavioral_eval
from .parser import discover_skill_dirs
from .reporters import (
    format_github_annotations,
    format_markdown_summary,
    format_sarif,
    format_terminal,
)
from .routing import detect_repo_collisions, evaluate_triggers
from .static_checks import evaluate_skill_static

TOOL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = TOOL_ROOT / "templates" / "skill-gate.json"


def _merge_private_config(base_cfg: dict[str, Any], cfg_dir: Path | None) -> dict[str, Any]:
    """Merge optional local gitignored privacy denylist (skill-gate.local.json or env)."""
    merged = dict(base_cfg)
    denylist = list(merged.get("privacy_denylist") or [])

    overlay_paths: list[Path] = []
    if cfg_dir is not None:
        overlay_paths.append(cfg_dir / "skill-gate.local.json")
    env_cfg = os.environ.get("SKILL_GATE_PRIVATE_CONFIG", "").strip()
    if env_cfg:
        overlay_paths.append(Path(env_cfg).expanduser())

    for opath in overlay_paths:
        if opath.is_file() and not opath.is_symlink():
            try:
                extra = json.loads(opath.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid private config {opath}: {exc}") from exc
            if isinstance(extra, dict):
                extra_deny = extra.get("privacy_denylist")
                if isinstance(extra_deny, list):
                    denylist.extend(extra_deny)

    if denylist:
        merged["privacy_denylist"] = denylist
    return merged


def _load_config(config_path: str | None, search_root: Path | None = None) -> dict[str, Any]:
    if config_path:
        explicit = Path(config_path)
        if not explicit.is_file():
            raise FileNotFoundError(f"Explicit config file not found: {explicit}")
        try:
            loaded = json.loads(explicit.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON in config file {explicit}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ValueError(f"Config root must be a JSON object: {explicit}")
        return _merge_private_config(loaded, explicit.resolve().parent)

    candidates: list[Path] = []
    if search_root:
        cur = search_root.resolve()
        for _ in range(5):
            candidates.append(cur / ".skill-gate.json")
            candidates.append(cur / "skill-gate.json")
            if (cur / ".git").exists() or cur.parent == cur:
                break
            cur = cur.parent
    candidates.append(DEFAULT_CONFIG_PATH)

    for cand in candidates:
        if cand.is_file():
            loaded = json.loads(cand.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return _merge_private_config(loaded, cand.resolve().parent)
    return {}


def cmd_check(args: argparse.Namespace) -> int:
    skill_dir = Path(args.target).resolve()
    if not (skill_dir / "SKILL.md").is_file():
        print(f"ERROR: No SKILL.md found in {skill_dir}", file=sys.stderr)
        return 2

    try:
        cfg = _load_config(args.config, skill_dir.parent)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.min_score is not None:
        cfg["min_score"] = args.min_score

    report = evaluate_skill_static(skill_dir, visibility=args.visibility, config=cfg)

    strict_hits = []
    if args.strict:
        strict_hits = [f for f in report.findings if f.severity.value in ("BLOCKER", "ERROR", "WARN")]
        if strict_hits:
            report.passed = False

    if args.format == "json":
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    elif args.format == "sarif":
        print(format_sarif([report]))
    elif args.format == "markdown":
        print(format_markdown_summary([report]))
    else:
        print(format_terminal(report))

    if args.github_annotations:
        ann = format_github_annotations([report])
        if ann:
            target_stream = sys.stderr if args.format in ("json", "sarif") else sys.stdout
            print(ann, file=target_stream)

    return 0 if report.passed else 1


def cmd_check_repo(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo).resolve()
    if not repo_root.is_dir():
        print(f"ERROR: Directory not found: {repo_root}", file=sys.stderr)
        return 2

    try:
        cfg = _load_config(args.config, repo_root)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.min_score is not None:
        cfg["min_score"] = args.min_score

    skill_dirs = discover_skill_dirs(repo_root)
    if not skill_dirs:
        print(f"No SKILL.md files found under {repo_root}", file=sys.stderr)
        return 2

    reports = [
        evaluate_skill_static(sd, visibility=args.visibility, config=cfg)
        for sd in skill_dirs
    ]
    collisions = (
        detect_repo_collisions(repo_root, threshold=args.collision_threshold)
        if not args.no_collisions
        else []
    )

    strict_hits: list[tuple[str, Any]] = []
    if args.strict:
        for r in reports:
            hits = [
                f for f in r.findings
                if f.severity.value in ("BLOCKER", "ERROR", "WARN")
            ]
            if hits:
                r.passed = False
                strict_hits.extend((r.skill_name, f) for f in hits)

    if args.format == "json":
        payload = {
            "repo": str(repo_root),
            "visibility": args.visibility,
            "total": len(reports),
            "passed": sum(1 for r in reports if r.passed),
            "failed": sum(1 for r in reports if not r.passed),
            "reports": [r.to_dict() for r in reports],
            "collisions": collisions,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif args.format == "sarif":
        print(format_sarif(reports, collisions=collisions))
    elif args.format == "markdown":
        print(format_markdown_summary(reports, collisions=collisions))
    else:
        passed_cnt = sum(1 for r in reports if r.passed)
        print("=" * 78)
        print(
            f"skill-gate check-repo | {repo_root} | visibility={args.visibility} | "
            f"{passed_cnt}/{len(reports)} passed"
        )
        print("-" * 78)
        print(f"{'SKILL':<34} {'ST':<5} {'SCORE':>6} {'GR':>3} {'LINES':>6} {'~TOK':>6} {'BLK':>4} {'FIND':>4}")
        print("-" * 78)
        for r in sorted(reports, key=lambda x: (x.passed, x.score)):
            st = "PASS" if r.passed else "FAIL"
            print(
                f"{r.skill_name[:33]:<34} {st:<5} {r.score:6.1f} {r.grade:>3} "
                f"{r.metrics.body_lines:6d} {r.metrics.est_body_tokens:6d} "
                f"{len(r.hard_blockers):4d} {len(r.findings):4d}"
            )
        if collisions:
            print("-" * 78)
            print(f"Tier 2 Inter-Skill Collisions (>= {args.collision_threshold:.2f}): {len(collisions)}")
            for c in collisions[:15]:
                print(
                    f"  [{c['severity']:<5}] {c['skill_a']} <-> {c['skill_b']}  sim={c['similarity']:.3f}"
                )
        print("=" * 78)

    if args.github_annotations:
        ann = format_github_annotations(reports)
        if ann:
            target_stream = sys.stderr if args.format in ("json", "sarif") else sys.stdout
            print(ann, file=target_stream)

    if strict_hits and args.format == "terminal":
        print("-" * 78)
        print(f"Strict gate blocks ({len(strict_hits)}) — --strict treats WARN as failure:")
        for skill_name, f in strict_hits:
            loc = f"{f.file}:{f.line}" if f.line else f.file
            print(f"  [{f.severity.value}] {skill_name} {f.rule_id} {loc}: {f.message}")

    if args.summary_file:
        sum_path = Path(args.summary_file)
        sum_path.parent.mkdir(parents=True, exist_ok=True)
        sum_path.write_text(
            format_markdown_summary(reports, collisions=collisions, strict=args.strict),
            encoding="utf-8",
        )

    if args.sarif_out:
        sarif_path = Path(args.sarif_out)
        sarif_path.parent.mkdir(parents=True, exist_ok=True)
        sarif_path.write_text(
            format_sarif(reports, collisions=collisions),
            encoding="utf-8",
        )

    any_failed = any(not r.passed for r in reports)
    if args.fail_on_collision and any(c["severity"] == "ERROR" for c in collisions):
        any_failed = True
    return 1 if any_failed else 0


def cmd_route_eval(args: argparse.Namespace) -> int:
    skill_dir = Path(args.target).resolve()
    if not (skill_dir / "SKILL.md").is_file():
        print(f"ERROR: No SKILL.md found in {skill_dir}", file=sys.stderr)
        return 2
    repo_root = Path(args.repo).resolve() if args.repo else None
    if repo_root is not None and not repo_root.is_dir():
        print(f"ERROR: --repo directory not found: {repo_root}", file=sys.stderr)
        return 2
    triggers_path = Path(args.triggers).resolve() if args.triggers else None

    try:
        result = evaluate_triggers(
            skill_dir=skill_dir,
            repo_root=repo_root,
            triggers_path=triggers_path,
            min_sim=args.min_sim,
            min_f1=args.min_f1,
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        st = "PASS" if result["passed"] else "FAIL"
        print("=" * 72)
        print(f"skill-gate route-eval | {result['skill_name']} [{st}]")
        print(f"Proof: {result['proof_level']}")
        print(
            f"Precision={result['precision']:.3f} | Recall={result['recall']:.3f} | "
            f"F1={result['f1']:.3f} (min {result['min_f1']:.2f}) | "
            f"Rank-1={result['rank1_accuracy']:.3f} | FP Rate={result['fp_rate']:.3f}"
        )
        print(f"Confusion: TP={result['tp']} FP={result['fp']} TN={result['tn']} FN={result['fn']} (catalog={result['catalog_size']})")
        if result["failures"]:
            print("-" * 72)
            print(f"Misrouted queries ({len(result['failures'])}):")
            for fl in result["failures"]:
                tag = "FP (overtrigger)" if not fl["expected"] else "FN (undertrigger)"
                print(
                    f"  [{tag}] {fl['query']!r} -> target={fl['target_score']:.3f}, "
                    f"top={fl['top_skill']}({fl['top_score']:.3f})"
                )
        print("=" * 72)
    return 0 if result["passed"] else 1


def cmd_eval(args: argparse.Namespace) -> int:
    skill_dir = Path(args.target).resolve()
    if not (skill_dir / "SKILL.md").is_file():
        print(f"ERROR: No SKILL.md found in {skill_dir}", file=sys.stderr)
        return 2
    evals_path = Path(args.evals).resolve() if args.evals else None
    replay_path = Path(args.replay).resolve() if args.replay else None
    holdout_path = Path(args.holdout).resolve() if args.holdout else None
    holdout_replay_path = Path(args.holdout_replay).resolve() if args.holdout_replay else None

    try:
        result = run_behavioral_eval(
            skill_dir=skill_dir,
            evals_path=evals_path,
            runner_cmd=args.runner_cmd,
            replay_path=replay_path,
            holdout_path=holdout_path,
            holdout_replay_path=holdout_replay_path,
            redacted=bool(args.redacted),
            max_generalization_gap=args.max_generalization_gap,
            model_id=args.model_id,
            temperature=args.temperature,
            runs=args.runs,
            k=args.k,
            min_lift=args.min_lift,
            max_neg_transfer=args.max_neg_transfer,
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        st = "PASS" if result["passed"] else "FAIL"
        tm = result["target_metrics"]
        nt = result["negative_transfer"]
        ef = result["efficiency"]
        ma = result["model_attribution"]
        print("=" * 74)
        print(f"skill-gate eval (Tier 3) | {result['skill_name']} [{st}]")
        print(f"Proof: {result['proof_level']}")
        print(
            f"Backend: model={ma['model_id']} T={ma['temperature']} runs={ma['runs_per_case']} "
            f"k={ma['k']} mode={ma['mode']}"
        )
        print("-" * 74)
        print(
            f"Target Skill Lift: baseline={tm['baseline_pass_rate']:.2%} -> "
            f"with_skill={tm['with_skill_pass_rate']:.2%} | "
            f"Δ={tm['skill_lift_abs']:+.2%} | g={tm['normalized_gain_g']:+.2%} | "
            f"mean pass^{ma['k']}={tm['mean_pass_pow_k']:.2%}"
        )
        print(
            f"Negative Transfer: non-target runs={nt['non_target_runs']} | "
            f"Δ={nt['delta']:+.2%} | regressed={nt['regressed']}"
        )
        print(
            f"Efficiency: avg_chars base={ef['avg_chars_baseline_pass']} "
            f"with_skill={ef['avg_chars_with_skill_pass']} | "
            f"false_efficiency_warning={ef['false_efficiency_warning']}"
        )
        if result.get("redacted"):
            print("Redaction: ENABLED (prompts, literal assertions & raw transcripts stripped)")
            for c in result["cases"]:
                if c.get("failed_assertion_types"):
                    hint = f" | hint={c['redacted_hint']}" if c.get("redacted_hint") else ""
                    print(
                        f"  [PROBE-FAIL] {c['id']} pass={c['with_skill_pass_rate']:.2%} "
                        f"failed_types={c['failed_assertion_types']}{hint}"
                    )
        if "holdout" in result:
            ho = result["holdout"]
            htm = ho["target_metrics"]
            hnt = ho["negative_transfer"]
            hst = "PASS" if ho["passed"] else "FAIL"
            print("-" * 74)
            print(
                f"Holdout Suite [{hst}]: baseline={htm['baseline_pass_rate']:.2%} -> "
                f"with_skill={htm['with_skill_pass_rate']:.2%} | "
                f"Δ={htm['skill_lift_abs']:+.2%} | neg_transfer={hnt['delta']:+.2%}"
            )
            print(
                f"Generalization Gap: {ho['generalization_gap']:+.2%} "
                f"(limit={ho['max_generalization_gap']:.2%}) | "
                f"overfit_warning={ho['overfit_warning']}"
            )
            if result.get("redacted"):
                for c in ho["cases"]:
                    if c.get("failed_assertion_types"):
                        hint = f" | hint={c['redacted_hint']}" if c.get("redacted_hint") else ""
                        print(
                            f"  [HOLDOUT-FAIL] {c['id']} pass={c['with_skill_pass_rate']:.2%} "
                            f"failed_types={c['failed_assertion_types']}{hint}"
                        )
        print("=" * 74)
    return 0 if result["passed"] else 1


def cmd_init_ci(args: argparse.Namespace) -> int:
    target_repo = Path(args.repo).resolve()
    target_repo.mkdir(parents=True, exist_ok=True)
    tpl = TOOL_ROOT / "templates"

    copies = [
        (tpl / "skill-gate.json", target_repo / ".skill-gate.json"),
        (tpl / "pre-commit", target_repo / ".githooks" / "pre-commit"),
    ]
    if args.provider in ("github", "all"):
        copies.append((tpl / "github-actions-skill-gate.yml", target_repo / ".github" / "workflows" / "skill-gate.yml"))
    if args.provider in ("gitlab", "all"):
        copies.append((tpl / "gitlab-ci-skill-gate.yml", target_repo / ".gitlab-ci.yml"))

    for src, dst in copies:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and not args.force:
            print(f"[SKIP] Exists (use --force to overwrite): {dst}")
            continue
        if dst.exists() and dst.name == ".gitlab-ci.yml":
            bak = dst.with_suffix(".yml.bak")
            shutil.copy2(dst, bak)
            print(f"[BACKUP] Saved existing {dst.name} to {bak}")
        shutil.copy2(src, dst)
        if dst.name == "pre-commit":
            dst.chmod(0o755)
        print(f"[WROTE] {dst}")

    if not (target_repo / "tools" / "skill-gate" / "skill-gate").exists():
        print(
            "\n[NOTE] tools/skill-gate is not yet vendored in this repo. Copy tools/skill-gate/ "
            "into the repository or export SKILL_GATE_BIN=/path/to/skill-gate before running hooks/CI."
        )
    print("\nEnable local Git pre-commit hook with:")
    print(f"  git -C {target_repo} config core.hooksPath .githooks")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="skill-gate",
        description="Standalone local gate & CI evaluation toolkit for Agent Skills (L1-L4).",
    )
    p.add_argument("--version", action="version", version=f"skill-gate {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    # check
    p_chk = sub.add_parser("check", help="Run Tier 1 static + security + privacy gate on one skill")
    p_chk.add_argument("target", help="Path to skill directory containing SKILL.md")
    p_chk.add_argument("--visibility", choices=("private", "public"), default="private")
    p_chk.add_argument("--min-score", type=float, default=None)
    p_chk.add_argument("--config", default=None, help="Path to .skill-gate.json")
    p_chk.add_argument("--format", choices=("terminal", "json", "sarif", "markdown"), default="terminal")
    p_chk.add_argument("--github-annotations", action="store_true")
    p_chk.add_argument("--strict", action="store_true", help="Fail on any WARN as well")
    p_chk.set_defaults(func=cmd_check)

    # check-repo
    p_repo = sub.add_parser("check-repo", help="Run Tier 1 + Tier 2 collision gate across a skill repository")
    p_repo.add_argument("repo", help="Path to root directory containing skills")
    p_repo.add_argument("--visibility", choices=("private", "public"), default="private")
    p_repo.add_argument("--min-score", type=float, default=None)
    p_repo.add_argument("--config", default=None)
    p_repo.add_argument("--format", choices=("terminal", "json", "sarif", "markdown"), default="terminal")
    p_repo.add_argument("--github-annotations", action="store_true")
    p_repo.add_argument("--summary-file", default=None, help="Write Markdown summary (e.g. $GITHUB_STEP_SUMMARY)")
    p_repo.add_argument("--sarif-out", default=None, help="Write SARIF 2.1.0 report to file (even when gate fails)")
    p_repo.add_argument("--strict", action="store_true", help="Fail on any WARN finding as well")
    p_repo.add_argument("--collision-threshold", type=float, default=0.55)
    p_repo.add_argument("--no-collisions", action="store_true")
    p_repo.add_argument("--fail-on-collision", action="store_true")
    p_repo.set_defaults(func=cmd_check_repo)

    # route-eval
    p_rt = sub.add_parser("route-eval", help="Run Tier 2 offline bilingual trigger routing evaluation")
    p_rt.add_argument("target", help="Path to target skill directory")
    p_rt.add_argument("--repo", default=None, help="Optional repo root to include competing neighbor skills")
    p_rt.add_argument("--triggers", default=None, help="Override path to triggers.json")
    p_rt.add_argument("--min-sim", type=float, default=0.04)
    p_rt.add_argument("--min-f1", type=float, default=0.80)
    p_rt.add_argument("--format", choices=("terminal", "json"), default="terminal")
    p_rt.set_defaults(func=cmd_route_eval)

    # eval
    p_ev = sub.add_parser("eval", help="Run Tier 3 behavioral A/B Skill Lift, negative transfer & pass^k eval")
    p_ev.add_argument("target", help="Path to target skill directory")
    p_ev.add_argument("--evals", default=None, help="Override path to evals.json")
    p_ev.add_argument("--runner-cmd", default=None, help="Shell command invoking agent/LLM harness")
    p_ev.add_argument("--replay", default=None, help="Path to saved replay transcripts JSON (offline CI)")
    p_ev.add_argument("--holdout", default=None, help="Optional holdout evals JSON (e.g. from $SKILL_OVERLAY_DIR)")
    p_ev.add_argument("--holdout-replay", default=None, help="Optional replay transcripts JSON for --holdout")
    p_ev.add_argument(
        "--redacted",
        action="store_true",
        help="Emit redacted probe report (strip prompts, literal assertion patterns & transcripts to prevent overfitting)",
    )
    p_ev.add_argument(
        "--max-generalization-gap",
        type=float,
        default=0.15,
        help="Threshold above which public vs holdout pass-rate drop triggers overfit_warning",
    )
    p_ev.add_argument("--model-id", default="unspecified-model")
    p_ev.add_argument("--temperature", type=float, default=0.0)
    p_ev.add_argument("--runs", type=int, default=1)
    p_ev.add_argument("--k", type=int, default=1)
    p_ev.add_argument("--min-lift", type=float, default=0.0)
    p_ev.add_argument("--max-neg-transfer", type=float, default=0.02)
    p_ev.add_argument("--format", choices=("terminal", "json"), default="terminal")
    p_ev.set_defaults(func=cmd_eval)

    # init-ci
    p_ci = sub.add_parser("init-ci", help="Scaffold .skill-gate.json, pre-commit hook & CI workflows into a repo")
    p_ci.add_argument("repo", help="Target git repo directory")
    p_ci.add_argument("--provider", choices=("github", "gitlab", "all"), default="all")
    p_ci.add_argument("--force", action="store_true")
    p_ci.set_defaults(func=cmd_init_ci)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
