#!/usr/bin/env python3
"""Deterministic output-contract validator for prompt-backfill.

Reads an assistant response from stdin (or --file) and enforces:
1. When --expect-no-backfill is set (factual lookups): response MUST NOT contain
   the backfill header block.
2. Default mode (decision/analysis queries):
   - Response must contain either the explicit backfill header
     `> **补充（你未提但影响结论）**` (or `补充（你未提但影响结论）`)
     OR the honest full-coverage declaration (`这几点你都覆盖了`).
   - Main answer must appear BEFORE the backfill block (backfill cannot replace answer).
   - If backfilling, bullet/numbered dimension items inside the backfill block
     must be between 1 and 3 (prevents dumping all 10 prompts).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

FENCED_CODE_RE = re.compile(r"(?:```.*?```|~~~.*?~~~)", re.DOTALL)
BACKFILL_HEADER_RE = re.compile(r"(?:^|\n)\s*>?\s*\*\*补充（你未提但影响结论）\*\*[：:]?")
BACKFILL_HEADER_ANY_RE = re.compile(r"(?:^|\n)\s*>?\s*(?:\*\*)?补充（你未提但影响结论）(?:\*\*)?[：:]?")
FULL_COVERAGE_RE = re.compile(r"这几点你都覆盖了")
FULL_STOP_RE = re.compile(r"这几点你都覆盖了[，,]\s*我没补充")
NEG_BEFORE_RE = re.compile(r"(?:不认为|并非|不是|并不是|没有|并未|尚未|未必|不确定|是否|能否|难道)\s*$")
NEG_AFTER_RE = re.compile(r"^\s*(?:吗|么|\?|？|才怪|是不对的|并不成立)")
ITEM_LINE_RE = re.compile(
    r"^(\s*(?:>\s*)?)"
    r"(?:"
    r"[-*•]\s+\S+"
    r"|(?:\*\*)?(?:"
    r"\d+[.)]\s+\S+"
    r"|\d+[.)]\*\*\s*\S+"
    r"|\d+、\s*\S+"
    r"|\d+：\s*\S+"
    r"|\d+:\s+\S+"
    r"|#\d+(?:\s|[.)、：:（(]|\*\*)"
    r"|[①-⑩]\s*\S+"
    r")"
    r")"
)


def _strip_fenced(text: str) -> str:
    return FENCED_CODE_RE.sub("", text)


def _find_affirmative_match(pattern: re.Pattern[str], text: str) -> re.Match[str] | None:
    for m in pattern.finditer(text):
        prefix = text[max(0, m.start() - 24) : m.start()]
        suffix = text[m.end() : min(len(text), m.end() + 16)]
        if NEG_BEFORE_RE.search(prefix) or NEG_AFTER_RE.search(suffix):
            continue
        return m
    return None


def _find_affirmative_full_coverage(text: str) -> re.Match[str] | None:
    return _find_affirmative_match(FULL_COVERAGE_RE, text)


def _count_top_level_items(lines: list[str]) -> int:
    matched_indents: list[int] = []
    for ln in lines:
        m = ITEM_LINE_RE.match(ln)
        if m:
            raw_lead = m.group(1).replace(">", " ")
            matched_indents.append(len(raw_lead))
    if not matched_indents:
        return 0
    min_indent = min(matched_indents)
    return sum(1 for ind in matched_indents if ind <= min_indent + 1)


def check_response(text: str, expect_no_backfill: bool = False) -> tuple[bool, list[str], dict[str, object]]:
    errors: list[str] = []
    stripped = text.strip()
    if not stripped:
        return False, ["Empty response text"], {"mode": "empty"}

    cleaned = _strip_fenced(stripped)
    header_match = BACKFILL_HEADER_RE.search(cleaned)
    header_any_match = BACKFILL_HEADER_ANY_RE.search(cleaned)
    full_cov_match = _find_affirmative_full_coverage(cleaned)
    full_stop_match = _find_affirmative_match(FULL_STOP_RE, cleaned)

    if expect_no_backfill:
        if header_any_match is not None:
            errors.append("Unexpected backfill block on a non-trigger factual query")
        return (
            len(errors) == 0,
            errors,
            {"mode": "no_backfill_expected", "has_backfill": header_any_match is not None},
        )

    if header_any_match is None and full_cov_match is None:
        errors.append(
            "Missing explicit backfill marker ('> **补充（你未提但影响结论）**') "
            "or full-coverage declaration ('这几点你都覆盖了')"
        )
        return False, errors, {"mode": "backfill_expected", "item_count": 0}

    if header_any_match is None and full_cov_match is not None:
        prefix = cleaned[: full_cov_match.start()].strip()
        if len(prefix) < 10:
            errors.append(
                f"Main answer before full-coverage declaration is too short ({len(prefix)} chars); "
                "must answer the user's question first"
            )
            return False, errors, {"mode": "full_coverage_declared", "prefix_chars": len(prefix), "item_count": 0}
        return True, [], {"mode": "full_coverage_declared", "prefix_chars": len(prefix), "item_count": 0}

    assert header_any_match is not None
    if full_stop_match is not None:
        errors.append(
            "Contradictory output: full-stop declaration ('这几点你都覆盖了，我没补充') "
            "cannot coexist with a backfill block"
        )

    if header_match is None:
        errors.append(
            "Backfill header must use explicit bold format ('> **补充（你未提但影响结论）**')"
        )
        return False, errors, {"mode": "backfill_present", "item_count": 0}

    # Verify main answer precedes backfill block
    prefix = cleaned[: header_match.start()].strip()
    if len(prefix) < 15:
        errors.append(
            f"Main answer before backfill block is too short ({len(prefix)} chars); "
            "backfill must not replace the primary answer"
        )

    # Bound backfill tail cleanly:
    # - Quoted header ('> ...'): continue through blockquoted lines (including '> ###'),
    #   stop at the first non-empty line that does not start with '>'.
    # - Unquoted header: stop at the next top-level '#' / '##' heading.
    header_line = header_match.group(0).lstrip("\r\n")
    is_quoted = header_line.lstrip().startswith(">")
    tail = cleaned[header_match.end() :]
    header_rest, _, after_header = tail.partition("\n")
    tail_lines: list[str] = []
    if header_rest.strip():
        tail_lines.append(header_rest)
    if is_quoted:
        for line in after_header.splitlines():
            stripped_line = line.lstrip()
            if not stripped_line:
                tail_lines.append(line)
                continue
            if not stripped_line.startswith(">"):
                break
            tail_lines.append(line)
    else:
        for line in after_header.splitlines():
            if re.match(r"^#{1,2}\s+", line):
                break
            tail_lines.append(line)

    item_count = _count_top_level_items(tail_lines)
    # Support single-paragraph inline backfill (no bullet list) as 1 item
    if item_count == 0 and "".join(tail_lines).strip():
        item_count = 1

    if item_count < 1 or item_count > 3:
        errors.append(f"Backfilled dimension count={item_count} outside allowed range [1, 3]")

    return (
        len(errors) == 0,
        errors,
        {
            "mode": "backfill_present",
            "prefix_chars": len(prefix),
            "item_count": item_count,
        },
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate prompt-backfill output contract.")
    parser.add_argument("--file", default=None, help="Read response text from file instead of stdin")
    parser.add_argument(
        "--expect-no-backfill",
        action="store_true",
        help="Assert that the response does NOT contain a backfill block (for factual queries)",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args(argv)

    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    else:
        text = sys.stdin.read()

    ok, errors, meta = check_response(text, expect_no_backfill=args.expect_no_backfill)
    if args.json:
        print(json.dumps({"passed": ok, "errors": errors, "meta": meta}, ensure_ascii=False))
    else:
        if ok:
            print(f"OK: {meta}")
        else:
            for e in errors:
                print(f"FAIL: {e}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
