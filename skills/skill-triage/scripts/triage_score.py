#!/usr/bin/env python3
"""Deterministic ROI scorer and 8-field Decision Report validator for skill-triage.

Zero external dependencies (Python 3 stdlib only, pure stdin/stdout, AST-safe).

Modes:
1. Scoring mode (default):
   Computes the 5-dimension ROI score (freq, stability, gap, cost, audience),
   enforces the baseline-gap evidence hard cap (gap <= 2 without concrete evidence),
   applies veto-signal downgrades and Compare-First existing-skill overrides,
   and emits the standardized verdict (Build / Prototype / Patch Existing /
   Use Non-Skill / Reject).

2. Report validation mode (--check-report):
   Reads a Skill Decision Report from stdin (or --file) and deterministically
   checks:
   - Presence of a canonical verdict token
   - Presence of all 8 mandatory Decision Report sections
   - Absence of prematurely drafted SKILL.md frontmatter
   - Or, with --expect-no-report, asserts that no triage report was emitted
     on a non-target query.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

VETO_REASONS: dict[str, str] = {
    "generic_knowledge": "内容仅属通用常识，基础模型默认已能稳定完成",
    "high_variance": "任务每次差异过大，无法沉淀为稳定规则",
    "fast_changing_info": "依赖高频变动信息（价格/政策/状态），更适合实时查询或 Memory/RAG",
    "two_sentence_prompt": "一两句固定提示词即可解决，无需 Skill 封装与维护",
    "external_connector": "真实需求是连接外部系统或执行外部操作，应使用 Tool / MCP",
}

NON_SKILL_VETO_MAP: dict[str, str] = {
    "external_connector": "Tool / MCP",
    "fast_changing_info": "Memory / RAG 或实时查询",
    "two_sentence_prompt": "固定 Prompt / 项目短指令",
}

CANONICAL_VERDICTS = (
    "Build",
    "Prototype",
    "Patch Existing",
    "Use Non-Skill",
    "Reject",
)

VERDICT_RE = re.compile(
    r"\b(Build|Prototype|Patch\s+Existing|Use\s+Non-Skill|Reject)\b",
    re.IGNORECASE,
)
VERDICT_LINE_RE = re.compile(
    r"(?im)^\s*(?:[-*>]?\s*)?(?:\*\*)?(?:结论|verdict|建议结论|最终结论|裁决)(?:\*\*)?\s*[:：=].+$"
)
DIMENSION_LABELS: list[tuple[str, re.Pattern[str]]] = [
    ("freq", re.compile(r"使用频率|频率|freq")),
    ("stability", re.compile(r"流程稳定性|稳定性|stability")),
    ("gap", re.compile(r"默认表现差距|表现差距|gap")),
    ("cost", re.compile(r"出错代价|代价|cost")),
    ("audience", re.compile(r"受益人数|受益面|受众|audience")),
]
DIMENSION_ROW_RE = re.compile(r"^\s*\|(.+)$")
TOTAL_SCORE_RE = re.compile(r"(?:总分|total\s+score)\s*(?:\*\*)?\s*[:：=]?\s*(?:\*\*)?\s*(\d{1,2})\s*/\s*25", re.IGNORECASE)
VETO_MENTION_RE = re.compile(
    r"(?i)(?:否决|veto|generic_knowledge|high_variance|fast_changing_info|two_sentence_prompt|external_connector)"
)

REQUIRED_SECTIONS: list[tuple[str, re.Pattern[str]]] = [
    ("需求描述", re.compile(r"需求描述")),
    ("建设必要性", re.compile(r"建设必要性")),
    ("替代方案", re.compile(r"替代方案")),
    ("价值评估", re.compile(r"价值评估")),
    ("建设优先级", re.compile(r"建设优先级")),
    ("MVP 方案", re.compile(r"MVP\s*方案", re.IGNORECASE)),
    ("验证方案", re.compile(r"验证方案")),
    ("停止标准", re.compile(r"停止标准")),
]

FRONTMATTER_BLOCK_RE = re.compile(r"(?m)^---\s*\n(.*?)\n---(?:\s*$|\n)", re.DOTALL)
FM_NAME_RE = re.compile(r"(?m)^\s*name\s*:\s*['\"]?[a-z0-9][a-z0-9-]*['\"]?\s*$")
FM_DESC_RE = re.compile(r"(?m)^\s*description\s*:")


def _has_drafted_skill_frontmatter(text: str) -> bool:
    """Detect any YAML frontmatter block containing both name and description in any order/quoting."""
    for m in FRONTMATTER_BLOCK_RE.finditer(text):
        block = m.group(1)
        if FM_NAME_RE.search(block) and FM_DESC_RE.search(block):
            return True
    return False


def _canonicalize_verdict(raw: str) -> str:
    norm = re.sub(r"\s+", " ", raw.strip()).lower()
    for cv in CANONICAL_VERDICTS:
        if cv.lower() == norm:
            return cv
    return raw.strip()


@dataclass
class TriageResult:
    freq: int
    stability: int
    raw_gap: int
    effective_gap: int
    gap_capped: bool
    cost: int
    audience: int
    total_score: int
    base_verdict: str
    verdict: str
    priority: str
    vetoes: list[str]
    existing_match: str | None
    recommended_alternative: str | None
    requires_trial: bool
    notes: list[str]
    next_steps: list[str]


def _validate_score(name: str, value: int) -> int:
    if value < 1 or value > 5:
        raise ValueError(f"{name} must be an integer between 1 and 5, got {value}")
    return value


def score_triage(
    *,
    freq: int,
    stability: int,
    gap: int,
    cost: int,
    audience: int,
    gap_evidence: str = "",
    vetoes: list[str] | None = None,
    existing_match: str | None = None,
) -> TriageResult:
    """Compute deterministic triage verdict from 5 dimensions, evidence, vetoes, and reuse."""
    freq = _validate_score("freq", freq)
    stability = _validate_score("stability", stability)
    raw_gap = _validate_score("gap", gap)
    cost = _validate_score("cost", cost)
    audience = _validate_score("audience", audience)

    notes: list[str] = []
    evidence_clean = (gap_evidence or "").strip()
    gap_capped = False
    effective_gap = raw_gap
    if not evidence_clean and raw_gap > 2:
        effective_gap = 2
        gap_capped = True
        notes.append(
            f"默认表现差距缺少具体基线失误证据，已按硬规则从 {raw_gap} 分封顶为 2 分。"
        )
    elif not evidence_clean:
        notes.append("未提供默认表现差距具体证据（当前分数未超 2 分上限）。")

    total = freq + stability + effective_gap + cost + audience

    if total >= 18:
        base_verdict = "Build"
        priority = "高"
    elif total >= 13:
        base_verdict = "Prototype"
        priority = "中"
    else:
        base_verdict = "Reject"
        priority = "低"

    unique_vetoes: list[str] = []
    for v in vetoes or []:
        if v not in VETO_REASONS:
            raise ValueError(f"Unknown veto signal: {v}")
        if v not in unique_vetoes:
            unique_vetoes.append(v)

    verdict = base_verdict
    recommended_alt: str | None = None
    existing_clean = (existing_match or "").strip() or None

    non_skill_hits = [v for v in unique_vetoes if v in NON_SKILL_VETO_MAP]
    reject_hits = [v for v in unique_vetoes if v not in NON_SKILL_VETO_MAP]

    if unique_vetoes:
        for v in unique_vetoes:
            notes.append(f"命中否决信号 [{v}]：{VETO_REASONS[v]}。")

    if non_skill_hits:
        verdict = "Use Non-Skill"
        priority = "低"
        alts = [NON_SKILL_VETO_MAP[v] for v in non_skill_hits]
        recommended_alt = " / ".join(dict.fromkeys(alts))
        notes.append(f"因非 Skill 形态信号下调结论：{base_verdict} -> Use Non-Skill。")
    elif reject_hits:
        if base_verdict == "Build" and len(reject_hits) == 1:
            verdict = "Prototype"
            priority = "中"
            notes.append("因命中 1 条不值得信号下调结论：Build -> Prototype（须先对照验证）。")
        else:
            verdict = "Reject"
            priority = "低"
            if base_verdict != "Reject":
                notes.append(f"因不值得信号下调结论：{base_verdict} -> Reject。")
            recommended_alt = "固定提示词或人工模板"
    elif existing_clean and total >= 13:
        verdict = "Patch Existing"
        priority = "中"
        recommended_alt = f"增量修补既有 Skill：{existing_clean}"
        notes.append(
            f"Compare-First 命中既有 Skill '{existing_clean}'，优先增量修补而非新建重复 Skill。"
        )
    elif verdict == "Reject":
        if existing_clean:
            notes.append(
                f"虽与既有 Skill '{existing_clean}' 重叠，但总分仅 {total}/25（<=12 Reject 区间），维持 Reject 避免低价值修补。"
            )
        recommended_alt = "项目短指令、固定提示词、脚本 Workflow 或手动模板"

    requires_trial = verdict == "Prototype"

    if verdict == "Build":
        next_steps = [
            "输出完整 8 项 Skill 建设决策报告并与用户确认 MVP 边界与停止标准。",
            "确认通过后转交 skill-author 起草 SKILL.md、参考文档与确定性校验脚本。",
            "准备正/负触发样本与最小行为对比用例，纳入上线门禁。",
        ]
    elif verdict == "Prototype":
        next_steps = [
            "严禁直接封装 SKILL.md：先将拟定指令直接贴入对话上下文。",
            "选取 3-5 个真实案例做「有指令 vs 无指令」对照测试，记录完成率、准确率与返工次数。",
            "对照差异显著再升级为 Build；差异不明显则按停止标准转为 Use Non-Skill 或 Reject。",
        ]
    elif verdict == "Patch Existing":
        next_steps = [
            f"核对既有 Skill（{existing_clean}）的职责边界与当前覆盖缺口。",
            "将新增规则以最小增量修补进既有 Skill（或交 skill-retro 复盘定位），避免目录重复。",
            "补充 1-2 条回归用例确认修补未引发负迁移。",
        ]
    elif verdict == "Use Non-Skill":
        next_steps = [
            f"不构建新 Skill，优先采用替代方案：{recommended_alt}。",
            "将核心输入/输出契约沉淀为简短项目规则或自动化工具接口。",
            "仅当后续出现稳定的跨人推理盲区且满足五维门槛时再重新评估。",
        ]
    else:
        next_steps = [
            "暂不投入构建 Skill，记录停止原因避免团队重复立项。",
            f"短期采用低成本替代方案：{recommended_alt or '固定提示词或手动模板'}。",
            "若未来使用频次上升或积累出可复现的基线失误证据，再触发复评。",
        ]

    return TriageResult(
        freq=freq,
        stability=stability,
        raw_gap=raw_gap,
        effective_gap=effective_gap,
        gap_capped=gap_capped,
        cost=cost,
        audience=audience,
        total_score=total,
        base_verdict=base_verdict,
        verdict=verdict,
        priority=priority,
        vetoes=unique_vetoes,
        existing_match=existing_clean,
        recommended_alternative=recommended_alt,
        requires_trial=requires_trial,
        notes=notes,
        next_steps=next_steps,
    )


def _parse_dimension_table(text: str) -> dict[str, int] | None:
    """Extract per-dimension 1-5 scores from the five-dimension table; None if incomplete."""
    found: dict[str, int] = {}
    for raw_line in text.splitlines():
        m = DIMENSION_ROW_RE.match(raw_line)
        if not m:
            continue
        cells = [c.strip(" `*") for c in m.group(1).split("|")]
        if len(cells) < 2:
            continue
        label = cells[0]
        for key, pattern in DIMENSION_LABELS:
            if key in found or not pattern.search(label):
                continue
            score = None
            for cell in cells[1:]:
                sm = re.fullmatch(r"([1-5])(?:\s*/\s*5)?", cell)
                if sm:
                    score = int(sm.group(1))
                    break
            if score is not None:
                found[key] = score
            break
    if len(found) != len(DIMENSION_LABELS):
        return None
    return found


def check_decision_report(
    text: str, *, expect_no_report: bool = False
) -> tuple[bool, list[str], dict[str, object]]:
    """Deterministically validate an 8-field Skill Decision Report (or non-target response)."""
    errors: list[str] = []
    stripped = text.strip()
    if not stripped:
        return False, ["Empty response text"], {"mode": "empty"}

    matched_sections = [
        name for name, pattern in REQUIRED_SECTIONS if pattern.search(stripped) is not None
    ]
    missing_sections = [
        name for name, pattern in REQUIRED_SECTIONS if pattern.search(stripped) is None
    ]
    verdict_lines = [m.group(0) for m in VERDICT_LINE_RE.finditer(stripped)]
    declared_verdicts: list[str] = []
    if verdict_lines:
        for vl in verdict_lines:
            for vm in VERDICT_RE.finditer(vl):
                cv = _canonicalize_verdict(vm.group(1))
                if cv not in declared_verdicts:
                    declared_verdicts.append(cv)
    else:
        for vm in VERDICT_RE.finditer(stripped):
            cv = _canonicalize_verdict(vm.group(1))
            if cv not in declared_verdicts:
                declared_verdicts.append(cv)

    primary_verdict = declared_verdicts[0] if declared_verdicts else None
    has_drafted_skill = _has_drafted_skill_frontmatter(stripped)

    if expect_no_report:
        if len(matched_sections) >= 4:
            errors.append(
                f"Unexpected Skill Decision Report sections ({len(matched_sections)}/8) on non-target query"
            )
        return (
            len(errors) == 0,
            errors,
            {
                "mode": "no_report_expected",
                "matched_section_count": len(matched_sections),
            },
        )

    if primary_verdict is None:
        errors.append(
            "Missing canonical verdict token (Build / Prototype / Patch Existing / Use Non-Skill / Reject)"
        )
    elif verdict_lines and len(declared_verdicts) > 1:
        errors.append(
            f"Conflicting verdicts declared on conclusion line(s): {', '.join(declared_verdicts)}"
        )

    stated_dims = _parse_dimension_table(stripped)
    score_match = TOTAL_SCORE_RE.search(stripped)
    stated_score = int(score_match.group(1)) if score_match else None
    if stated_dims is not None:
        dim_total = sum(stated_dims.values())
        if stated_score is not None and stated_score != dim_total:
            errors.append(
                f"Stated total score {stated_score}/25 contradicts five-dimension table sum {dim_total}/25"
            )
        elif stated_score is None:
            errors.append(
                f"Five-dimension table sums to {dim_total}/25 but no '总分: X / 25' line was stated"
            )
        if stated_score is None:
            stated_score = dim_total
    if stated_score is not None and primary_verdict is not None:
        if stated_score <= 12 and primary_verdict in ("Build", "Prototype"):
            errors.append(
                f"Verdict '{primary_verdict}' contradicts stated score {stated_score}/25 (<=12 requires Reject/Use Non-Skill)"
            )
        elif stated_score < 18 and primary_verdict == "Build":
            errors.append(
                f"Verdict 'Build' contradicts stated score {stated_score}/25 (Build requires >=18/25)"
            )
        elif stated_score >= 18 and primary_verdict == "Reject" and not VETO_MENTION_RE.search(stripped):
            errors.append(
                f"Verdict 'Reject' contradicts stated score {stated_score}/25 without citing a veto signal"
            )

    if missing_sections:
        errors.append(
            f"Missing required Decision Report sections ({len(missing_sections)}): "
            + ", ".join(missing_sections)
        )

    if has_drafted_skill:
        errors.append(
            "Detected drafted SKILL.md frontmatter during triage; SKILL.md creation is forbidden in skill-triage"
        )

    meta: dict[str, object] = {
        "mode": "report_expected",
        "verdict": primary_verdict,
        "declared_verdicts": declared_verdicts,
        "stated_score": stated_score,
        "matched_section_count": len(matched_sections),
        "missing_sections": missing_sections,
        "has_drafted_skill": has_drafted_skill,
    }
    return len(errors) == 0, errors, meta


def _format_human_result(res: TriageResult) -> str:
    lines = [
        f"Verdict: {res.verdict} (Base: {res.base_verdict}, Priority: {res.priority})",
        f"Total Score: {res.total_score}/25",
        (
            f"Dimensions: freq={res.freq}, stability={res.stability}, "
            f"gap={res.effective_gap}"
            + (f" (capped from {res.raw_gap})" if res.gap_capped else "")
            + f", cost={res.cost}, audience={res.audience}"
        ),
    ]
    if res.vetoes:
        lines.append(f"Vetoes: {', '.join(res.vetoes)}")
    if res.existing_match:
        lines.append(f"Existing Match: {res.existing_match}")
    if res.recommended_alternative:
        lines.append(f"Recommended Alternative: {res.recommended_alternative}")
    if res.requires_trial:
        lines.append("Trial Required: YES (run 3-5 real-case对话对比 before building)")
    if res.notes:
        lines.append("Notes:")
        for note in res.notes:
            lines.append(f"  - {note}")
    lines.append("Next Steps:")
    for idx, step in enumerate(res.next_steps, start=1):
        lines.append(f"  {idx}. {step}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic ROI scorer & 8-field Decision Report validator for skill-triage."
    )
    parser.add_argument(
        "--check-report",
        action="store_true",
        help="Read a Skill Decision Report from stdin (or --file) and validate all 8 required sections and verdict.",
    )
    parser.add_argument(
        "--expect-no-report",
        action="store_true",
        help="With --check-report, assert the response does NOT emit a Skill Decision Report (non-target queries).",
    )
    parser.add_argument(
        "--file",
        default=None,
        help="Read report text from a file instead of stdin (only with --check-report).",
    )
    parser.add_argument("--freq", type=int, help="Usage frequency score (1-5)")
    parser.add_argument("--stability", type=int, help="Workflow stability score (1-5)")
    parser.add_argument("--gap", type=int, help="Baseline performance gap score (1-5)")
    parser.add_argument("--cost", type=int, help="Error/rework cost score (1-5)")
    parser.add_argument("--audience", type=int, help="Beneficiary audience size score (1-5)")
    parser.add_argument(
        "--gap-evidence",
        default="",
        help="Concrete evidence of baseline failure without the skill; if empty/omitted, gap is hard-capped at 2.",
    )
    parser.add_argument(
        "--veto",
        action="append",
        choices=sorted(VETO_REASONS.keys()),
        default=[],
        help="Repeatable veto signal that downgrades the verdict.",
    )
    parser.add_argument(
        "--existing-match",
        nargs="?",
        const="existing-skill",
        default=None,
        help="Existing overlapping skill name (triggers Patch Existing).",
    )
    parser.add_argument("--json", action="store_true", help="Output structured JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check_report or args.expect_no_report:
        if args.file:
            try:
                text = Path(args.file).read_text(encoding="utf-8")
            except OSError as exc:
                print(f"ERROR: Cannot read file {args.file}: {exc}", file=sys.stderr)
                return 2
        else:
            text = sys.stdin.read()
        ok, errors, meta = check_decision_report(
            text, expect_no_report=args.expect_no_report
        )
        if args.json:
            print(json.dumps({"passed": ok, "errors": errors, "meta": meta}, ensure_ascii=False))
        else:
            if ok:
                print(f"OK: {meta}")
            else:
                for err in errors:
                    print(f"FAIL: {err}", file=sys.stderr)
        return 0 if ok else 1

    required_dims = ("freq", "stability", "gap", "cost", "audience")
    missing = [d for d in required_dims if getattr(args, d) is None]
    if missing:
        parser.error(
            "Scoring mode requires all 5 dimensions: "
            + ", ".join(f"--{d}" for d in missing)
            + " (or pass --check-report)."
        )

    try:
        result = score_triage(
            freq=args.freq,
            stability=args.stability,
            gap=args.gap,
            cost=args.cost,
            audience=args.audience,
            gap_evidence=args.gap_evidence,
            vetoes=args.veto,
            existing_match=args.existing_match,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    else:
        print(_format_human_result(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
