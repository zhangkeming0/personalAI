#!/usr/bin/env python3
"""Objective fact collector for CLI Agent final reports.

Generates normalized GFM tables directly from ground-truth sources:
- git diff --numstat (file additions/deletions)
- numeric comparison CSV files (with optional automatic Before/After Delta calculation)
- verification checks (scorecard table + recommended status)

Zero third-party dependencies. Atomic file writes with symlink refusal.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

NUM_RE = re.compile(r"^\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z%µ]*)\s*$")


def _default_file_mode() -> int:
    """Return standard user-readable file mode respecting the current umask."""
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask


def atomic_write_text(target: Path, content: str, *, mode: Optional[int] = None) -> None:
    """Safely write text to target using temp file + os.replace, refusing symlinks."""
    if target.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cli_report_", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_name, _default_file_mode() if mode is None else mode)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _parse_number(raw: str) -> Optional[Tuple[float, str]]:
    m = NUM_RE.match(raw or "")
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return val, m.group(2)


def _escape_cell(value: str) -> str:
    return (value or "").replace("|", "\\|").replace("\n", " ").strip()


def collect_git_diff(repo: Path, ref: str) -> Tuple[str, Dict[str, int]]:
    """Run git diff --numstat safely and format a GFM summary table."""
    if not ref or ref.startswith("-"):
        raise ValueError(f"Invalid git ref: {ref!r}")
    proc = subprocess.run(
        ["git", "-C", str(repo), "diff", "--numstat", ref],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git diff failed (rc={proc.returncode}): {proc.stderr.strip()}")

    rows: List[Tuple[str, str, str, str]] = []
    total_add = 0
    total_del = 0
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        add_s, del_s, path_s = parts[0], parts[1], parts[2]
        if add_s == "-" or del_s == "-":
            rows.append((f"`{path_s}`", "bin", "bin", "—"))
            continue
        add_n = int(add_s)
        del_n = int(del_s)
        total_add += add_n
        total_del += del_n
        net = add_n - del_n
        net_s = f"+{net}" if net > 0 else str(net)
        rows.append((f"`{path_s}`", f"+{add_n}", f"-{del_n}", net_s))

    stats = {"files": len(rows), "added": total_add, "deleted": total_del}
    if not rows:
        return "_No working-tree diff against ref._", stats

    lines = [
        "| File | Added | Deleted | Net |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for fpath, add_s, del_s, net_s in rows:
        lines.append(f"| {_escape_cell(fpath)} | {add_s} | {del_s} | {net_s} |")
    return "\n".join(lines), stats


def collect_csv_table(csv_path: Path, compute_delta: bool = True) -> str:
    """Convert a numeric CSV file into an auto-graph-friendly GFM table."""
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV has no header row: {csv_path}")
        headers = [h.strip() for h in reader.fieldnames if h is not None and h.strip()]
        raw_rows = [
            {k.strip(): (v or "").strip() for k, v in row.items() if k is not None and k.strip()}
            for row in reader
        ]

    if not raw_rows:
        raise ValueError(f"CSV has no data rows: {csv_path}")

    lower_map = {h.lower(): h for h in headers}
    before_col = lower_map.get("before") or lower_map.get("baseline")
    after_col = lower_map.get("after") or lower_map.get("patched")
    has_delta = "delta" in lower_map or "change" in lower_map

    add_delta = bool(compute_delta and before_col and after_col and not has_delta)
    out_headers = list(headers)
    if add_delta:
        insert_idx = out_headers.index(after_col) + 1
        out_headers.insert(insert_idx, "Delta")

    # Detect numeric columns for right alignment
    numeric_cols = set()
    for col in out_headers:
        if col == "Delta" and add_delta:
            numeric_cols.add(col)
            continue
        parsed_count = sum(1 for r in raw_rows if _parse_number(r.get(col, "")) is not None)
        if parsed_count >= max(1, len(raw_rows) // 2 + (len(raw_rows) % 2)):
            numeric_cols.add(col)

    align_row = [":---:" if c.lower() == "status" else ("---:" if c in numeric_cols else ":---") for c in out_headers]
    lines = [
        "| " + " | ".join(_escape_cell(h) for h in out_headers) + " |",
        "| " + " | ".join(align_row) + " |",
    ]
    for row in raw_rows:
        cells: List[str] = []
        for col in out_headers:
            if col == "Delta" and add_delta and before_col and after_col:
                b = _parse_number(row.get(before_col, ""))
                a = _parse_number(row.get(after_col, ""))
                if b is not None and a is not None and b[0] != 0:
                    pct = ((a[0] - b[0]) / abs(b[0])) * 100.0
                    cells.append(f"{pct:+.1f}%")
                else:
                    cells.append("—")
            else:
                cells.append(_escape_cell(row.get(col, "")))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


CHECK_SPEC_RE = re.compile(
    r"^(?P<label>.+?)=(?P<status>PASS|FAIL|SKIPPED|WARN)(?::(?P<detail>.*))?$",
    re.IGNORECASE,
)


def parse_check_spec(spec: str) -> Dict[str, str]:
    """Parse 'Label=STATUS[:Detail]' into a check dict, safely allowing '=' inside Label or Detail."""
    m = CHECK_SPEC_RE.match(spec.strip())
    if not m:
        raise ValueError(
            f"Invalid --check spec (expected Label=PASS|FAIL|SKIPPED|WARN[:Detail]): {spec}"
        )
    return {
        "check": m.group("label").strip(),
        "status": m.group("status").strip().upper(),
        "detail": (m.group("detail") or "").strip(),
    }


def collect_checks_table(checks: Sequence[Dict[str, Any]]) -> Tuple[str, str]:
    """Render verification scorecard GFM table and compute recommended overall status."""
    if not checks:
        return "_No checks recorded._", "PARTIAL"

    lines = [
        "| Check | Status | Detail |",
        "| :--- | :---: | :--- |",
    ]
    has_fail = False
    all_passed = True
    for item in checks:
        name = _escape_cell(str(item.get("check", "")))
        status = str(item.get("status", "SKIPPED")).strip().upper() or "SKIPPED"
        detail = _escape_cell(str(item.get("detail", "")))
        if status == "FAIL":
            has_fail = True
            all_passed = False
        elif status != "PASS":
            all_passed = False
        lines.append(f"| {name} | {status} | {detail} |")

    if has_fail:
        recommended = "BLOCKED"
    elif all_passed:
        recommended = "DONE"
    else:
        recommended = "PARTIAL"
    return "\n".join(lines), recommended


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Collect objective git, CSV, and verification facts as normalized GFM tables."
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Git repository root.")
    parser.add_argument("--git-diff", metavar="REF", help="Collect git diff --numstat against REF.")
    parser.add_argument("--csv", type=Path, help="Convert numeric CSV file into normalized GFM table.")
    parser.add_argument(
        "--no-delta",
        action="store_true",
        help="Disable automatic Delta%% column computation for Before/After CSV tables.",
    )
    parser.add_argument(
        "--check",
        action="append",
        default=[],
        help="Verification check in 'Label=PASS|FAIL|SKIPPED|WARN:Detail' format (repeatable).",
    )
    parser.add_argument("--checks-json", type=Path, help="JSON file containing list of {check, status, detail}.")
    parser.add_argument("--output", type=Path, help="Write markdown output atomically to file.")
    args = parser.parse_args(argv)

    sections: List[str] = []
    kpi_items: List[str] = []

    if args.git_diff:
        diff_md, stats = collect_git_diff(args.repo, args.git_diff)
        kpi_items.append(f"改动 {stats['files']} 文件 (+{stats['added']} / -{stats['deleted']})")
        sections.append("### Code Diff Summary\n\n" + diff_md)

    if args.csv:
        csv_md = collect_csv_table(args.csv, compute_delta=not args.no_delta)
        sections.append("### Numeric Comparison\n\n" + csv_md)

    checks: List[Dict[str, Any]] = [parse_check_spec(s) for s in args.check]
    if args.checks_json:
        loaded = json.loads(args.checks_json.read_text(encoding="utf-8"))
        if not isinstance(loaded, list):
            raise ValueError("--checks-json must contain a JSON array.")
        checks.extend(loaded)

    recommended_status = "PARTIAL"
    if checks:
        checks_md, recommended_status = collect_checks_table(checks)
        passed = sum(1 for c in checks if str(c.get("status", "")).upper() == "PASS")
        kpi_items.append(f"验证 {passed}/{len(checks)} PASS")
        sections.append("### Verification Scorecard\n\n" + checks_md)

    if not sections:
        print("ERROR: provide at least one of --git-diff, --csv, --check, or --checks-json.", file=sys.stderr)
        return 2

    header_lines = [f"<!-- recommended_status: {recommended_status} -->"]
    if kpi_items:
        header_lines.append("> 指标：" + " | ".join(kpi_items[:4]))
    result = "\n\n".join(header_lines + sections) + "\n"

    if args.output:
        atomic_write_text(args.output, result)
    else:
        sys.stdout.write(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
