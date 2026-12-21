"""Tier 2 offline bilingual (ZH+EN) routing evaluator & inter-skill collision detector.

Zero LLM cost: uses bilingual word + CJK character bigram TF-IDF cosine similarity
with negative-clause awareness to detect:
1. Trigger Precision / Recall / F1 / Rank-1 accuracy against evals/triggers.json.
2. Inter-skill semantic collision / duplication across a personal skills repo
   (analogous to NVIDIA SkillEvaluator Tier 2 + Addy Osmani Tier 2 lexical router).
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .parser import discover_skill_dirs, parse_skill_dir

EN_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_\-]{1,}")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
NEG_SPLIT_RE = re.compile(
    r"(?i)(?:do\s+not\s+(?:use|trigger|activate)|don't\s+(?:use|trigger)|not\s+for|不(?:适用|启用|触发|用于))"
)
QUERY_NEG_CLAUSE_RE = re.compile(
    r"(?i)(?:(?<!要)(?:不要|无需|无须|不用|不必|禁止|避免)|don't|do not|no need to|without|avoid)[^，。；,;！？!?]*"
)

EN_STOPWORDS = {
    "the", "and", "for", "with", "when", "use", "this", "that", "from", "into",
    "your", "you", "are", "not", "can", "will", "should", "user", "asks", "skill",
    "tool", "help", "helps", "about", "any", "all", "only", "also", "then", "than",
    "or", "in", "on", "to", "of", "is", "it", "be", "do", "as", "at", "by", "no",
    "if", "we", "us", "my", "an", "our", "without", "pure", "direct", "simple",
    "just", "only", "what", "how", "why", "its", "their", "have", "has", "been",
}


def tokenize_bilingual(text: str) -> list[str]:
    """Extract normalized English words and CJK unigrams + bigrams for ZH+EN TF-IDF."""
    lower = text.lower()
    tokens: list[str] = []
    for w in EN_WORD_RE.findall(lower):
        if w not in EN_STOPWORDS:
            tokens.append(w)
            # Simple stem normalization for common suffixes
            for suf in ("ing", "ed", "es", "s"):
                if len(w) > 4 and w.endswith(suf):
                    tokens.append(w[: -len(suf)])
                    break
    for run in CJK_RUN_RE.findall(text):
        # Emit CJK bigrams (strong phrase signal) + unigrams for 1-char terms
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
    return tokens


def strip_query_negation(query: str) -> str:
    """Drop clauses the user explicitly asks not to do, so `不要展开汇报` cannot trigger a reporter."""
    return QUERY_NEG_CLAUSE_RE.sub(" ", query)


def mentions_skill_name(query: str, skill_name: str) -> bool:
    """True when the query names the skill literally, including the `name` / `name skill` forms."""
    return re.search(rf"(?i)(?<![\w-]){re.escape(skill_name)}(?![\w-])", query) is not None


def _split_pos_neg_description(desc: str) -> tuple[str, str]:
    m = NEG_SPLIT_RE.search(desc)
    if not m:
        return desc, ""
    return desc[: m.start()], desc[m.start() :]


class BilingualTFIDFIndex:
    def __init__(self, docs: dict[str, str]) -> None:
        self.doc_ids = list(docs.keys())
        self.pos_tokens: dict[str, list[str]] = {}
        self.neg_tokens: dict[str, set[str]] = {}
        df: Counter[str] = Counter()

        for doc_id, text in docs.items():
            pos_text, neg_text = _split_pos_neg_description(text)
            toks = tokenize_bilingual(pos_text)
            self.pos_tokens[doc_id] = toks
            # Only treat terms unique to the negative clause as negative-trigger penalties
            self.neg_tokens[doc_id] = set(tokenize_bilingual(neg_text)) - set(toks)
            for t in set(toks):
                df[t] += 1

        n_docs = max(1, len(docs))
        self.idf: dict[str, float] = {
            t: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0 for t, freq in df.items()
        }
        self.vectors: dict[str, dict[str, float]] = {}
        for doc_id, toks in self.pos_tokens.items():
            self.vectors[doc_id] = self._vectorize(toks)

    def _vectorize(self, toks: list[str]) -> dict[str, float]:
        if not toks:
            return {}
        counts = Counter(toks)
        total = float(len(toks))
        vec = {t: (c / total) * self.idf.get(t, 1.5) for t, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {t: v / norm for t, v in vec.items()}

    @staticmethod
    def cosine(v1: dict[str, float], v2: dict[str, float]) -> float:
        if not v1 or not v2:
            return 0.0
        if len(v1) > len(v2):
            v1, v2 = v2, v1
        return sum(val * v2.get(k, 0.0) for k, val in v1.items())

    def score_query(self, query: str) -> list[tuple[str, float]]:
        q_toks = tokenize_bilingual(query)
        q_vec = self._vectorize(q_toks)
        q_set = set(q_toks)
        scored: list[tuple[str, float]] = []
        for doc_id in self.doc_ids:
            sim = self.cosine(q_vec, self.vectors[doc_id])
            # Penalize if query explicitly matches negative boundary terms of this skill
            neg_overlap = len(q_set & self.neg_tokens[doc_id])
            if neg_overlap > 0:
                sim = max(0.0, sim - 0.15 * neg_overlap)
            scored.append((doc_id, sim))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored


def detect_repo_collisions(
    repo_root: Path,
    threshold: float = 0.55,
) -> list[dict[str, Any]]:
    """Detect high-overlap skill descriptions across a repository (Tier 2 dedup)."""
    skill_dirs = discover_skill_dirs(repo_root)
    docs: dict[str, str] = {}
    paths: dict[str, str] = {}
    for sd in skill_dirs:
        p = parse_skill_dir(sd)
        name = str(p.frontmatter.get("name") or sd.name)
        desc = str(p.frontmatter.get("description") or "")
        docs[name] = f"{name} {desc}"
        paths[name] = str(sd)

    index = BilingualTFIDFIndex(docs)
    collisions: list[dict[str, Any]] = []
    names = index.doc_ids
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            sim = index.cosine(index.vectors[names[i]], index.vectors[names[j]])
            if sim >= threshold:
                collisions.append(
                    {
                        "skill_a": names[i],
                        "skill_b": names[j],
                        "similarity": round(sim, 3),
                        "path_a": paths[names[i]],
                        "path_b": paths[names[j]],
                        "severity": "ERROR" if sim >= 0.75 else "WARN",
                    }
                )
    collisions.sort(key=lambda c: c["similarity"], reverse=True)
    return collisions


def evaluate_triggers(
    skill_dir: Path,
    repo_root: Path | None = None,
    triggers_path: Path | None = None,
    min_sim: float = 0.04,
    min_f1: float = 0.80,
) -> dict[str, Any]:
    """Run deterministic Tier 2 lexical trigger routing evaluation on evals/triggers.json."""
    tpath = triggers_path or (skill_dir / "evals" / "triggers.json")
    if not tpath.is_file():
        raise FileNotFoundError(f"Trigger dataset not found: {tpath}")

    data = json.loads(tpath.read_text(encoding="utf-8"))
    target_parsed = parse_skill_dir(skill_dir)
    target_name = str(target_parsed.frontmatter.get("name") or skill_dir.name)
    target_desc = str(target_parsed.frontmatter.get("description") or "")

    # Build catalog index (either whole repo or single target + synthetic distractors)
    docs: dict[str, str] = {}
    if repo_root and repo_root.is_dir():
        for sd in discover_skill_dirs(repo_root):
            p = parse_skill_dir(sd)
            nm = str(p.frontmatter.get("name") or sd.name)
            docs[nm] = f"{nm} {p.frontmatter.get('description', '')}"
    docs[target_name] = f"{target_name} {target_desc}"

    index = BilingualTFIDFIndex(docs)

    cases: list[dict[str, Any]] = []
    if isinstance(data, dict):
        for q in data.get("should_trigger", []):
            cases.append({"query": q if isinstance(q, str) else q["query"], "should_trigger": True})
        for q in data.get("should_not_trigger", []):
            cases.append({"query": q if isinstance(q, str) else q["query"], "should_trigger": False})
    elif isinstance(data, list):
        cases = data

    tp = fp = tn = fn = 0
    rank1_hits = 0
    pos_total = 0
    details: list[dict[str, Any]] = []

    for c in cases:
        query = str(c["query"])
        expected = bool(c["should_trigger"])
        effective = strip_query_negation(query)
        ranked = index.score_query(effective)
        target_score = next((s for nm, s in ranked if nm == target_name), 0.0)
        top_name, top_score = ranked[0] if ranked else ("", 0.0)
        # Triggered if target meets min_sim and is either Rank-1 or within 85% of top score
        predicted = (target_score >= min_sim) and (
            top_name == target_name or target_score >= top_score * 0.85
        )
        # An explicitly named skill outranks lexical overlap with other skills' descriptions
        if mentions_skill_name(effective, target_name):
            predicted = True
        elif top_name != target_name and mentions_skill_name(effective, top_name):
            predicted = False

        if expected:
            pos_total += 1
            if top_name == target_name and target_score >= min_sim:
                rank1_hits += 1
            if predicted:
                tp += 1
            else:
                fn += 1
        else:
            if predicted:
                fp += 1
            else:
                tn += 1

        details.append(
            {
                "query": query,
                "expected": expected,
                "predicted": predicted,
                "correct": predicted == expected,
                "target_score": round(target_score, 4),
                "top_skill": top_name,
                "top_score": round(top_score, 4),
            }
        )

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    rank1_rate = rank1_hits / pos_total if pos_total > 0 else 0.0
    fp_rate = fp / (fp + tn) if (fp + tn) > 0 else 0.0

    return {
        "skill_name": target_name,
        "proof_level": "L2:complete (offline bilingual TF-IDF lexical router; NOT live LLM routing)",
        "catalog_size": len(docs),
        "total_cases": len(cases),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "rank1_accuracy": round(rank1_rate, 4),
        "fp_rate": round(fp_rate, 4),
        "min_f1": min_f1,
        "passed": f1 >= min_f1,
        "failures": [d for d in details if not d["correct"]],
        "all_results": details,
    }
