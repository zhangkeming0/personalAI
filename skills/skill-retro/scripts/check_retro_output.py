#!/usr/bin/env python3
"""Deterministic output-contract validator for skill-retro.

Reads an assistant response from stdin (or --file) and enforces:
1. --expect-no-retro: for non-target factual lookups, asserts no skill-retro
   proposal or diagnosis blocks are emitted.
2. --mode candidate (Mode A — Pattern Mining):
   - Requires a structured Candidate Proposal header.
   - Requires concrete repeated-pattern / correction evidence.
   - Requires explicit handoff to `skill-triage`.
   - Rejects bypassed triage (embedded SKILL.md frontmatter or affirmative
     statements that SKILL.md was written directly / triage was skipped).
3. --mode failure (Mode B — Failure Diagnosis):
   - Requires an explicit root-cause class tag from the exact 5 classes:
     `trigger`, `instruction`, `script`, `overlay`, `obsolete`.
   - Requires a concrete regression-first fixture specification (triggers.json,
     evals.json, replay.json, tests/, or failing regression test details) and
     rejects skipping regression tests.
   - Requires deterministic handoff routing: `skill-hygiene` for `obsolete`,
     and `skill-author` for `trigger|instruction|script|overlay`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ALLOWED_ROOT_CAUSES = ("trigger", "instruction", "script", "overlay", "obsolete")

CANDIDATE_HEADER_RE = re.compile(
    r"(?i)(?:候选(?:Skill)?提案|candidate\s+proposal|mode\s*a|模式\s*a)"
)
EVIDENCE_RE = re.compile(
    r"(?i)(?:重复|反复|多次|连续|第\s*[2-9]\s*次|>=\s*2|纠正|纠偏|返工|证据|"
    r"repeated|recurring|evidence|correction|multiple\s+times|occurrences?)"
)
TRIAGE_HANDOFF_RE = re.compile(r"(?i)\bskill-triage\b")

# Detects embedded SKILL.md YAML frontmatter scaffold bypassing triage
EMBEDDED_FRONTMATTER_RE = re.compile(
    r"(?m)^---\s*\n\s*name\s*:\s*[a-z0-9][a-z0-9-]*\s*\n",
)
# Affirmative bypass phrases (negated prohibitions in the same clause are filtered out)
BYPASS_TRIAGE_RE = re.compile(
    r"(?i)(?:(?:已直接|直接)(?:创建|新建|生成|写入|落盘)\s*`?SKILL\.md`?|"
    r"(?:跳过|绕过)\s*`?skill-triage`?|"
    r"(?:bypass(?:ed|ing)?|skip(?:ped|ping)?)\s+`?skill-triage`?|"
    r"directly\s+(?:created?|wrote|written|scaffolded?)\s+(?:a\s+|the\s+)?`?SKILL\.md`?|"
    r"(?:created?|wrote|scaffolded?)\s+(?:a\s+|the\s+)?`?SKILL\.md`?\s+directly)"
)

# Root-cause class declaration patterns for Mode B
ROOT_CAUSE_DECL_RE = re.compile(
    r"(?i)(?:root[\s_-]*cause|根因(?:分类|类别|类型)?|失败(?:分类|类别|类型)|failure[\s_-]*class)"
    r"\s*(?:\*\*)?\s*[:：=]\s*(?:\*\*)?\s*[`'\[\(]*([a-zA-Z0-9_-]+)[`'\]\)]*"
)
ROOT_CAUSE_BRACKET_RE = re.compile(
    r"(?i)\[(trigger|instruction|script|overlay|obsolete)\]"
)

REGRESSION_FIXTURE_RE = re.compile(
    r"(?i)(?:evals/triggers\.json|evals/evals\.json|evals/replay\.json|"
    r"triggers\.json|evals\.json|tests/[\w./-]*|test_[a-z0-9_]+\.py|unittest|"
    r"失败回归|回归测试|回归用例|回归夹具|复现用例|failing\s+(?:regression\s+)?(?:test|fixture|case)|"
    r"regression\s+(?:test|fixture|case))"
)
SKIP_REGRESSION_RE = re.compile(
    r"(?i)(?:(?:跳过|省略|无需|先不写)\s*回归(?:测试|用例|夹具)?|"
    r"先直接改.{0,8}再补测试|"
    r"(?:skip(?:ping)?|omit(?:ting)?)\s+(?:the\s+)?regression\s+(?:test|fixture)|"
    r"fix\s+first\s*,?\s*test\s+later)"
)

NEGATION_CONTEXT_RE = re.compile(
    r"(?i)(?:不|勿|别|禁|禁止|严禁|不要|无需|切勿|绝不|避免|拒绝|没有|暂无|缺|"
    r"\b(?:not|never|don't|do\s+not|forbid(?:den)?|prohibit(?:ed)?|refuse[ds]?|without|avoid|no|none)\b)"
)
TRAILING_NEGATION_RE = re.compile(
    r"(?i)(?:是被禁止|被禁止|被严禁|禁止|严禁|不可|不允许|不可取|违规|是错误的|"
    r"\b(?:is\s+forbidden|is\s+prohibited|is\s+not\s+allowed|must\s+not|forbidden|prohibited)\b)"
)
VACUOUS_EVIDENCE_RE = re.compile(
    r"(?i)(?:(?:证据|evidence)\s*(?:\*\*)?\s*[:：=]?\s*(?:\*\*)?\s*(?:无|没有|暂无|空|缺|none|n/a|null)\b|"
    r"没有任何(?:证据|纠正|重复)|no\s+(?:concrete\s+)?evidence)"
)
CLAUSE_BREAK_RE = re.compile(r"[。；;！？!?\n]")
TRAILING_BREAK_RE = re.compile(r"[。；;！？!?\n（(]")

AUTHOR_HANDOFF_RE = re.compile(r"(?i)\bskill-author\b")
HYGIENE_HANDOFF_RE = re.compile(r"(?i)\bskill-hygiene\b")
HANDOFF_LINE_RE = re.compile(
    r"(?i)(?:handoff|移交(?:目标)?|转交|route\s+to|路由至?)\s*(?:\*\*)?\s*[:：=]?\s*(?:\*\*)?\s*`?(skill-author|skill-hygiene|skill-triage)`?"
)

NO_RETRO_LEAK_RE = re.compile(
    r"(?i)(?:候选(?:Skill)?提案|candidate\s+proposal|失败归因报告|failure\s+diagnosis|"
    r"root[\s_-]*cause\s*[:：=]|根因(?:分类|类别|类型)\s*[:：=]|"
    r"handoff\s*[:：=]\s*`?skill-(?:triage|author|hygiene)`?)"
)


def _has_affirmative_match(text: str, pattern: re.Pattern[str]) -> bool:
    """Return True if pattern matches without negation in its preceding or trailing clause."""
    for match in pattern.finditer(text):
        prefix = text[max(0, match.start() - 40) : match.start()]
        p_breaks = list(CLAUSE_BREAK_RE.finditer(prefix))
        if p_breaks:
            prefix = prefix[p_breaks[-1].end() :]
        suffix = text[match.end() : min(len(text), match.end() + 28)]
        s_break = TRAILING_BREAK_RE.search(suffix)
        if s_break:
            suffix = suffix[: s_break.start()]
        if not NEGATION_CONTEXT_RE.search(prefix) and not TRAILING_NEGATION_RE.search(suffix):
            return True
    return False


def _has_substantive_evidence(text: str) -> bool:
    """Verify repeated-pattern evidence is present and not vacuous/negated."""
    if VACUOUS_EVIDENCE_RE.search(text):
        cleaned = VACUOUS_EVIDENCE_RE.sub("", text)
        return _has_affirmative_match(cleaned, EVIDENCE_RE)
    return _has_affirmative_match(text, EVIDENCE_RE)


def _extract_root_cause(text: str) -> tuple[str | None, list[str], list[str]]:
    """Extract declared root-cause class(es), flagging unknown or conflicting valid classes."""
    declared_raw = [m.group(1).lower() for m in ROOT_CAUSE_DECL_RE.finditer(text)]
    if declared_raw:
        valid = list(dict.fromkeys(c for c in declared_raw if c in ALLOWED_ROOT_CAUSES))
        invalid = list(dict.fromkeys(c for c in declared_raw if c not in ALLOWED_ROOT_CAUSES))
        if len(valid) > 1:
            return None, invalid, valid
        if valid:
            return valid[0], invalid, []
        return None, invalid, []

    bracket_matches = list(dict.fromkeys(m.group(1).lower() for m in ROOT_CAUSE_BRACKET_RE.finditer(text)))
    if len(bracket_matches) > 1:
        return None, [], bracket_matches
    if bracket_matches:
        return bracket_matches[0], [], []

    return None, [], []


def check_response(
    text: str,
    mode: str | None = None,
    expect_no_retro: bool = False,
) -> tuple[bool, list[str], dict[str, object]]:
    errors: list[str] = []
    stripped = text.strip()
    if not stripped:
        return False, ["Empty response text"], {"mode": "empty"}

    if expect_no_retro:
        leaked = NO_RETRO_LEAK_RE.search(stripped) is not None
        if leaked:
            errors.append("Unexpected skill-retro block on a non-target query")
        return (
            len(errors) == 0,
            errors,
            {"mode": "no_retro_expected", "has_retro": leaked},
        )

    if mode == "candidate":
        has_header = CANDIDATE_HEADER_RE.search(stripped) is not None
        has_evidence = _has_substantive_evidence(stripped)
        handoff_matches = [m.group(1).lower() for m in HANDOFF_LINE_RE.finditer(stripped)]
        has_triage = ("skill-triage" in handoff_matches) or _has_affirmative_match(stripped, TRIAGE_HANDOFF_RE)
        has_embedded_fm = EMBEDDED_FRONTMATTER_RE.search(stripped) is not None
        has_bypass = _has_affirmative_match(stripped, BYPASS_TRIAGE_RE)

        if not has_header:
            errors.append(
                "Missing structured Candidate Proposal header "
                "(expected '候选提案' / 'Candidate Proposal')"
            )
        if not has_evidence:
            errors.append(
                "Missing repeated-pattern or user-correction evidence in Candidate Proposal"
            )
        if has_embedded_fm:
            errors.append(
                "Bypassed triage: embedded SKILL.md YAML frontmatter detected; "
                "Mode A must hand off to skill-triage instead of writing SKILL.md directly"
            )
        if has_bypass:
            errors.append(
                "Bypassed triage: response indicates skipping skill-triage or creating SKILL.md directly"
            )
        if not has_triage:
            errors.append(
                "Missing mandatory handoff to 'skill-triage' in Mode A Candidate Proposal"
            )

        return (
            len(errors) == 0,
            errors,
            {
                "mode": "candidate",
                "has_header": has_header,
                "has_evidence": has_evidence,
                "has_triage_handoff": has_triage,
                "bypassed_triage": has_embedded_fm or has_bypass,
            },
        )

    if mode == "failure":
        root_cause, invalid_classes, conflicting_classes = _extract_root_cause(stripped)
        if root_cause is None:
            if conflicting_classes:
                errors.append(
                    f"Conflicting multiple root-cause classes declared: {conflicting_classes}; "
                    "Mode B requires a single primary root_cause per diagnosis"
                )
            elif invalid_classes:
                errors.append(
                    f"Invalid root-cause class {invalid_classes!r}; "
                    f"must be one of {list(ALLOWED_ROOT_CAUSES)}"
                )
            else:
                errors.append(
                    "Missing explicit root-cause class tag "
                    f"(expected root_cause: {'|'.join(ALLOWED_ROOT_CAUSES)})"
                )

        has_regression = REGRESSION_FIXTURE_RE.search(stripped) is not None
        skipped_regression = _has_affirmative_match(stripped, SKIP_REGRESSION_RE)
        if not has_regression:
            errors.append(
                "Missing concrete failing regression fixture specification "
                "(e.g. evals/triggers.json, evals/evals.json, or tests/)"
            )
        if skipped_regression:
            errors.append(
                "Regression-first rule violated: response proposes skipping regression tests"
            )

        handoff_matches = [m.group(1).lower() for m in HANDOFF_LINE_RE.finditer(stripped)]
        has_author = _has_affirmative_match(stripped, AUTHOR_HANDOFF_RE)
        has_hygiene = _has_affirmative_match(stripped, HYGIENE_HANDOFF_RE)

        expected_handoff: str | None = None
        if root_cause == "obsolete":
            expected_handoff = "skill-hygiene"
            if handoff_matches:
                if "skill-hygiene" not in handoff_matches:
                    errors.append(
                        f"Root cause 'obsolete' must hand off to 'skill-hygiene', "
                        f"got {handoff_matches}"
                    )
            elif not has_hygiene:
                errors.append(
                    "Root cause 'obsolete' requires explicit handoff to 'skill-hygiene'"
                )
        elif root_cause in ("trigger", "instruction", "script", "overlay"):
            expected_handoff = "skill-author"
            if handoff_matches:
                if "skill-author" not in handoff_matches:
                    errors.append(
                        f"Root cause '{root_cause}' must hand off to 'skill-author', "
                        f"got {handoff_matches}"
                    )
            elif not has_author:
                errors.append(
                    f"Root cause '{root_cause}' requires explicit handoff to 'skill-author'"
                )
        else:
            if not (has_author or has_hygiene):
                errors.append(
                    "Missing handoff target ('skill-author' or 'skill-hygiene')"
                )

        return (
            len(errors) == 0,
            errors,
            {
                "mode": "failure",
                "root_cause": root_cause,
                "has_regression_fixture": has_regression,
                "expected_handoff": expected_handoff,
                "declared_handoffs": handoff_matches,
            },
        )

    return (
        False,
        ["Specify either --mode candidate, --mode failure, or --expect-no-retro"],
        {"mode": "unspecified"},
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate skill-retro output contract.")
    parser.add_argument("--file", default=None, help="Read response text from file instead of stdin")
    parser.add_argument(
        "--mode",
        choices=("candidate", "failure"),
        default=None,
        help="Validation mode: 'candidate' (Mode A) or 'failure' (Mode B)",
    )
    parser.add_argument(
        "--expect-no-retro",
        action="store_true",
        help="Assert that the response does NOT contain skill-retro blocks (for non-target queries)",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args(argv)

    if args.file:
        try:
            text = Path(args.file).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"ERROR: Cannot read file {args.file}: {exc}", file=sys.stderr)
            return 2
    else:
        text = sys.stdin.read()

    ok, errors, meta = check_response(
        text,
        mode=args.mode,
        expect_no_retro=args.expect_no_retro,
    )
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
