#!/usr/bin/env python3
"""Deterministic catalog hygiene auditor for skill repositories.

Combines `skill-gate check-repo --format json` output with optional usage
telemetry JSON to classify skills into 4 actionable hygiene buckets:
  1. slim_down              (body_lines > max_lines or est_body_tokens > max_tokens)
  2. merge_or_disambiguate  (appears in Tier 2 inter-skill collisions)
  3. zombie_or_deprecate    (use_count == 0 or stale > stale_days; pinned exempt)
  4. missing_eval_debt      (high-usage >= min_eval_uses or active skill missing evals)

Also supports `--check-report` to validate hygiene audit reports from stdin.
Zero third-party dependencies (Python 3 stdlib only).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_BUCKETS = (
    "slim_down",
    "merge_or_disambiguate",
    "zombie_or_deprecate",
    "missing_eval_debt",
)

TOTAL_METRIC_RE = re.compile(
    r"(?i)(?:(?:total|audited|scanned|evaluated|总计|共(?:扫描|审计|盘点|检查))[^\n\d]{0,24}\d+"
    r"|\d+\s*(?:skills?|个\s*skill))"
)
ACTION_ROUTE_RE = re.compile(
    r"(?i)(?:skill-author|archive|deprecate|disambiguate|归档|淘汰|弃用|瘦身|消歧)"
)


def parse_iso_timestamp(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def load_json_file(path: Path) -> Any:
    """Load and parse a UTF-8 JSON file."""
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_usage_map(raw: Any) -> dict[str, dict[str, Any]]:
    """Normalize usage telemetry JSON into a flat {skill_name: record} dict."""
    if not isinstance(raw, dict):
        return {}
    if "skills" in raw and isinstance(raw["skills"], dict):
        source = raw["skills"]
    else:
        source = raw
    result: dict[str, dict[str, Any]] = {}
    for key, val in source.items():
        if isinstance(key, str) and isinstance(val, dict):
            result[key] = val
    return result


def audit_catalog(
    gate_data: dict[str, Any],
    usage_data: dict[str, dict[str, Any]] | None = None,
    *,
    stale_days: int = 60,
    grace_days: int = 14,
    max_lines: int = 500,
    max_tokens: int = 5000,
    min_eval_uses: int = 5,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Classify every skill in gate_data into the 4 deterministic hygiene buckets."""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    reports = gate_data.get("reports", [])
    collisions = gate_data.get("collisions", [])

    # Build per-skill collision adjacency map
    collision_map: dict[str, list[dict[str, Any]]] = {}
    for col in collisions:
        skill_a = str(col.get("skill_a", ""))
        skill_b = str(col.get("skill_b", ""))
        sim = float(col.get("similarity", 0.0))
        sev = str(col.get("severity", "WARN"))
        if skill_a and skill_b:
            collision_map.setdefault(skill_a, []).append(
                {"peer": skill_b, "similarity": sim, "severity": sev}
            )
            collision_map.setdefault(skill_b, []).append(
                {"peer": skill_a, "similarity": sim, "severity": sev}
            )

    slim_down: list[dict[str, Any]] = []
    merge_or_disambiguate: list[dict[str, Any]] = []
    zombie_or_deprecate: list[dict[str, Any]] = []
    missing_eval_debt: list[dict[str, Any]] = []
    exempt_pinned: list[dict[str, Any]] = []
    exempt_grace: list[dict[str, Any]] = []
    archived_skills: list[str] = []

    for rep in reports:
        skill_name = str(rep.get("skill_name", "unknown"))
        metrics = rep.get("metrics") or {}
        body_lines = int(metrics.get("body_lines", 0))
        est_body_tokens = int(metrics.get("est_body_tokens", 0))
        has_triggers = bool(metrics.get("has_triggers_eval", False))
        has_behavioral = bool(metrics.get("has_behavioral_eval", False))

        # Telemetry extraction
        rec = usage_data.get(skill_name) if usage_data is not None else None
        state = str(rec.get("state", "active")).lower() if rec else "active"
        pinned = bool(rec.get("pinned", False)) if rec else False
        use_count = int(rec.get("use_count", 0)) if rec else 0
        last_used_dt = parse_iso_timestamp(rec.get("last_used_at")) if rec else None
        created_dt = (
            parse_iso_timestamp(rec.get("created_at") or rec.get("first_seen_at"))
            if rec
            else None
        )

        if state in ("archived", "deprecated"):
            archived_skills.append(skill_name)
            continue

        # Bucket 1: slim_down
        slim_reasons: list[str] = []
        if body_lines > max_lines:
            slim_reasons.append(f"body_lines={body_lines} > {max_lines}")
        if est_body_tokens > max_tokens:
            slim_reasons.append(f"est_body_tokens={est_body_tokens} > {max_tokens}")
        if slim_reasons:
            slim_down.append(
                {
                    "skill_name": skill_name,
                    "body_lines": body_lines,
                    "est_body_tokens": est_body_tokens,
                    "reasons": slim_reasons,
                    "route_to": "skill-author",
                }
            )

        # Bucket 2: merge_or_disambiguate
        if skill_name in collision_map:
            peers = sorted(
                collision_map[skill_name],
                key=lambda item: item["similarity"],
                reverse=True,
            )
            max_sim = peers[0]["similarity"]
            action = "merge_candidate" if max_sim >= 0.75 else "disambiguate_description"
            merge_or_disambiguate.append(
                {
                    "skill_name": skill_name,
                    "max_similarity": round(max_sim, 3),
                    "peers": peers,
                    "recommended_action": action,
                    "route_to": "skill-author",
                }
            )

        # Bucket 3: zombie_or_deprecate (only when usage telemetry is provided)
        is_zombie = False
        if usage_data is not None:
            zombie_reason: str | None = None
            age_days: int | None = None
            if rec is None:
                zombie_reason = "no_telemetry_record (use_count=0)"
            elif use_count <= 0:
                zombie_reason = "use_count == 0"
            elif last_used_dt is not None:
                age_days = max(0, (now_utc - last_used_dt).days)
                if age_days > stale_days:
                    zombie_reason = f"last_used_at {age_days}d ago > {stale_days}d"

            if zombie_reason is not None:
                created_age_days = (
                    max(0, (now_utc - created_dt).days) if created_dt is not None else None
                )
                if pinned:
                    exempt_pinned.append(
                        {
                            "skill_name": skill_name,
                            "use_count": use_count,
                            "age_days": age_days,
                            "suppressed_reason": zombie_reason,
                        }
                    )
                elif created_age_days is not None and grace_days > 0 and created_age_days <= grace_days:
                    exempt_grace.append(
                        {
                            "skill_name": skill_name,
                            "created_age_days": created_age_days,
                            "grace_days": grace_days,
                            "suppressed_reason": zombie_reason,
                        }
                    )
                else:
                    is_zombie = True
                    zombie_or_deprecate.append(
                        {
                            "skill_name": skill_name,
                            "use_count": use_count,
                            "last_used_at": rec.get("last_used_at") if rec else None,
                            "age_days": age_days,
                            "reason": zombie_reason,
                            "route_to": "archive_or_ablate",
                        }
                    )

        # Bucket 4: missing_eval_debt
        missing_parts: list[str] = []
        if not has_triggers:
            missing_parts.append("evals/triggers.json")
        if not has_behavioral:
            missing_parts.append("evals/evals.json")

        is_high_usage = usage_data is not None and use_count >= min_eval_uses
        is_active = not is_zombie
        if missing_parts and (is_high_usage or is_active):
            missing_eval_debt.append(
                {
                    "skill_name": skill_name,
                    "use_count": use_count if usage_data is not None else None,
                    "priority": "high" if is_high_usage else "medium",
                    "missing": missing_parts,
                    "route_to": "skill-author",
                }
            )

    return {
        "audited_at": now_utc.isoformat(),
        "telemetry_loaded": usage_data is not None,
        "thresholds": {
            "stale_days": stale_days,
            "grace_days": grace_days,
            "max_lines": max_lines,
            "max_tokens": max_tokens,
            "min_eval_uses": min_eval_uses,
        },
        "summary": {
            "total_skills": len(reports),
            "archived_skipped": len(archived_skills),
            "pinned_exempt": len(exempt_pinned),
            "grace_exempt": len(exempt_grace),
            "slim_down_count": len(slim_down),
            "merge_or_disambiguate_count": len(merge_or_disambiguate),
            "zombie_or_deprecate_count": len(zombie_or_deprecate),
            "missing_eval_debt_count": len(missing_eval_debt),
        },
        "buckets": {
            "slim_down": slim_down,
            "merge_or_disambiguate": merge_or_disambiguate,
            "zombie_or_deprecate": zombie_or_deprecate,
            "missing_eval_debt": missing_eval_debt,
        },
        "exempt_pinned": exempt_pinned,
        "exempt_grace": exempt_grace,
        "archived_skills": archived_skills,
    }


