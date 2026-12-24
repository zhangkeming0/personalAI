#!/usr/bin/env python3
"""Zero-dependency persistent decision history ledger for Agent Skills.

Implements a lightweight JSONL decision tuple inspired by SkillHone's
Persistent Decision History: h_t = (diagnosis, revision, evidence, outcome),
stored at `<skill-dir>/evals/decisions.jsonl` (with optional private overlay
records at `$SKILL_OVERLAY_DIR/<skill-name>/decisions.jsonl`).

Subcommands:
  record  Validate and atomically append a decision record to JSONL.
  query   Display rejected alternatives first (anti-repeat brief) + recent decisions.
  verify  Strictly validate all lines in a decisions.jsonl ledger.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

ALLOWED_OUTCOMES = ("accept", "revise", "reject", "defer")
ALLOWED_ROOT_CAUSES = ("trigger", "instruction", "script", "overlay", "obsolete", "design")
REQUIRED_STR_FIELDS = ("id", "diagnosis", "revision", "evidence", "outcome")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")


def resolve_ledger_path(skill_dir: Path | None, file_path: Path | None) -> Path:
    if file_path is not None:
        return file_path
    if skill_dir is not None:
        return skill_dir / "evals" / "decisions.jsonl"
    raise ValueError("Specify either --skill-dir or --file")


def _assert_no_symlink_in_path(target: Path) -> None:
    """Refuse writing through a symlink target or symlinked evals parent."""
    if target.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {target}")
    if target.parent.is_symlink():
        raise ValueError(f"Refusing to write inside symlinked directory: {target.parent}")


def _atomic_write_text(target: Path, content: str) -> None:
    _assert_no_symlink_in_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _assert_no_symlink_in_path(target)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def validate_record(rec: Any, line_no: int = 0) -> list[str]:
    prefix = f"line {line_no}: " if line_no > 0 else ""
    if not isinstance(rec, dict):
        return [f"{prefix}record must be a JSON object"]

    errors: list[str] = []
    for key in REQUIRED_STR_FIELDS:
        val = rec.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{prefix}missing or empty required string field {key!r}")

    rid = rec.get("id")
    if isinstance(rid, str) and rid.strip() and not ID_RE.match(rid.strip()):
        errors.append(f"{prefix}invalid id format {rid!r}")

    outcome = rec.get("outcome")
    if isinstance(outcome, str) and outcome.strip() and outcome.strip().lower() not in ALLOWED_OUTCOMES:
        errors.append(f"{prefix}invalid outcome {outcome!r}; expected one of {list(ALLOWED_OUTCOMES)}")

    if "root_cause" in rec and rec["root_cause"] is not None:
        rc = rec["root_cause"]
        if not isinstance(rc, str) or rc.strip().lower() not in ALLOWED_ROOT_CAUSES:
            errors.append(f"{prefix}invalid root_cause {rc!r}; expected one of {list(ALLOWED_ROOT_CAUSES)}")

    if "rejected_alternatives" in rec and rec["rejected_alternatives"] is not None:
        alts = rec["rejected_alternatives"]
        if not isinstance(alts, list) or not all(isinstance(a, str) and a.strip() for a in alts):
            errors.append(f"{prefix}'rejected_alternatives' must be a list of non-empty strings")

    if "regression_ref" in rec and rec["regression_ref"] is not None:
        if not isinstance(rec["regression_ref"], str):
            errors.append(f"{prefix}'regression_ref' must be a string")

    return errors


def load_ledger(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    if not path.is_file():
        return [], []
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {idx}: invalid JSON ({exc.msg})")
            continue
        rec_errs = validate_record(obj, line_no=idx)
        if rec_errs:
            errors.extend(rec_errs)
            continue
        rid = str(obj["id"]).strip()
        if rid in seen_ids:
            errors.append(f"line {idx}: duplicate decision id {rid!r}")
            continue
        seen_ids.add(rid)
        records.append(obj)
    return records, errors


def _next_decision_id(existing: list[dict[str, Any]], ts_iso: str) -> str:
    day = ts_iso[:10] if len(ts_iso) >= 10 else dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    prefix = f"DEC-{day}-"
    used_nums: list[int] = []
    for rec in existing:
        rid = str(rec.get("id", ""))
        if rid.startswith(prefix):
            tail = rid[len(prefix) :]
            if tail.isdigit():
                used_nums.append(int(tail))
    seq = (max(used_nums) + 1) if used_nums else 1
    return f"{prefix}{seq:03d}"


def record_decision(
    ledger_path: Path,
    *,
    skill_name: str,
    root_cause: str,
    diagnosis: str,
    revision: str,
    evidence: str,
    outcome: str,
    decision_id: str | None = None,
    rejected_alternatives: list[str] | None = None,
    regression_ref: str | None = None,
    ts_iso: str | None = None,
) -> dict[str, Any]:
    existing, load_errors = load_ledger(ledger_path)
    if load_errors:
        raise ValueError(f"Existing ledger has validation errors: {'; '.join(load_errors[:3])}")

    ts = (ts_iso or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")).strip()
    rid = (decision_id or _next_decision_id(existing, ts)).strip()
    if any(str(r.get("id", "")).strip() == rid for r in existing):
        raise ValueError(f"Duplicate decision id {rid!r} already exists in {ledger_path}")

    rec: dict[str, Any] = {
        "id": rid,
        "ts": ts,
        "skill": skill_name.strip(),
        "root_cause": root_cause.strip().lower(),
        "diagnosis": diagnosis.strip(),
        "revision": revision.strip(),
        "evidence": evidence.strip(),
        "outcome": outcome.strip().lower(),
    }
    cleaned_alts = [a.strip() for a in (rejected_alternatives or []) if a.strip()]
    if cleaned_alts:
        rec["rejected_alternatives"] = cleaned_alts
    if regression_ref and regression_ref.strip():
        rec["regression_ref"] = regression_ref.strip()

    errs = validate_record(rec)
    if errs:
        raise ValueError("; ".join(errs))

    existing_lines = [json.dumps(r, ensure_ascii=False) for r in existing]
    existing_lines.append(json.dumps(rec, ensure_ascii=False))
    _atomic_write_text(ledger_path, "\n".join(existing_lines) + "\n")
    return rec


def _load_overlay_records(skill_name: str) -> tuple[list[dict[str, Any]], Path | None]:
    overlay_root = os.environ.get("SKILL_OVERLAY_DIR", "").strip()
    if not overlay_root or not skill_name:
        return [], None
    ov_path = Path(overlay_root) / skill_name / "decisions.jsonl"
    if not ov_path.is_file():
        return [], None
    recs, _ = load_ledger(ov_path)
    tagged = [{**r, "_source": "overlay"} for r in recs]
    return tagged, ov_path


def query_decisions(
    ledger_path: Path,
    *,
    skill_name: str = "",
    include_overlay: bool = False,
    outcome_filter: str | None = None,
    root_cause_filter: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    public_recs, errors = load_ledger(ledger_path)
    if errors:
        raise ValueError("; ".join(errors[:5]))
    all_recs = [{**r, "_source": "public"} for r in public_recs]

    overlay_path: Path | None = None
    if include_overlay:
        ov_recs, overlay_path = _load_overlay_records(skill_name)
        all_recs.extend(ov_recs)

    filtered = all_recs
    if outcome_filter:
        of = outcome_filter.strip().lower()
        filtered = [r for r in filtered if str(r.get("outcome", "")).lower() == of]
    if root_cause_filter:
        rf = root_cause_filter.strip().lower()
        filtered = [r for r in filtered if str(r.get("root_cause", "")).lower() == rf]

    # Sort newest first by ts then id
    filtered.sort(key=lambda r: (str(r.get("ts", "")), str(r.get("id", ""))), reverse=True)
    selected = filtered[: max(1, limit)]

    rejected_brief: list[dict[str, str]] = []
    for r in filtered:
        if str(r.get("outcome", "")).lower() == "reject":
            rejected_brief.append(
                {
                    "id": str(r["id"]),
                    "rejected": str(r["revision"]),
                    "reason": str(r["evidence"]),
                    "source": str(r.get("_source", "public")),
                }
            )
        for alt in r.get("rejected_alternatives") or []:
            rejected_brief.append(
                {
                    "id": str(r["id"]),
                    "rejected": str(alt),
                    "reason": f"Ruled out during {r.get('outcome')} ({r.get('diagnosis')})",
                    "source": str(r.get("_source", "public")),
                }
            )

    return {
        "ledger": str(ledger_path),
        "overlay_ledger": str(overlay_path) if overlay_path else None,
        "total_records": len(all_recs),
        "matched_records": len(filtered),
        "rejected_brief": rejected_brief[: max(1, limit)],
        "decisions": selected,
    }


def format_query_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "### Decision History Brief",
        f"- Ledger: `{payload['ledger']}` (matched {payload['matched_records']} / total {payload['total_records']})",
    ]
    if payload.get("overlay_ledger"):
        lines.append(f"- Overlay Ledger: `{payload['overlay_ledger']}`")

    rejected = payload.get("rejected_brief") or []
    lines.append("")
    lines.append("#### Rejected Alternatives (Do NOT Repeat)")
    if not rejected:
        lines.append("- None recorded yet.")
    else:
        for item in rejected:
            src = " [overlay]" if item.get("source") == "overlay" else ""
            lines.append(f"- `{item['id']}`{src}: **{item['rejected']}** — {item['reason']}")

    decisions = payload.get("decisions") or []
    lines.append("")
    lines.append("#### Recent Decisions")
    if not decisions:
        lines.append("- No decisions match the filter.")
    else:
        for r in decisions:
            src = " [overlay]" if r.get("_source") == "overlay" else ""
            rc = r.get("root_cause", "unspecified")
            lines.append(
                f"- `{r['id']}` [{r['outcome']}/{rc}]{src} ({r.get('ts', '')}): "
                f"**Diagnosis**: {r['diagnosis']} | **Revision**: {r['revision']} | **Evidence**: {r['evidence']}"
            )
            if r.get("regression_ref"):
                lines.append(f"  - Regression: `{r['regression_ref']}`")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Persistent decision history ledger for Agent Skills.")
    sub = p.add_subparsers(dest="command", required=True)

    def add_target_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--skill-dir", default=None, help="Target skill directory (uses <skill-dir>/evals/decisions.jsonl)")
        sp.add_argument("--file", default=None, help="Explicit JSONL ledger path (overrides --skill-dir)")

    p_rec = sub.add_parser("record", help="Validate and atomically append a decision tuple")
    add_target_args(p_rec)
    p_rec.add_argument("--skill", default=None, help="Skill name (defaults to --skill-dir basename)")
    p_rec.add_argument("--id", default=None, help="Decision ID (auto-generated DEC-YYYY-MM-DD-NNN if omitted)")
    p_rec.add_argument("--root-cause", required=True, choices=ALLOWED_ROOT_CAUSES)
    p_rec.add_argument("--diagnosis", required=True, help="Diagnosis (q_t): what failed or motivated change")
    p_rec.add_argument("--revision", required=True, help="Revision (r_t): proposed or applied change")
    p_rec.add_argument("--evidence", required=True, help="Evidence (e_t): sanitized test/eval/probe evidence")
    p_rec.add_argument("--outcome", required=True, choices=ALLOWED_OUTCOMES, help="Outcome (o_t)")
    p_rec.add_argument("--rejected-alt", action="append", default=[], help="Rejected alternative (repeatable)")
    p_rec.add_argument("--regression-ref", default=None, help="Associated failing/added regression fixture path")
    p_rec.add_argument("--ts", default=None, help="Optional UTC ISO-8601 timestamp")
    p_rec.add_argument("--json", action="store_true")

    p_q = sub.add_parser("query", help="Query decision history (rejected alternatives first)")
    add_target_args(p_q)
    p_q.add_argument("--skill", default=None, help="Skill name for optional overlay lookup")
    p_q.add_argument("--include-overlay", action="store_true", help="Also load $SKILL_OVERLAY_DIR/<skill>/decisions.jsonl")
    p_q.add_argument("--outcome", choices=ALLOWED_OUTCOMES, default=None)
    p_q.add_argument("--root-cause", choices=ALLOWED_ROOT_CAUSES, default=None)
    p_q.add_argument("--limit", type=int, default=20)
    p_q.add_argument("--format", choices=("markdown", "json"), default="markdown")

    p_v = sub.add_parser("verify", help="Validate JSONL schema and ID uniqueness")
    add_target_args(p_v)
    p_v.add_argument("--allow-missing", action="store_true", help="Exit 0 if ledger file does not exist yet")
    p_v.add_argument("--json", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    skill_dir = Path(args.skill_dir).resolve() if args.skill_dir else None
    file_path = Path(args.file).resolve() if args.file else None
    try:
        ledger_path = resolve_ledger_path(skill_dir, file_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.command == "record":
        skill_name = (args.skill or (skill_dir.name if skill_dir else ledger_path.parent.parent.name)).strip()
        try:
            rec = record_decision(
                ledger_path,
                skill_name=skill_name,
                root_cause=args.root_cause,
                diagnosis=args.diagnosis,
                revision=args.revision,
                evidence=args.evidence,
                outcome=args.outcome,
                decision_id=args.id,
                rejected_alternatives=args.rejected_alt,
                regression_ref=args.regression_ref,
                ts_iso=args.ts,
            )
        except ValueError as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({"recorded": True, "path": str(ledger_path), "record": rec}, ensure_ascii=False))
        else:
            print(f"RECORDED {rec['id']} [{rec['outcome']}/{rec['root_cause']}] -> {ledger_path}")
        return 0

    if args.command == "query":
        skill_name = (args.skill or (skill_dir.name if skill_dir else "")).strip()
        try:
            payload = query_decisions(
                ledger_path,
                skill_name=skill_name,
                include_overlay=bool(args.include_overlay),
                outcome_filter=args.outcome,
                root_cause_filter=args.root_cause,
                limit=args.limit,
            )
        except ValueError as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        if args.format == "json":
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(format_query_markdown(payload))
        return 0

    if args.command == "verify":
        if not ledger_path.is_file():
            if args.allow_missing:
                if args.json:
                    print(json.dumps({"passed": True, "records": 0, "missing": True}))
                else:
                    print(f"OK: ledger not present yet ({ledger_path})")
                return 0
            print(f"FAIL: ledger file not found: {ledger_path}", file=sys.stderr)
            return 1
        recs, errs = load_ledger(ledger_path)
        ok = len(errs) == 0
        if args.json:
            print(json.dumps({"passed": ok, "records": len(recs), "errors": errs}, ensure_ascii=False))
        else:
            if ok:
                print(f"OK: {len(recs)} valid decision record(s) in {ledger_path}")
            else:
                for e in errs:
                    print(f"FAIL: {e}", file=sys.stderr)
        return 0 if ok else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
