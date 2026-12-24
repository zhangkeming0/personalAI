"""Tier 1 static checks & 4-axis weighted rubric (agentskills.io + NVIDIA SkillEvaluator)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .models import (
    DimensionScore,
    Finding,
    ProofLevel,
    Severity,
    SkillMetrics,
    SkillReport,
    score_to_grade,
)
from .parser import ParsedSkill, parse_skill_dir, strip_fenced_code
from .security import run_security_and_privacy_checks

NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?!-)){0,62}[a-z0-9]$|^[a-z0-9]$")
PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|XXX)\b|<YOUR_[A-Z0-9_]+>|\{\{\s*[a-zA-Z0-9_]+\s*\}\}")
TYPO_SKILL_MD_RE = re.compile(r"\b(?:SAKILL|SKIL|SKLLL)\.md\b")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")

POSITIVE_TRIGGER_RE = re.compile(
    r"(?i)\b(?:use\s+when|when\s+the\s+user|trigger(?:s|ed)?\s+(?:on|when)|invoke\s+when|"
    r"for\s+[a-z]+ing|helps?\s+with)\b|当(?:用户|需要|遇到)|用于|适用于|触发"
)
NEGATIVE_TRIGGER_RE = re.compile(
    r"(?i)\b(?:do\s+not\s+(?:use|trigger|activate)|don't\s+(?:use|trigger)|not\s+for|"
    r"skip\s+(?:when|for)|exclude|never\s+use\s+when)\b|不(?:适用|启用|触发|用于)|禁止用于|排除"
)
FAILURE_MODE_RE = re.compile(
    r"(?i)\b(?:failure\s+mode|anti-pattern|pitfall|edge\s+case|red\s+flag|rationalization|"
    r"do\s+not|fallback|degrad|stop\s+condition|limitation|constraint)\b|"
    r"失效|反模式|边界|限制|陷阱|兜底|停止条件|不适用|误报|冲突处理"
)
VERIFICATION_RE = re.compile(
    r"(?i)\b(?:verify|validation|assert|test|check|oracle|benchmark|exit\s+code|regression)\b|"
    r"验证|验收|测试|校验|自检|回归|基线"
)


def _slugify_heading(text: str) -> str:
    slug = re.sub(r"[^\w\u4e00-\u9fff\-\s]", "", text.strip().lower())
    slug = re.sub(r"\s+", "-", slug)
    return slug


def _extract_anchors(md_path: Path) -> set[str]:
    anchors: set[str] = set()
    try:
        content = md_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return anchors
    for line in content.splitlines():
        if line.lstrip().startswith("#"):
            heading = line.lstrip("#").strip()
            anchors.add(_slugify_heading(heading))
    return anchors


def evaluate_skill_static(
    skill_dir: Path,
    visibility: str = "private",
    config: dict[str, Any] | None = None,
) -> SkillReport:
    cfg = config or {}
    parsed: ParsedSkill = parse_skill_dir(skill_dir)
    fm = parsed.frontmatter

    weights = cfg.get(
        "weights",
        {
            "correctness": 0.35,
            "discoverability": 0.25,
            "reliability": 0.25,
            "efficiency": 0.15,
        },
    )
    max_body_lines = int(cfg.get("max_body_lines", 500))
    warn_body_lines = int(cfg.get("warn_body_lines", 350))
    max_body_tokens = int(cfg.get("max_body_tokens", 5000))
    max_desc_chars = int(cfg.get("max_desc_chars", 1024))
    min_desc_chars = int(cfg.get("min_desc_chars", 60))
    min_score = float(cfg.get("min_score", 70.0))

    findings: list[Finding] = []
    scores = {
        "correctness": 100.0,
        "discoverability": 100.0,
        "reliability": 100.0,
        "efficiency": 100.0,
    }

    def add_finding(f: Finding) -> None:
        findings.append(f)
        if f.category in scores:
            scores[f.category] = max(0.0, scores[f.category] - f.deduction)
        elif f.category in ("security", "privacy"):
            scores["reliability"] = max(0.0, scores["reliability"] - f.deduction)

    # ------------------------------------------------------------------
    # 1. CORRECTNESS (35%): agentskills.io spec, frontmatter, refs, links
    # ------------------------------------------------------------------
    if parsed.frontmatter_error:
        add_finding(
            Finding(
                rule_id="SPEC001",
                category="correctness",
                severity=Severity.BLOCKER,
                proof_level=ProofLevel.L1_ALLOWED,
                message=parsed.frontmatter_error,
                line=1,
                deduction=50.0,
                suggestion="Add valid YAML frontmatter delimited by '---' with name and description.",
            )
        )

    skill_name = str(fm.get("name", "") or "").strip()
    if not skill_name:
        add_finding(
            Finding(
                rule_id="SPEC002",
                category="correctness",
                severity=Severity.BLOCKER,
                proof_level=ProofLevel.L1_ALLOWED,
                message="Frontmatter missing required 'name' field",
                line=1,
                deduction=35.0,
                suggestion=f"Set 'name: {skill_dir.name}' in YAML frontmatter.",
            )
        )
    else:
        if not NAME_RE.match(skill_name):
            add_finding(
                Finding(
                    rule_id="SPEC003",
                    category="correctness",
                    severity=Severity.ERROR,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message=f"Invalid skill name '{skill_name}' (must be 1-64 lowercase alphanumeric + hyphens)",
                    line=2,
                    deduction=20.0,
                    suggestion="Use kebab-case lowercase ASCII (e.g. 'prompt-backfill').",
                )
            )
        if skill_name != skill_dir.name:
            add_finding(
                Finding(
                    rule_id="SPEC004",
                    category="correctness",
                    severity=Severity.ERROR,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message=f"Frontmatter name '{skill_name}' != directory name '{skill_dir.name}'",
                    line=2,
                    deduction=15.0,
                    suggestion="Align folder name with frontmatter 'name' per agentskills.io spec.",
                )
            )

    desc = str(fm.get("description", "") or "").strip()
    if not desc:
        add_finding(
            Finding(
                rule_id="SPEC005",
                category="correctness",
                severity=Severity.BLOCKER,
                proof_level=ProofLevel.L1_ALLOWED,
                message="Frontmatter missing required 'description' field",
                line=1,
                deduction=35.0,
                suggestion="Write a clear trigger-oriented description stating what & when to use.",
            )
        )
    elif len(desc) > max_desc_chars:
        add_finding(
            Finding(
                rule_id="SPEC006",
                category="correctness",
                severity=Severity.ERROR,
                proof_level=ProofLevel.L1_ALLOWED,
                message=f"Description length {len(desc)} exceeds spec limit ({max_desc_chars} chars)",
                line=3,
                deduction=15.0,
                suggestion="Trim description under 1024 chars; keep key triggers in the first 200 chars.",
            )
        )

    # Check internal references & markdown links
    existing_subfiles: set[str] = set()
    ref_files = 0
    script_files = 0
    for sub in ("references", "scripts", "templates", "assets"):
        subdir = skill_dir / sub
        if subdir.is_dir():
            for p in subdir.rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts:
                    rel = p.relative_to(skill_dir).as_posix()
                    existing_subfiles.add(rel)
                    if sub == "references":
                        ref_files += 1
                        # Progressive disclosure recommends 1-level deep references/
                        if len(p.relative_to(subdir).parts) > 1:
                            add_finding(
                                Finding(
                                    rule_id="SPEC009",
                                    category="efficiency",
                                    severity=Severity.WARN,
                                    proof_level=ProofLevel.L1_ALLOWED,
                                    message=f"Reference file nested >1 level deep: {rel}",
                                    file=rel,
                                    deduction=5.0,
                                    suggestion="Keep references/ 1 level deep and directly linked from SKILL.md.",
                                )
                            )
                    elif sub == "scripts":
                        script_files += 1

    seen_refs: set[str] = set()
    for ref_path, lineno in parsed.referenced_paths:
        norm = ref_path.rstrip(".,;:)")
        seen_refs.add(norm)
        target = skill_dir / norm
        if not target.exists():
            add_finding(
                Finding(
                    rule_id="REF001",
                    category="correctness",
                    severity=Severity.ERROR,
                    proof_level=ProofLevel.L2_COMPLETE,
                    message=f"Broken internal reference: '{norm}' does not exist in skill package",
                    line=lineno,
                    deduction=12.0,
                    suggestion="Create the missing file or remove the stale reference.",
                )
            )

    for target_str, anchor, lineno in parsed.md_links:
        target_path = (skill_dir / target_str).resolve()
        try:
            rel_check = target_path.relative_to(skill_dir.resolve()).as_posix()
            seen_refs.add(rel_check)
        except ValueError:
            rel_check = target_str
        if not target_path.exists():
            add_finding(
                Finding(
                    rule_id="REF002",
                    category="correctness",
                    severity=Severity.ERROR,
                    proof_level=ProofLevel.L2_COMPLETE,
                    message=f"Broken relative markdown link: '{target_str}'",
                    line=lineno,
                    deduction=10.0,
                    suggestion="Fix the relative path so agents can resolve linked resources.",
                )
            )
        elif anchor and target_path.suffix.lower() == ".md":
            anchors = _extract_anchors(target_path)
            if _slugify_heading(anchor) not in anchors:
                add_finding(
                    Finding(
                        rule_id="REF003",
                        category="correctness",
                        severity=Severity.WARN,
                        proof_level=ProofLevel.L2_COMPLETE,
                        message=f"Markdown anchor '#{anchor}' not found in '{target_str}'",
                        line=lineno,
                        deduction=4.0,
                        suggestion="Verify heading text matches anchor slug.",
                    )
                )

    # Orphan files check (subfiles never mentioned in SKILL.md)
    for rel in sorted(existing_subfiles):
        if rel not in seen_refs and rel not in parsed.body:
            add_finding(
                Finding(
                    rule_id="REF004",
                    category="correctness",
                    severity=Severity.WARN,
                    proof_level=ProofLevel.L2_COMPLETE,
                    message=f"Orphan file '{rel}' is never referenced from SKILL.md",
                    file=rel,
                    deduction=5.0,
                    suggestion="Link it from SKILL.md with a clear 'when to read/run' condition, or delete it.",
                )
            )

    # Typo & placeholder check across SKILL.md and references/
    for md_file in [parsed.skill_md_path] + sorted((skill_dir / "references").glob("*.md") if (skill_dir / "references").is_dir() else []):
        rel_md = md_file.relative_to(skill_dir).as_posix()
        cleaned = strip_fenced_code(md_file.read_text(encoding="utf-8", errors="replace"))
        for idx, line in enumerate(cleaned.splitlines(), start=1):
            m_typo = TYPO_SKILL_MD_RE.search(line)
            if m_typo:
                add_finding(
                    Finding(
                        rule_id="SPEC007",
                        category="correctness",
                        severity=Severity.WARN,
                        proof_level=ProofLevel.L1_ALLOWED,
                        message=f"Likely typo '{m_typo.group(0)}' (did you mean 'SKILL.md'?)",
                        file=rel_md,
                        line=idx,
                        deduction=3.0,
                        suggestion="Fix typo to 'SKILL.md'.",
                    )
                )
            m_ph = PLACEHOLDER_RE.search(line)
            if m_ph and "占位" not in line and "TODO`/`待" not in line:
                add_finding(
                    Finding(
                        rule_id="SPEC008",
                        category="correctness",
                        severity=Severity.WARN,
                        proof_level=ProofLevel.L1_ALLOWED,
                        message=f"Unresolved placeholder '{m_ph.group(0)}' detected",
                        file=rel_md,
                        line=idx,
                        deduction=5.0,
                        suggestion="Replace template placeholders before release.",
                    )
                )

    # ------------------------------------------------------------------
    # 2. DISCOVERABILITY (25%): Trigger quality, negative boundary, language parity
    # ------------------------------------------------------------------
    if desc:
        if len(desc) < min_desc_chars:
            add_finding(
                Finding(
                    rule_id="DISC001",
                    category="discoverability",
                    severity=Severity.WARN,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message=f"Description too short/vague ({len(desc)} chars < {min_desc_chars}); high risk of mis-routing",
                    line=3,
                    deduction=22.0,
                    suggestion="Include concrete task domains, trigger phrases, and explicit non-trigger boundaries.",
                )
            )
        if not POSITIVE_TRIGGER_RE.search(desc):
            add_finding(
                Finding(
                    rule_id="DISC002",
                    category="discoverability",
                    severity=Severity.WARN,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message="Description lacks explicit activation cue ('Use when...', '当...时', '用于...')",
                    line=3,
                    deduction=18.0,
                    suggestion="Front-load clear 'Use when ...' activation conditions in description.",
                )
            )
        if not NEGATIVE_TRIGGER_RE.search(desc):
            add_finding(
                Finding(
                    rule_id="DISC003",
                    category="discoverability",
                    severity=Severity.WARN,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message="Description lacks negative trigger boundary ('Do NOT use for...' / '不适用于...')",
                    line=3,
                    deduction=15.0,
                    suggestion="State what queries must NOT trigger this skill to curb false positives (overtriggering).",
                )
            )
        # Language parity check: if body is predominantly Chinese (>20% CJK) but description has 0 CJK
        body_cjk_ratio = len(CJK_RE.findall(parsed.body)) / max(1, len(parsed.body))
        if body_cjk_ratio > 0.15 and not CJK_RE.search(desc):
            add_finding(
                Finding(
                    rule_id="DISC004",
                    category="discoverability",
                    severity=Severity.WARN,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message="Body is Chinese-dominant but frontmatter 'description' has no Chinese trigger keywords",
                    line=3,
                    deduction=18.0,
                    suggestion="Add bilingual (EN + ZH) trigger phrases in description so Chinese prompts match reliably.",
                )
            )
        if parsed.est_desc_tokens > 220:
            add_finding(
                Finding(
                    rule_id="DISC005",
                    category="discoverability",
                    severity=Severity.WARN,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message=f"Description estimated at ~{parsed.est_desc_tokens} tokens (Tier 1 budget recommends <=150 tokens)",
                    line=3,
                    deduction=10.0,
                    suggestion="Keep Tier 1 discovery metadata compact so always-on system prompt stays lean.",
                )
            )

    # ------------------------------------------------------------------
    # 3. RELIABILITY (25%): Failure modes, verification, eval fixtures, security/privacy
    # ------------------------------------------------------------------
    if not FAILURE_MODE_RE.search(parsed.body):
        add_finding(
            Finding(
                rule_id="REL001",
                category="reliability",
                severity=Severity.WARN,
                proof_level=ProofLevel.L1_ALLOWED,
                message="Body lacks explicit failure modes, stopping conditions, or negative boundaries",
                deduction=15.0,
                suggestion="Add failure modes / anti-patterns / non-applicable cases (Superpowers bulletproofing).",
            )
        )
    if not VERIFICATION_RE.search(parsed.body):
        add_finding(
            Finding(
                rule_id="REL002",
                category="reliability",
                severity=Severity.WARN,
                proof_level=ProofLevel.L1_ALLOWED,
                message="Body lacks explicit verification / acceptance criteria",
                deduction=10.0,
                suggestion="Define how the agent or user verifies task completion (oracle / check command).",
            )
        )

    triggers_file = skill_dir / "evals" / "triggers.json"
    evals_file = skill_dir / "evals" / "evals.json"
    has_triggers = triggers_file.is_file()
    has_evals = evals_file.is_file()

    if not has_triggers:
        add_finding(
            Finding(
                rule_id="REL003",
                category="reliability",
                severity=Severity.WARN,
                proof_level=ProofLevel.L2_COMPLETE,
                message="Missing evals/triggers.json (no trigger precision/recall regression suite)",
                deduction=12.0,
                suggestion="Add evals/triggers.json with positive (should_trigger) and negative (should_not_trigger) queries.",
            )
        )
    if not has_evals:
        add_finding(
            Finding(
                rule_id="REL004",
                category="reliability",
                severity=Severity.WARN,
                proof_level=ProofLevel.L2_COMPLETE,
                message="Missing evals/evals.json (no behavioral Skill Lift or negative-transfer fixture)",
                deduction=12.0,
                suggestion="Add evals/evals.json with with-skill vs baseline assertions and pressure scenarios.",
            )
        )
    if script_files == 0:
        add_finding(
            Finding(
                rule_id="REL005",
                category="reliability",
                severity=Severity.INFO,
                proof_level=ProofLevel.L2_COMPLETE,
                message="No helper/validator scripts in scripts/ (100% prose-enforced rules)",
                deduction=5.0,
                suggestion="Codify deterministic output/format/lint checks into scripts/ where feasible.",
            )
        )

    # Optional persistent decision history ledger (evals/decisions.jsonl)
    decisions_file = skill_dir / "evals" / "decisions.jsonl"
    if decisions_file.is_file():
        allowed_outcomes = {"accept", "revise", "reject", "defer"}
        allowed_causes = {"trigger", "instruction", "script", "overlay", "obsolete", "design"}
        seen_ids: set[str] = set()
        dec_errors = 0
        for idx, raw_line in enumerate(decisions_file.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            line_s = raw_line.strip()
            if not line_s:
                continue
            err_msg: str | None = None
            try:
                rec = json.loads(line_s)
            except json.JSONDecodeError as exc:
                err_msg = f"Invalid JSON in evals/decisions.jsonl line {idx}: {exc.msg}"
            else:
                if not isinstance(rec, dict):
                    err_msg = f"Decision record on line {idx} must be a JSON object"
                else:
                    missing = [
                        k for k in ("id", "diagnosis", "revision", "evidence", "outcome")
                        if not isinstance(rec.get(k), str) or not str(rec.get(k)).strip()
                    ]
                    if missing:
                        err_msg = f"Decision record on line {idx} missing required non-empty fields: {missing}"
                    elif str(rec["outcome"]).strip().lower() not in allowed_outcomes:
                        err_msg = (
                            f"Decision record on line {idx} has invalid outcome {rec['outcome']!r} "
                            f"(expected one of {sorted(allowed_outcomes)})"
                        )
                    elif "root_cause" in rec and str(rec["root_cause"]).strip().lower() not in allowed_causes:
                        err_msg = (
                            f"Decision record on line {idx} has invalid root_cause {rec['root_cause']!r} "
                            f"(expected one of {sorted(allowed_causes)})"
                        )
                    elif str(rec["id"]).strip() in seen_ids:
                        err_msg = f"Duplicate decision id {rec['id']!r} in evals/decisions.jsonl line {idx}"
                    else:
                        seen_ids.add(str(rec["id"]).strip())
            if err_msg:
                dec_errors += 1
                if dec_errors <= 5:
                    add_finding(
                        Finding(
                            rule_id="DEC001",
                            category="reliability",
                            severity=Severity.ERROR,
                            proof_level=ProofLevel.L2_COMPLETE,
                            message=err_msg,
                            file="evals/decisions.jsonl",
                            line=idx,
                            deduction=10.0 if dec_errors == 1 else 2.0,
                            suggestion="Use skills/skill-retro/scripts/decision_log.py record/verify to maintain valid decision tuples.",
                        )
                    )

    # Security & privacy checks fold into findings and reliability score
    sec_findings = run_security_and_privacy_checks(parsed, visibility=visibility, config=cfg)
    for sf in sec_findings:
        add_finding(sf)

    # ------------------------------------------------------------------
    # 4. EFFICIENCY (15%): Progressive disclosure body lines & token budget
    # ------------------------------------------------------------------
    if parsed.body_lines > max_body_lines:
        over = parsed.body_lines - max_body_lines
        deduct = min(60.0, 25.0 + over * 0.05)
        add_finding(
            Finding(
                rule_id="EFF001",
                category="efficiency",
                severity=Severity.ERROR,
                proof_level=ProofLevel.L2_COMPLETE,
                message=f"SKILL.md body has {parsed.body_lines} lines > hard target {max_body_lines} (risk of context bloat & negative transfer)",
                deduction=deduct,
                suggestion="Hoist detailed examples/tables into references/ (1-level deep) and keep SKILL.md <= 350 lines.",
            )
        )
    elif parsed.body_lines > warn_body_lines:
        add_finding(
            Finding(
                rule_id="EFF002",
                category="efficiency",
                severity=Severity.WARN,
                proof_level=ProofLevel.L2_COMPLETE,
                message=f"SKILL.md body has {parsed.body_lines} lines > recommended {warn_body_lines}",
                deduction=10.0,
                suggestion="Consider moving deep rationale into references/ for leaner Tier 2 loading.",
            )
        )

    if parsed.est_body_tokens > max_body_tokens:
        add_finding(
            Finding(
                rule_id="EFF003",
                category="efficiency",
                severity=Severity.ERROR,
                proof_level=ProofLevel.L2_COMPLETE,
                message=f"Estimated SKILL.md body is ~{parsed.est_body_tokens} tokens > {max_body_tokens} token budget",
                deduction=30.0,
                suggestion="Split long monolithic content into 2-3 focused modules per SkillsBench findings.",
            )
        )

    # Aggregate 4-axis weighted score
    dimensions: list[DimensionScore] = []
    total_score = 0.0
    for dim_name in ("correctness", "discoverability", "reliability", "efficiency"):
        w = float(weights.get(dim_name, 0.25))
        raw = scores[dim_name]
        weighted = raw * w
        total_score += weighted
        p_level = ProofLevel.L2_COMPLETE if dim_name in ("correctness", "efficiency") else ProofLevel.L1_ALLOWED
        dimensions.append(
            DimensionScore(
                name=dim_name,
                weight=w,
                raw_score=raw,
                weighted_score=weighted,
                proof_level=p_level,
            )
        )

    hard_blockers = [f"{f.rule_id} ({f.file}): {f.message}" for f in findings if f.severity == Severity.BLOCKER]
    passed = (len(hard_blockers) == 0) and (total_score >= min_score)

    metrics = SkillMetrics(
        body_lines=parsed.body_lines,
        body_bytes=len(parsed.body.encode("utf-8")),
        est_body_tokens=parsed.est_body_tokens,
        desc_chars=len(desc),
        est_desc_tokens=parsed.est_desc_tokens,
        reference_files=ref_files,
        script_files=script_files,
        has_triggers_eval=has_triggers,
        has_behavioral_eval=has_evals,
        content_sha256=parsed.content_sha256,
    )

    proved = [
        "L1:allowed — agentskills.io frontmatter schema, naming, prompt-injection/Unicode/secret/privacy hygiene",
        "L2:complete — file reference integrity, orphan detection, token/line progressive-disclosure budget, Python AST safety sinks",
    ]
    not_proved = [
        "NOT PROVED: Actual LLM trigger Precision/Recall/F1 (run `skill-gate route-eval`)",
        "NOT PROVED: Behavioral Skill Lift (ΔPass@k vs baseline) & negative transfer (run `skill-gate eval`)",
        "NOT PROVED: Cross-model stability pass^k across target LLM backends",
    ]

    return SkillReport(
        skill_name=skill_name or skill_dir.name,
        skill_path=str(skill_dir),
        visibility=visibility,
        score=total_score,
        grade=score_to_grade(total_score),
        passed=passed,
        hard_blockers=hard_blockers,
        dimensions=dimensions,
        findings=findings,
        metrics=metrics,
        proved=proved,
        not_proved=not_proved,
    )