def format_markdown(result: dict[str, Any]) -> str:
    """Render audit results as a concise, quantitative Markdown report."""
    s = result["summary"]
    t = result["thresholds"]
    b = result["buckets"]

    lines: list[str] = [
        "# Skill Catalog Hygiene Audit Report",
        "",
        (
            f"- **Total Audited Skills:** {s['total_skills']} "
            f"(archived skipped: {s['archived_skipped']}, pinned exempt: {s['pinned_exempt']})"
        ),
        (
            f"- **Telemetry Loaded:** {'yes' if result['telemetry_loaded'] else 'no (zombie detection skipped)'} | "
            f"**Thresholds:** max_lines={t['max_lines']}, max_tokens={t['max_tokens']}, "
            f"stale_days={t['stale_days']}, min_eval_uses={t['min_eval_uses']}"
        ),
        "",
        "| Bucket | Count | Route |",
        "| :--- | :---: | :--- |",
        f"| `slim_down` | {s['slim_down_count']} | `skill-author` (hoist to `references/` or split) |",
        f"| `merge_or_disambiguate` | {s['merge_or_disambiguate_count']} | `skill-author` (merge or sharpen negative boundaries) |",
        f"| `zombie_or_deprecate` | {s['zombie_or_deprecate_count']} | Archive / post-upgrade ablation check |",
        f"| `missing_eval_debt` | {s['missing_eval_debt_count']} | `skill-author` (add triggers & behavioral evals) |",
        "",
    ]

    # 1. slim_down
    lines.append(f"## 1. `slim_down` ({s['slim_down_count']})")
    if b["slim_down"]:
        for item in b["slim_down"]:
            reasons = "; ".join(item["reasons"])
            lines.append(f"- `{item['skill_name']}`: {reasons} -> route to `{item['route_to']}`")
    else:
        lines.append("- None (0 skills exceed line/token budgets).")
    lines.append("")

    # 2. merge_or_disambiguate
    lines.append(f"## 2. `merge_or_disambiguate` ({s['merge_or_disambiguate_count']})")
    if b["merge_or_disambiguate"]:
        for item in b["merge_or_disambiguate"]:
            peer_str = ", ".join(
                f"`{p['peer']}` (sim={p['similarity']:.3f}, {p['severity']})"
                for p in item["peers"]
            )
            lines.append(
                f"- `{item['skill_name']}` <-> {peer_str} -> "
                f"{item['recommended_action']} via `{item['route_to']}`"
            )
    else:
        lines.append("- None (0 Tier 2 collisions detected).")
    lines.append("")

    # 3. zombie_or_deprecate
    lines.append(f"## 3. `zombie_or_deprecate` ({s['zombie_or_deprecate_count']})")
    if not result["telemetry_loaded"]:
        lines.append("- Telemetry file not provided; pass `--usage-file` to detect zombie/stale skills.")
    elif b["zombie_or_deprecate"]:
        for item in b["zombie_or_deprecate"]:
            lines.append(
                f"- `{item['skill_name']}` (use_count={item['use_count']}): "
                f"{item['reason']} -> `{item['route_to']}`"
            )
    else:
        lines.append("- None (0 zombie/stale skills after pinned exemptions).")
    if result["exempt_pinned"]:
        pinned_names = ", ".join(f"`{p['skill_name']}`" for p in result["exempt_pinned"])
        lines.append(f"- **Pinned exemptions respected ({len(result['exempt_pinned'])}):** {pinned_names}")
    lines.append("")

    # 4. missing_eval_debt
    lines.append(f"## 4. `missing_eval_debt` ({s['missing_eval_debt_count']})")
    if b["missing_eval_debt"]:
        for item in b["missing_eval_debt"]:
            missing_str = ", ".join(item["missing"])
            use_info = f", use_count={item['use_count']}" if item["use_count"] is not None else ""
            lines.append(
                f"- `{item['skill_name']}` [priority={item['priority']}{use_info}]: "
                f"missing {missing_str} -> route to `{item['route_to']}`"
            )
    else:
        lines.append("- None (0 active/high-usage skills missing eval suites).")

    return "\n".join(lines) + "\n"


