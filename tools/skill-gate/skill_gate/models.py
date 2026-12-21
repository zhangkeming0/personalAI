"""Core data models for skill-gate (including L1-L4 proof-strength semantics)."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class Severity(str, Enum):
    BLOCKER = "BLOCKER"  # Hard gate failure (veto regardless of score)
    ERROR = "ERROR"      # Serious defect; deducts points & fails strict gate
    WARN = "WARN"        # Improvement needed; deducts minor points
    INFO = "INFO"        # Informational / positive observation


class ProofLevel(str, Enum):
    """Proof-strength hierarchy (prevents L1-green illusion)."""
    L1_ALLOWED = "L1:allowed"      # Static format/regex/hygiene check passed
    L2_COMPLETE = "L2:complete"    # Quantitative completeness / structural / lexical routing check
    L3_ATTESTED = "L3:attested"    # Signed human/agent review record bound to content hash
    L4_VERIFIED = "L4:verified"    # Reproducible execution: unit test, sandbox A/B, or pass^k


@dataclass
class Finding:
    rule_id: str
    category: str          # correctness | discoverability | reliability | efficiency | security | privacy | routing | behavioral
    severity: Severity
    proof_level: ProofLevel
    message: str
    file: str = "SKILL.md"
    line: int | None = None
    deduction: float = 0.0
    suggestion: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        d["proof_level"] = self.proof_level.value
        return d


@dataclass
class DimensionScore:
    name: str
    weight: float
    raw_score: float       # 0.0 - 100.0
    weighted_score: float  # raw_score * weight
    proof_level: ProofLevel
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "weight": self.weight,
            "raw_score": round(self.raw_score, 2),
            "weighted_score": round(self.weighted_score, 2),
            "proof_level": self.proof_level.value,
            "notes": self.notes,
        }


@dataclass
class SkillMetrics:
    body_lines: int = 0
    body_bytes: int = 0
    est_body_tokens: int = 0
    desc_chars: int = 0
    est_desc_tokens: int = 0
    reference_files: int = 0
    script_files: int = 0
    has_triggers_eval: bool = False
    has_behavioral_eval: bool = False
    content_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SkillReport:
    skill_name: str
    skill_path: str
    visibility: str
    score: float
    grade: str
    passed: bool
    hard_blockers: list[str] = field(default_factory=list)
    dimensions: list[DimensionScore] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    metrics: SkillMetrics = field(default_factory=SkillMetrics)
    proved: list[str] = field(default_factory=list)
    not_proved: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_name": self.skill_name,
            "skill_path": self.skill_path,
            "visibility": self.visibility,
            "score": round(self.score, 2),
            "grade": self.grade,
            "passed": self.passed,
            "hard_blockers": self.hard_blockers,
            "dimensions": [d.to_dict() for d in self.dimensions],
            "findings": [f.to_dict() for f in self.findings],
            "metrics": self.metrics.to_dict(),
            "proof_boundary": {
                "proved": self.proved,
                "not_proved": self.not_proved,
            },
        }


def score_to_grade(score: float) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"
