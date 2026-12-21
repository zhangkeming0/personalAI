# personalAI

Personal AI Agent Skills & Plugin Monorepo (`agentskills.io` compliant) with an integrated standalone local gate & CI evaluation engine (`tools/skill-gate`).

## Repository Structure

```text
personalAI/
├── skills/                         # Portable, sanitized, gate-verified Agent Skills
│   └── prompt-backfill/            # v2.0.0 — Reasoning & decision blind-spot backfilling
├── docs/
│   └── initial-skill-gate-prompt-backfill-design.md  # Architecture & audit design doc
├── tools/
│   └── skill-gate/                 # Standalone L1-L4 local gate & CI evaluation toolkit
├── scripts/
│   └── sync_skills.sh              # Sync skills/ to Hermes / Antigravity / omp / Codex / Claude Code
├── .claude-plugin/
│   └── marketplace.json            # Native Claude Code plugin marketplace manifest
├── .githooks/
│   └── pre-commit                  # Staged-snapshot local commit gate (unit tests + Tier 1/2/3)
├── .github/workflows/
│   └── skill-gate.yml              # GitHub Actions CI (unit tests + SARIF + annotations + summary)
└── .skill-gate.json                # Public gate scoring weights & thresholds (local denylist in skill-gate.local.json)
```

## Quickstart

### 1. Enable Local Git Pre-Commit Gate
```bash
git config core.hooksPath .githooks
```
Every commit touching `skills/**` or `tools/skill-gate/**` exports the staged snapshot and runs:
1. `tools/skill-gate/tests` and modified `skills/<name>/tests` unit tests
2. **Tier 1 & Collision** (`check-repo --strict --fail-on-collision`): `agentskills.io` spec, 4-axis score (min 75/100), security/AST scan, public privacy hygiene, and Tier 2 collision blocking
3. **Tier 2** (`route-eval --repo skills --min-f1 0.85`): Offline bilingual (ZH+EN) TF-IDF trigger routing proxy
4. **Tier 3** (`eval --replay --runs 3 --k 3 --min-lift 0.10`): Offline deterministic Skill Lift & negative-transfer verification

### 2. Install Skills Across Agents
- **Multi-Agent (`skills.sh` / Vercel CLI)**: `npx skills add zhangkeming0/personalAI`
- **Claude Code**: `/plugin marketplace add zhangkeming0/personalAI`
- **Hermes Agent**: `hermes skills tap add zhangkeming0/personalAI`
- **Local Symlink Sync**: `./scripts/sync_skills.sh`

### 3. Private Domain Overlays (Never Committed)
Machine-specific or NDA/domain-private context lives strictly outside this repository under `$SKILL_OVERLAY_DIR/<skill-name>/`. Place optional private privacy denylist regexes in a gitignored `skill-gate.local.json` alongside `.skill-gate.json` (or set `SKILL_GATE_PRIVATE_CONFIG`).
