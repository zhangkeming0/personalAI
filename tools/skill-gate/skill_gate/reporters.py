"""Reporters: Terminal, JSON, SARIF 2.1.0, GitHub Actions annotations, Markdown summary."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import Severity, SkillReport


def format_terminal(report: SkillReport) -> str:
    status = "PASS" if report.passed else "FAIL"
    lines = [
        "=" * 76,
        f"skill-gate | {report.skill_name}  [{status}]  Score: {report.score:.1f}/100 (Grade {report.grade})  visibility={report.visibility}",
        f"Path: {report.skill_path}",
        f"Metrics: body={report.metrics.body_lines} lines (~{report.metrics.est_body_tokens} tok) | "
        f"desc={report.metrics.desc_chars} chars (~{report.metrics.est_desc_tokens} tok) | "
        f"refs={report.metrics.reference_files} scripts={report.metrics.script_files} | "
        f"evals(triggers={report.metrics.has_triggers_eval}, behavioral={report.metrics.has_behavioral_eval})",
        "-" * 76,
        "Dimensions:",
    ]
    for d in report.dimensions:
        lines.append(
            f"  - {d.name:<16} {d.raw_score:5.1f}/100  (weight {int(d.weight*100):2d}% -> {d.weighted_score:5.1f})  [{d.proof_level.value}]"
        )

    if report.hard_blockers:
        lines.append("-" * 76)
        lines.append(f"HARD BLOCKERS ({len(report.hard_blockers)} — automatic veto):")
        for b in report.hard_blockers:
            lines.append(f"  [BLOCKER] {b}")

    if report.findings:
        lines.append("-" * 76)
        lines.append(f"Findings ({len(report.findings)}):")
        for f in report.findings:
            loc = f"{f.file}:{f.line}" if f.line else f.file
            lines.append(
                f"  [{f.severity.value:<7}] {f.rule_id} ({f.category}, {f.proof_level.value}) {loc}: {f.message}"
            )
            if f.suggestion:
                lines.append(f"            Fix: {f.suggestion}")

    lines.append("-" * 76)
    lines.append("Proof Boundary (anti-illusion declaration):")
    for p in report.proved:
        lines.append(f"  [PROVED]     {p}")
    for np in report.not_proved:
        lines.append(f"  [NOT PROVED] {np}")
    lines.append("=" * 76)
    return "\n".join(lines)


def _escape_gha_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_gha_prop(value: str) -> str:
    return _escape_gha_data(value).replace(":", "%3A").replace(",", "%2C")


def _relative_uri(skill_path: str, rel_file: str, base_dir: Path | None = None) -> str:
    full = Path(skill_path) / rel_file
    root = base_dir or Path.cwd()
    try:
        return full.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return f"{Path(skill_path).name}/{rel_file}"


def format_github_annotations(reports: list[SkillReport], base_dir: Path | None = None) -> str:
    """Emit GitHub Actions workflow commands for inline PR diff annotations."""
    out: list[str] = []
    for r in reports:
        for f in r.findings:
            if f.severity in (Severity.BLOCKER, Severity.ERROR):
                level = "error"
            elif f.severity == Severity.WARN:
                level = "warning"
            else:
                continue
            full_file = _escape_gha_prop(_relative_uri(r.skill_path, f.file, base_dir=base_dir))
            title = _escape_gha_prop(f"{f.rule_id} ({f.category})")
            msg = _escape_gha_data(f.message)
            line_part = f",line={f.line}" if f.line else ""
            out.append(f"::{level} file={full_file}{line_part},title={title}::{msg}")
    return "\n".join(out)


def format_markdown_summary(
    reports: list[SkillReport],
    collisions: list[dict[str, Any]] | None = None,
    strict: bool = False,
) -> str:
    passed = sum(1 for r in reports if r.passed)
    lines = [
        "## skill-gate CI Summary",
        "",
        f"**Skills Evaluated:** {len(reports)} | **Passed:** {passed} | **Failed:** {len(reports) - passed}",
        "",
        "| Skill | Status | Score | Grade | Body Lines (~Tok) | Desc Chars | Blockers | Findings |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in reports:
        st = "PASS" if r.passed else "FAIL"
        lines.append(
            f"| `{r.skill_name}` | **{st}** | {r.score:.1f} | {r.grade} | "
            f"{r.metrics.body_lines} (~{r.metrics.est_body_tokens}) | {r.metrics.desc_chars} | "
            f"{len(r.hard_blockers)} | {len(r.findings)} |"
        )

    if collisions:
        lines.extend([
            "",
            f"### Tier 2 Inter-Skill Collisions ({len(collisions)})",
            "",
            "| Skill A | Skill B | Similarity | Severity |",
            "| :--- | :--- | :---: | :---: |",
        ])
        for c in collisions[:20]:
            lines.append(f"| `{c['skill_a']}` | `{c['skill_b']}` | {c['similarity']:.3f} | {c['severity']} |")

    if strict:
        lines.extend([
            "",
            "> **Strict mode**: any WARN finding is treated as a failure; rows above already reflect that.",
        ])

    lines.extend([
        "",
        "> **Proof Boundary**: Static + AST + Lexical checks prove **L1:allowed / L2:complete** only. "
        "Behavioral Skill Lift and cross-model `pass^k` require Tier 3 (`skill-gate eval`).",
    ])
    return "\n".join(lines)


def format_sarif(
    reports: list[SkillReport],
    collisions: list[dict[str, Any]] | None = None,
    base_dir: Path | None = None,
) -> str:
    """Emit SARIF 2.1.0 JSON for GitHub Code Scanning / GitLab SAST ingestion."""
    results: list[dict[str, Any]] = []
    rules_map: dict[str, dict[str, Any]] = {}

    for r in reports:
        for f in r.findings:
            if f.severity == Severity.INFO:
                continue
            level = "error" if f.severity in (Severity.BLOCKER, Severity.ERROR) else "warning"
            if f.rule_id not in rules_map:
                rules_map[f.rule_id] = {
                    "id": f.rule_id,
                    "shortDescription": {"text": f"{f.category}: {f.rule_id}"},
                    "help": {"text": f.suggestion or f.message},
                }
            results.append(
                {
                    "ruleId": f.rule_id,
                    "level": level,
                    "message": {"text": f"[{r.skill_name}] {f.message}"},
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": _relative_uri(r.skill_path, f.file, base_dir=base_dir)},
                                "region": {"startLine": f.line or 1},
                            }
                        }
                    ],
                }
            )

    for col in collisions or []:
        rule_id = "COLLISION001"
        if rule_id not in rules_map:
            rules_map[rule_id] = {
                "id": rule_id,
                "shortDescription": {"text": "routing: Tier 2 inter-skill description collision"},
                "help": {"text": "Disambiguate overlapping descriptions or merge colliding skills."},
            }
        level = "error" if col.get("severity") == "ERROR" else "warning"
        uri = _relative_uri(str(col.get("path_a", "")), "SKILL.md", base_dir=base_dir)
        results.append(
            {
                "ruleId": rule_id,
                "level": level,
                "message": {
                    "text": (
                        f"Tier 2 description collision: {col.get('skill_a')} <-> {col.get('skill_b')} "
                        f"(sim={float(col.get('similarity', 0.0)):.3f})"
                    )
                },
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": uri},
                            "region": {"startLine": 1},
                        }
                    }
                ],
            }
        )

    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "skill-gate",
                        "version": "1.0.0",
                        "rules": list(rules_map.values()),
                    }
                },
                "results": results,
            }
        ],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2)
