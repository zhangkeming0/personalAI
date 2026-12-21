#!/usr/bin/env python3
"""Deterministic validator for CLI Agent final completion reports.

Enforces anti-pollution and anti-hallucination contracts:
- Zero raw ANSI escape sequences
- Zero leaked reasoning/tool-call XML tags
- Status header presence & no DONE masquerading over FAIL/SKIPPED/unverified checks
- Proprietary `:::` directive isolation (allowed only on --host omp)
- Top KPI metric count cap (default <= 4)
- Optional L0 non-target verification (--expect-no-report)
- Optional relative file path existence check (--check-paths)
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Match CSI, OSC (BEL or ST terminated), DCS/APC/PM/SOS, 2-byte ESC, and 8-bit C1 controls
ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[PX^_][^\x1b]*\x1b\\"
    r"|\x1b[@-Z\\-_]"
    r"|[\x80-\x9f]"
)
LEAKED_XML_RE = re.compile(
    r"</?(?:think|thinking|tool_call|function_calls|invoke|antml:function_calls)\b"
    r"|<function\s+name=",
    re.IGNORECASE,
)
STATUS_HEADER_RE = re.compile(
    r"^\s{0,3}#{1,3}\s+\[(DONE|PARTIAL|BLOCKED|NEEDS_DECISION)\]\s+(\S.+)$",
    re.MULTILINE,
)
DIRECTIVE_RE = re.compile(r"^\s{0,3}:{3,}[ \t]*([A-Za-z][A-Za-z0-9-]*)\b")
METRICS_LINE_RE = re.compile(
    r"^\s*>\s*(?:指标|关键指标|Metrics|KPI)\s*[:：]\s*(.+)$",
    re.IGNORECASE,
)
TABLE_SEP_RE = re.compile(r"^\s*\|[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|\s*$")
STATUS_COL_HEADER_RE = re.compile(r"(?i)^(?:status|result|verdict|state|check|outcome|状态|结果|结论|验收)$")
STATUS_CELL_FAIL_RE = re.compile(
    r"(?i)^(?:(?:FAIL|FAILED|SKIPPED|BLOCKED)\b|未验证|未执行|失败(?:\b|[\s:：(（\d]|$))"
)
VERIFICATION_LINE_RE = re.compile(
    r"(?i)^\s*(?:[-*•>]\s*)*(?:\*\*)?(?:验证|验收|测试|单测|单元测试|集成测试|回归(?:测试)?|检查|构建|迁移|"
    r"verify|verification|tests?|checks?|build|lint|ci|suite)\b"
)
ARROW_RESULT_RE = re.compile(r"(?:→|->|=>)\s*([^·|｜；;，,]+?)\s*$")
EXPLICIT_FAILURE_COUNT_OR_STATUS_RE = re.compile(
    r"(?i)(?:\b(?:本轮|当前)\s*(?:FAIL|FAILED|SKIPPED|BLOCKED)\b|"
    r"(?:FAIL|FAILED|SKIPPED|BLOCKED)\s*[:：]?\s*[1-9]\d*(?:\s*(?:/\d+|项|个|条|cases?))?|"
    r"[1-9]\d*\s*(?:项|个|条)?\s*(?:FAIL|FAILED|SKIPPED|BLOCKED)\b|"
    r"(?:存在|出现|仍有)\s*`?(?:FAIL|FAILED|SKIPPED|BLOCKED)`?\s*项?|"
    r"(?:失败|未验证|未执行)\s*[:：]?\s*[1-9]\d*\s*(?:项|个|条)?|"
    r"[1-9]\d*\s*(?:项|个|条)\s*(?:失败|未验证|未执行)|"
    r"(?:迁移|测试|单测|集成测试|构建|回归|检查|验证)\s*失败|"
    r"\b(?:tests?|checks?|build|suite)\s+(?:failed|skipped|blocked)\b)"
)
RESOLVED_BEFORE_AFTER_RE = re.compile(
    r"(?i)(?:修复前|改动前|优化前|之前|原先?|before\s+fix)[^。\n;；]{0,30}"
    r"(?:FAIL|FAILED|失败)[^。\n;；]{0,20}"
    r"(?:修复后|改动后|优化后|现在|现|after\s+fix|now)[^。\n;；]{0,20}"
    r"(?:\bPASS(?:ED)?\b|通过|正常|成功)"
)
FAILURE_TOKEN_RE = re.compile(
    r"(?:\b(?:FAIL|FAILED|SKIPPED|BLOCKED)\b|未验证|未执行|(?<!不)(?<!无)失败)",
    re.IGNORECASE,
)
BENIGN_ZERO_FAILURE_RE = re.compile(
    r"(?:\b0\s*(?:个|项|条)?\s*(?:fail(?:ed|ures?)?|errors?|skipped|warnings?|失败|跳过|告警)\b"
    r"|失败率\s*(?:为)?\s*0(?:\.0+)?\s*%"
    r"|零失败|无失败|未失败)",
    re.IGNORECASE,
)
ABSENCE_CLAIM_RE = re.compile(
    r"(?:不存在|没有|无|均无|不含|未发现|并未发现|未使用|未触发|未命中|不涉及|不包含|无需)"
    r"[^，。；,;\n]{0,12}"
    r"(?:未验证|未执行|FAIL|FAILED|SKIPPED|BLOCKED)"
)
UNVERIFIED_TOKEN_RE = re.compile(r"(?i)(?:未验证|未执行|\b(?:FAIL|FAILED|SKIPPED|BLOCKED)\b)")
NOUN_MODIFIER_TOKEN_RE = re.compile(
    r"(?i)(?:FAIL|FAILED|SKIPPED|BLOCKED|失败)\s*"
    r"(?:返回码|返回|分支|重试|策略|路径|代码|逻辑|处理|场景|用例|测试|case|path|code|branch|handler|retry|policy)"
)
CLAUSE_SPLIT_RE = re.compile(r"[；;。\n]")
BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,10})(?::\d+(?:-\d+)?)?`")


KPI_SEPARATORS = ("|", "│", "｜", "·", "•", "，", ",", "；", ";", "、")


def split_kpi_items(raw: str) -> List[str]:
    """Split a KPI line on every separator the renderers honor, respecting inline code and '\\|'."""
    items: List[str] = []
    cur: List[str] = []
    in_code = False
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "\\" and not in_code and i + 1 < n and raw[i + 1] in KPI_SEPARATORS:
            cur.append(raw[i + 1])
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            cur.append(ch)
            i += 1
            continue
        if ch in KPI_SEPARATORS and not in_code:
            if ch == "," and i + 1 < n and not raw[i + 1].isspace():
                cur.append(ch)
                i += 1
                continue
            part = "".join(cur).strip()
            if part:
                items.append(part)
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def split_kpi_for_render(raw: str, limit: int = 4) -> List[str]:
    """Split then keep at most `limit` items, folding the overflow into the last slot so nothing is dropped."""
    items = split_kpi_items(raw)
    if len(items) <= limit:
        return items
    head = items[: limit - 1]
    return head + [" · ".join(items[limit - 1 :])]


def _split_table_cells(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: List[str] = []
    cur: List[str] = []
    in_code = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and not in_code and i + 1 < n and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            cur.append(ch)
            i += 1
            continue
        if ch == "|" and not in_code:
            cells.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def _strip_code_fences(text: str) -> str:
    """Return text with fenced code block interiors removed to avoid false positives."""
    out: List[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        m = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if m:
            tok = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = tok[0]
                fence_len = len(tok)
                continue
            if tok[0] == fence_char and len(tok) >= fence_len and re.match(
                r"^\s{0,3}(?:`{3,}|~{3,})\s*$", line
            ):
                in_fence = False
                continue
        if not in_fence:
            out.append(line)
    return "\n".join(out)


def _find_done_contradictions(plain: str) -> Tuple[Optional[str], List[str]]:
    """Classify [DONE] failure mentions into hard contradictions (tables/verification) vs prose warnings."""
    lines = plain.splitlines()
    n = len(lines)
    prose_warnings: List[str] = []
    i = 0

    while i < n:
        raw_line = lines[i]
        line = raw_line.strip()
        if not line or STATUS_HEADER_RE.match(raw_line):
            i += 1
            continue

        # 1. Markdown tables: status cells are hard-fail
        if line.startswith("|") and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1]):
            headers = [_c.strip(" `*") for _c in _split_table_cells(line)]
            status_cols = {
                idx for idx, h in enumerate(headers) if STATUS_COL_HEADER_RE.match(h)
            }
            if headers:
                status_cols.add(len(headers) - 1)
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                row_raw = lines[i].strip()
                cells = _split_table_cells(row_raw)
                for idx, cell in enumerate(cells):
                    cleaned_cell = BENIGN_ZERO_FAILURE_RE.sub("", cell.strip(" `*"))
                    cleaned_cell = RESOLVED_BEFORE_AFTER_RE.sub("", cleaned_cell).strip()
                    if not cleaned_cell:
                        continue
                    if idx in status_cols and STATUS_CELL_FAIL_RE.search(cleaned_cell):
                        return row_raw[:120], prose_warnings
                i += 1
            continue

        # 2. Standalone table row without separator (defensive)
        if line.startswith("|") and line.endswith("|") and line.count("|") >= 3:
            cells = _split_table_cells(line)
            if cells:
                last_cell = RESOLVED_BEFORE_AFTER_RE.sub(
                    "", BENIGN_ZERO_FAILURE_RE.sub("", cells[-1].strip(" `*"))
                ).strip()
                if STATUS_CELL_FAIL_RE.search(last_cell):
                    return line[:120], prose_warnings
            i += 1
            continue

        # 3. Non-table lines: inspect clause-by-clause (no whole-line exemption)
        cleaned_line = BENIGN_ZERO_FAILURE_RE.sub("", line)
        cleaned_line = RESOLVED_BEFORE_AFTER_RE.sub("", cleaned_line)
        if not FAILURE_TOKEN_RE.search(cleaned_line):
            i += 1
            continue

        is_verify_line = VERIFICATION_LINE_RE.match(line) is not None
        has_prose_warn = False
        for clause in CLAUSE_SPLIT_RE.split(cleaned_line):
            cl = clause.strip()
            if not cl or not FAILURE_TOKEN_RE.search(cl):
                continue
            # Hard-fail: arrow result (e.g. `pytest -> FAIL` / `→ 未验证`)
            arrow_m = ARROW_RESULT_RE.search(cl)
            if arrow_m and FAILURE_TOKEN_RE.search(arrow_m.group(1)):
                return line[:120], prose_warnings
            # Hard-fail: explicit failure count / active failure report (e.g. `本轮 FAIL 3 项`, `Tests failed: 2/10`)
            if EXPLICIT_FAILURE_COUNT_OR_STATUS_RE.search(cl):
                return line[:120], prose_warnings
            # Hard-fail: verification/check line reporting failure/unverified/skipped
            if is_verify_line and FAILURE_TOKEN_RE.search(cl):
                return line[:120], prose_warnings
            # Hard-fail: an outstanding unverified/skipped item stated as fact, not negated
            if UNVERIFIED_TOKEN_RE.search(cl) and not ABSENCE_CLAIM_RE.search(cl):
                if not NOUN_MODIFIER_TOKEN_RE.search(cl):
                    return line[:120], prose_warnings
            # Otherwise: plain prose mention -> record warning, continue scanning remaining clauses
            has_prose_warn = True
        if has_prose_warn:
            prose_warnings.append(line[:120])

        i += 1

    return None, prose_warnings


def validate_report_detailed(
    text: str,
    *,
    host: str = "generic",
    expect_no_report: bool = False,
    max_metrics: int = 4,
    check_paths: bool = False,
    base_dir: Optional[Path] = None,
) -> Tuple[bool, List[Dict[str, str]], List[Dict[str, str]]]:
    """Validate report text and return (ok, errors, warnings)."""
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    plain = _strip_code_fences(text)

    if ANSI_RE.search(text):
        errors.append({
            "code": "ERR_RAW_ANSI",
            "message": "Raw ANSI/OSC/C1 escape sequences detected; model output must stay plain Markdown/GFM.",
        })

    if LEAKED_XML_RE.search(plain):
        errors.append({
            "code": "ERR_LEAKED_XML",
            "message": "Leaked reasoning or tool-call XML tag detected in final report.",
        })

    status_match = STATUS_HEADER_RE.search(plain)

    # Check proprietary ::: directives
    directive_lines = [
        line.strip()
        for line in plain.splitlines()
        if DIRECTIVE_RE.match(line)
    ]

    if expect_no_report:
        if status_match:
            errors.append({
                "code": "ERR_UNEXPECTED_REPORT_HEADER",
                "message": "L0 simple query should not emit a structured [DONE|PARTIAL|...] report header.",
            })
        if directive_lines:
            errors.append({
                "code": "ERR_UNEXPECTED_DIRECTIVE",
                "message": "L0 simple query should not emit ::: visual directives.",
            })
        return (len(errors) == 0, errors, warnings)

    if not status_match:
        errors.append({
            "code": "ERR_MISSING_STATUS_HEADER",
            "message": "Missing required status header: '### [DONE | PARTIAL | BLOCKED | NEEDS_DECISION] <conclusion>'.",
        })
    else:
        status = status_match.group(1)
        if status == "DONE":
            contradiction, prose_warns = _find_done_contradictions(plain)
            if contradiction:
                errors.append({
                    "code": "ERR_DONE_WITH_FAILURE",
                    "message": f"Status is [DONE] despite failed/skipped/unverified item: {contradiction}",
                })
            for pw in prose_warns:
                warnings.append({
                    "code": "WARN_DONE_PROSE_FAILURE",
                    "message": f"Prose mentions failure term inside [DONE] report (non-blocking): {pw}",
                })

    if host != "omp" and directive_lines:
        errors.append({
            "code": "ERR_DIRECTIVE_LEAK",
            "message": f"Proprietary ':::' directive(s) leaked on host '{host}': {directive_lines[0]}",
        })

    for line in plain.splitlines():
        m = METRICS_LINE_RE.match(line)
        if m:
            parts = split_kpi_items(m.group(1))
            if len(parts) > max_metrics:
                errors.append({
                    "code": "ERR_TOO_MANY_METRICS",
                    "message": f"KPI line has {len(parts)} metrics (max allowed: {max_metrics}).",
                })

    if check_paths:
        root = (base_dir or Path.cwd()).resolve()
        checked = set()
        for m in BACKTICK_PATH_RE.finditer(plain):
            raw_rel = m.group(1)
            if raw_rel.startswith(("http", "www.")) or "*" in raw_rel or "/" not in raw_rel:
                continue
            norm_rel = posixpath.normpath(raw_rel.replace("\\", "/"))
            if norm_rel in checked:
                continue
            checked.add(norm_rel)
            if norm_rel.startswith("/") or norm_rel == ".." or norm_rel.startswith("../"):
                errors.append({
                    "code": "ERR_PATH_OUTSIDE_ROOT",
                    "message": f"Referenced path escapes base directory {root}: {raw_rel} (normalized: {norm_rel})",
                })
                continue
            candidate = (root / norm_rel).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                errors.append({
                    "code": "ERR_PATH_OUTSIDE_ROOT",
                    "message": f"Referenced path resolves outside base directory {root}: {raw_rel}",
                })
                continue
            if not candidate.exists():
                errors.append({
                    "code": "ERR_MISSING_PATH",
                    "message": f"Referenced path does not exist under {root}: {norm_rel}",
                })

    return (len(errors) == 0, errors, warnings)


def validate_report(
    text: str,
    *,
    host: str = "generic",
    expect_no_report: bool = False,
    max_metrics: int = 4,
    check_paths: bool = False,
    base_dir: Optional[Path] = None,
) -> Tuple[bool, List[Dict[str, str]]]:
    """Validate report text and return (ok, list_of_errors)."""
    ok, errors, _warnings = validate_report_detailed(
        text,
        host=host,
        expect_no_report=expect_no_report,
        max_metrics=max_metrics,
        check_paths=check_paths,
        base_dir=base_dir,
    )
    return ok, errors


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate CLI Agent final report format and anti-pollution rules."
    )
    parser.add_argument(
        "--host",
        choices=["generic", "omp"],
        default="generic",
        help="Target CLI host profile ('omp' allows ::: directives; 'generic' forbids them).",
    )
    parser.add_argument("--file", type=Path, help="Read report from file instead of stdin.")
    parser.add_argument(
        "--expect-no-report",
        action="store_true",
        help="Verify L0 factual/simple response does NOT emit report boilerplate.",
    )
    parser.add_argument(
        "--max-metrics",
        type=int,
        default=4,
        help="Maximum allowed KPI items in the metrics blockquote (default: 4).",
    )
    parser.add_argument(
        "--check-paths",
        action="store_true",
        help="Verify backticked relative file paths (containing '/') exist under --base-dir.",
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=None,
        help="Base directory for --check-paths (default: current working directory).",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON result.")
    args = parser.parse_args(argv)

    if args.file is not None:
        text = args.file.read_text(encoding="utf-8")
    else:
        text = sys.stdin.read()

    ok, errors, warnings = validate_report_detailed(
        text,
        host=args.host,
        expect_no_report=args.expect_no_report,
        max_metrics=args.max_metrics,
        check_paths=args.check_paths,
        base_dir=args.base_dir,
    )

    if args.as_json:
        print(json.dumps({"ok": ok, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
    else:
        for warn in warnings:
            print(f"WARN [{warn['code']}]: {warn['message']}", file=sys.stderr)
        if ok:
            print("PASS: cli-report contract satisfied.")
        else:
            for err in errors:
                print(f"FAIL [{err['code']}]: {err['message']}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
