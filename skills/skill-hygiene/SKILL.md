---
name: skill-hygiene
description: >-
  Use for periodic skill catalog hygiene audits: pruning zombie/unused skills
  via telemetry, slimming bloated skills (>500 lines / >5000 tokens),
  resolving description collisions, tracking eval debt, and deprecating
  obsolete skills after model upgrades.
  用于定期体检治理Skill仓库：清理僵尸长期未用、瘦身膨胀、消歧冲突、评测债及模型升级淘汰归档。
  Do NOT use for ROI triage (skill-triage), drafting skills (skill-author),
  session diagnosis (skill-retro), or engineering Q&A (prompt-backfill).
  不适用于立项、新建、复盘或问答。
version: 1.0.0
license: MIT
metadata:
  author: zhangkeming0
  category: meta-skill-workflow
  related_skills: [skill-triage, skill-author, skill-retro]
---

# Skill Catalog Hygiene & Deprecation Audit (`skill-hygiene`)

**Core Directive**: Run deterministic catalog diagnostics (`skill-gate` + optional usage telemetry) before recommending any slimming, merging, eval backfill, or deprecation. Report exact quantitative counts across all 4 action buckets and route edits cleanly to downstream skills.

## When to Activate / Hard Non-Trigger Boundaries

- **Activate**: Periodic catalog health checks, pruning unused/stale zombie skills with telemetry, auditing bloated `SKILL.md` files (`>500` lines / `>5000` tokens), resolving Tier 2 description collisions, auditing missing eval debt, or deprecating skills absorbed after a base-model upgrade.
- **Do NOT activate** (route elsewhere immediately):
  - Deciding whether one new idea is worth turning into a skill -> `skill-triage`
  - Drafting, scaffolding, or editing a specific skill -> `skill-author`
  - Diagnosing why a skill failed or misfired in one session -> `skill-retro`
  - General architecture, debugging, or engineering Q&A -> `prompt-backfill`

## 4-Step Audit Workflow

### Step 1 — Run Static & Collision Scan
Generate machine-readable catalog metrics and Tier 2 inter-skill collisions:

```bash
./tools/skill-gate/skill-gate check-repo <skills-dir> --config .skill-gate.json --visibility public --format json > gate.json
```

### Step 2 — Run Deterministic Hygiene Bucketing
Combine `gate.json` with optional usage telemetry via [`scripts/usage_audit.py`](scripts/usage_audit.py):

```bash
python3 scripts/usage_audit.py \
  --gate-json gate.json \
  --usage-file <telemetry.json> \
  --stale-days 60 --max-lines 500 --max-tokens 5000 \
  --format markdown
```

Omit `--usage-file` when telemetry is unavailable; zombie detection degrades gracefully while budget, collision, and eval-debt checks still run.

### Step 3 — Classify Into the 4 Action Buckets
Every audit report MUST cover all 4 deterministic buckets with exact counts:

| Bucket | Quantitative Trigger | Downstream Route |
| :--- | :--- | :--- |
| `slim_down` | `body_lines > 500` or `est_body_tokens > 5000` | Route to `skill-author` (hoist prose into `references/` or split) |
| `merge_or_disambiguate` | Appears in `collisions[]` (`sim >= 0.55` WARN; `>= 0.75` ERROR) | Route to `skill-author` (merge or sharpen negative boundaries) |
| `zombie_or_deprecate` | `use_count == 0` or `last_used_at > stale_days` (`pinned: true` exempt) | Verify post-upgrade ablation -> archive with owner confirmation |
| `missing_eval_debt` | High-usage (`>= 5`) or active skill missing `triggers.json` / `evals.json` | Route to `skill-author` (backfill eval fixtures) |

### Step 4 — Route Remediation & Safe Archival
1. Batch `slim_down`, `merge_or_disambiguate`, and `missing_eval_debt` items as an actionable handoff list for `skill-author`.
2. For post-base-model-upgrade reviews, run Tier 3 ablation (`skill-gate eval --runs 5 --k 3`) and flag skills with `baseline Pass@k >= 0.90` and `ΔPass@k < +0.05` for archival.
3. Never silently delete directories; require explicit confirmation and preserve deprecation metadata per policy.

## Output Discipline (★ = Script-Enforced)

- **★ Four-Bucket Completeness**: Every hygiene audit report must explicitly include all 4 bucket names (`slim_down`, `merge_or_disambiguate`, `zombie_or_deprecate`, `missing_eval_debt`), even when a bucket has `0` items.
- **★ Quantitative Summary**: Report total audited skills, per-bucket counts, and active thresholds (`max_lines`, `max_tokens`, `stale_days`).
- **★ Pinned Exemption Honored**: Skills with `pinned: true` in telemetry are strictly exempt from `zombie_or_deprecate` and listed separately.
- **★ Explicit Routing**: Every non-empty bucket must name its remediation target (`skill-author` or `archive`/`deprecate`).

## On-Demand References

- Quantitative slimming, collision, zombie, and post-model-upgrade ablation thresholds: [`references/deprecation-policy.md`](references/deprecation-policy.md)
- Optional `--usage-file` JSON schema (`use_count`, `last_used_at`, `patch_count`, `state`, `pinned`) and fallback rules: [`references/telemetry-schema.md`](references/telemetry-schema.md)

## Failure Modes & Rationalization Table

| Rationalization / Anti-Pattern | Failure Mode | Required Countermeasure |
| :--- | :--- | :--- |
| "I can eyeball bloated skills without running `skill-gate`" | Misses hidden token bloat, CJK density, and Tier 2 collisions | Always run `skill-gate check-repo --format json` first |
| "`use_count` is 0, so delete it immediately" | Deletes critical low-frequency pinned incident/release runbooks | Honor `pinned: true` exemption; archive only with owner sign-off |
| "Keep obsolete skills after model upgrade just in case" | Causes permanent Tier 1 context tax and negative transfer | Run Tier 3 ablation; archive when `ΔPass@k < +0.05` & baseline `>= 0.90` |
| "Write evals for every zombie skill too" | Wastes authoring effort on skills scheduled for archival | Skip unpinned low-use zombies in `missing_eval_debt`; archive first |
| "Merge colliding skills directly inside hygiene audit" | Blurs audit and editing boundaries; skips static/eval gates | Hand off edits cleanly to `skill-author` |

## Verification

1. **Deterministic Report Contract (★)**: Pipe the generated audit report into:
   ```bash
   python3 scripts/usage_audit.py --check-report < audit_report.md
   ```
   Confirm exit code `0` (`PASS: Valid 4-bucket hygiene report`).
2. **Script Unit Verification**: Run `python3 -m unittest discover -s tests -v` when modifying [`scripts/usage_audit.py`](scripts/usage_audit.py).
3. **Catalog Re-check**: After `skill-author` applies slim/merge/eval fixes, re-run `./tools/skill-gate/skill-gate check-repo <skills-dir> --config .skill-gate.json --visibility public --fail-on-collision` and verify collisions and budget findings dropped to zero.
