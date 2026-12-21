# Skill Hygiene & Deprecation Policy

Quantitative thresholds and lifecycle rules used by `skill-hygiene` to classify, remediate, and archive skills without guesswork or silent deletions.

## 1. Context Budget Thresholds (`slim_down`)

Always-loaded and Tier-2 skill text consumes finite context and increases negative transfer when bloated.

| Metric | Healthy | Warning (Review) | Hard Trigger (`slim_down`) | Remediation (`skill-author`) |
| :--- | :---: | :---: | :---: | :--- |
| `SKILL.md` body lines | `<= 350` | `351–500` | `> 500` | Hoist tables, long examples, and policies into `references/` (1 level deep) |
| `SKILL.md` est. body tokens | `<= 3500` | `3501–5000` | `> 5000` | Split monolithic workflow into focused modules or lazy-loaded references |
| Frontmatter `description` | `<= 150` tok (`<= 1024` chars) | `151–220` tok | `> 220` tok or `> 1024` chars | Compress Tier 1 routing keywords; preserve explicit positive + negative boundaries |

## 2. Collision & Overlap Policy (`merge_or_disambiguate`)

Derived from Tier 2 bilingual TF-IDF cosine similarity (`skill-gate check-repo --collision-threshold 0.55`):

| Similarity (`sim`) | Severity | Action | Route |
| :---: | :---: | :--- | :--- |
| `< 0.55` | Pass | No collision action required | — |
| `0.55 – 0.74` | `WARN` | **Disambiguate**: sharpen each skill's `description`, add mutual `Do NOT use for ...` clauses, and add cross-negative queries in `evals/triggers.json` | `skill-author` |
| `>= 0.75` | `ERROR` | **Merge or Hard Split**: consolidate overlapping skills into one canonical owner, or prove distinct behavioral boundaries with Tier 2 `route-eval` F1 `>= 0.85` on both | `skill-author` |

## 3. Zombie & Staleness Policy (`zombie_or_deprecate`)

Evaluated when `--usage-file` telemetry is provided:

| Condition | Default Threshold | Classification | Exception |
| :--- | :---: | :--- | :--- |
| Never triggered | `use_count == 0` | `zombie_or_deprecate` | Exempt if `pinned: true` or newly authored within 14-day grace window |
| Dormant / stale | `now - last_used_at > 60 days` | `zombie_or_deprecate` | Exempt if `pinned: true` (e.g., quarterly release / incident runbooks; review every 180d) |
| Already inactive | `state in ("archived", "deprecated")` | Skipped from active remediation | Keep archive metadata intact |

**Hard Rule on Pinned Skills**: `scripts/usage_audit.py` automatically exempts `pinned: true` skills from `zombie_or_deprecate` and lists them under `exempt_pinned`. Never unpin or archive a pinned skill without explicit owner approval.

## 4. Evaluation Debt Policy (`missing_eval_debt`)

A skill without regression fixtures cannot prove trigger accuracy or behavioral lift.

| Priority | Criteria | Required Backfill (`skill-author`) |
| :---: | :--- | :--- |
| **High** | `use_count >= 5` and missing `evals/triggers.json` or `evals/evals.json` | Immediately add bilingual triggers (`min-f1 >= 0.85`) and behavioral A/B evals |
| **Medium** | Active (non-zombie, non-archived) skill missing either eval file | Schedule backfill in next hygiene cycle |
| **Skip** | Unpinned zombie skill (`zombie_or_deprecate` with `use_count < 5`) | Do not invest eval debt into a candidate for archival; decide archive vs revive first |

## 5. Post-Base-Model-Upgrade Ablation Deprecation

Stronger base models progressively absorb instructions that previously required dedicated skills. After a major base-model upgrade, run a Tier 3 ablation sweep (`skill-gate eval --runs 5 --k 3`) on active skills:

| Ablation Outcome | Quantitative Rule | Decision |
| :--- | :--- | :--- |
| **Native Absorption** | `baseline Pass@k >= 0.90` **AND** Skill Lift `ΔPass@k < +0.05` across `>= 5` runs | **Deprecate & Archive** (skill adds token overhead with negligible lift) |
| **Negative Transfer** | `non_target` pass rate drops by `> 0.05` vs baseline | **Quarantine -> Slim/Disambiguate** via `skill-author`; archive if regression persists |
| **Retained Value** | `ΔPass@k >= +0.10` and `negative_transfer == 0` | **Keep Active** and record model-id benchmark timestamp |

## 6. Safe Archival Protocol

1. **Never blindly delete** (`rm -rf`) a skill directory during an automated audit.
2. Require explicit human confirmation with evidence (`use_count`, `last_used_at`, or ablation `ΔPass@k`).
3. Mark telemetry `state: "archived"` (or move into an archive folder) with a 1-line note recording the date, reason (`zombie` / `merged` / `absorbed-by-model`), and replacement skill name if merged.