def _default_file_mode() -> int:
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask


def atomic_write_text(dest: Path, content: str) -> None:
    """Safely write text to dest using symlink check + temp file + umask chmod + os.replace."""
    if dest.is_symlink():
        raise ValueError(f"Refusing to write to symlink destination: {dest}")
    parent = dest.parent
    if parent.is_symlink():
        raise ValueError(f"Refusing to write inside symlink parent directory: {parent}")
    parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(parent),
            prefix=".usage_audit_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
            tmp_path = Path(handle.name)
        os.chmod(tmp_path, _default_file_mode())
        os.replace(str(tmp_path), str(dest))
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def check_report_text(
    text: str,
    *,
    expect_no_audit: bool = False,
    expected_summary: dict[str, Any] | None = None,
) -> tuple[bool, list[str]]:
    """Verify a hygiene audit report contains all 4 buckets with per-bucket counts + routing."""
    stripped = text.strip()
    if not stripped:
        return False, ["Empty report input"]

    lower = stripped.lower()
    present_buckets = [b for b in REQUIRED_BUCKETS if b in lower]

    if expect_no_audit:
        if len(present_buckets) >= 2:
            return False, [
                f"Non-target response unexpectedly emitted hygiene buckets: {', '.join(present_buckets)}"
            ]
        return True, []

    errors: list[str] = []
    missing_buckets = [b for b in REQUIRED_BUCKETS if b not in lower]
    if missing_buckets:
        errors.append(f"Missing required buckets: {', '.join(missing_buckets)}")

    lines_lower = lower.splitlines()
    for bucket in REQUIRED_BUCKETS:
        if bucket in lower:
            bucket_lines = [ln for ln in lines_lower if bucket in ln]
            if not any(re.search(r"\b\d+\b", ln) for ln in bucket_lines):
                errors.append(f"Bucket '{bucket}' is missing a quantitative count on its summary line")

    if not TOTAL_METRIC_RE.search(stripped):
        errors.append("Missing quantitative total/audited skill count in summary")

    numbers = re.findall(r"\b\d+\b", stripped)
    if len(numbers) < 4:
        errors.append(
            f"Insufficient quantitative summary numbers (found {len(numbers)}, need >= 4)"
        )

    if not ACTION_ROUTE_RE.search(stripped):
        errors.append("Missing remediation routing (e.g. skill-author or archive/deprecate)")

    if expected_summary is not None:
        for bucket in REQUIRED_BUCKETS:
            exp_cnt = int(expected_summary.get(f"{bucket}_count", 0))
            bucket_lines = [ln for ln in lines_lower if bucket in ln]
            if not any(re.search(rf"\b{exp_cnt}\b", ln) for ln in bucket_lines):
                errors.append(
                    f"Bucket '{bucket}' count does not match expected gate audit count ({exp_cnt})"
                )

    return len(errors) == 0, errors


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit skill-gate catalog JSON + usage telemetry into 4 hygiene buckets."
    )
    parser.add_argument(
        "--gate-json",
        type=Path,
        default=None,
        help="Path to JSON output from `skill-gate check-repo --format json`.",
    )
    parser.add_argument(
        "--usage-file",
        type=Path,
        default=None,
        help="Optional path to usage telemetry JSON (use_count, last_used_at, state, pinned).",
    )
    parser.add_argument(
        "--stale-days",
        type=int,
        default=60,
        help="Days since last_used_at before flagging a skill as zombie/stale (default: 60).",
    )
    parser.add_argument(
        "--grace-days",
        type=int,
        default=14,
        help="Grace window in days for newly authored skills with created_at/first_seen_at (default: 14).",
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        default=500,
        help="Maximum SKILL.md body lines before flagging slim_down (default: 500).",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=5000,
        help="Maximum estimated SKILL.md body tokens before flagging slim_down (default: 5000).",
    )
    parser.add_argument(
        "--min-eval-uses",
        type=int,
        default=5,
        help="High-usage threshold for prioritizing missing_eval_debt (default: 5).",
    )
    parser.add_argument(
        "--now",
        type=str,
        default=None,
        help="Optional ISO-8601 UTC reference timestamp for deterministic staleness checks.",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional file path to write output atomically (refuses symlinks).",
    )
    parser.add_argument(
        "--check-report",
        action="store_true",
        help="Validate a hygiene audit report from stdin (all 4 buckets + quantitative summary).",
    )
    parser.add_argument(
        "--expect-no-audit",
        action="store_true",
        help="With --check-report, assert the stdin response did NOT trigger a full hygiene audit.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check_report or args.expect_no_audit:
        report_text = sys.stdin.read()
        expected_summary: dict[str, Any] | None = None
        if args.gate_json is not None:
            try:
                gate_data = load_json_file(args.gate_json)
                usage_data_chk = (
                    normalize_usage_map(load_json_file(args.usage_file))
                    if args.usage_file is not None
                    else None
                )
            except (OSError, json.JSONDecodeError) as exc:
                print(f"ERROR: Failed to read JSON input: {exc}", file=sys.stderr)
                return 2
            now_chk: datetime | None = None
            if args.now is not None:
                now_chk = parse_iso_timestamp(args.now)
                if now_chk is None:
                    print(f"ERROR: invalid --now ISO-8601 timestamp: {args.now}", file=sys.stderr)
                    return 2
            expected_summary = audit_catalog(
                gate_data,
                usage_data_chk,
                stale_days=args.stale_days,
                grace_days=args.grace_days,
                max_lines=args.max_lines,
                max_tokens=args.max_tokens,
                min_eval_uses=args.min_eval_uses,
                now=now_chk,
            )["summary"]
        ok, errors = check_report_text(
            report_text,
            expect_no_audit=args.expect_no_audit,
            expected_summary=expected_summary,
        )
        if ok:
            mode = "no-audit" if args.expect_no_audit else "4-bucket hygiene report"
            print(f"PASS: Valid {mode}")
            return 0
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 1

    if args.gate_json is None:
        parser.error("--gate-json is required unless --check-report is specified")

    if not args.gate_json.is_file():
        print(f"ERROR: gate JSON not found: {args.gate_json}", file=sys.stderr)
        return 2

    try:
        gate_data = load_json_file(args.gate_json)
        usage_data: dict[str, dict[str, Any]] | None = None
        if args.usage_file is not None:
            if not args.usage_file.is_file():
                print(f"ERROR: usage telemetry file not found: {args.usage_file}", file=sys.stderr)
                return 2
            usage_data = normalize_usage_map(load_json_file(args.usage_file))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: Invalid JSON input: {exc}", file=sys.stderr)
        return 2

    now_dt: datetime | None = None
    if args.now is not None:
        now_dt = parse_iso_timestamp(args.now)
        if now_dt is None:
            print(f"ERROR: invalid --now ISO-8601 timestamp: {args.now}", file=sys.stderr)
            return 2

    result = audit_catalog(
        gate_data,
        usage_data,
        stale_days=args.stale_days,
        grace_days=args.grace_days,
        max_lines=args.max_lines,
        max_tokens=args.max_tokens,
        min_eval_uses=args.min_eval_uses,
        now=now_dt,
    )

    rendered = (
        json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.format == "json"
        else format_markdown(result)
    )

    if args.output is not None:
        try:
            atomic_write_text(args.output, rendered)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(rendered)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
