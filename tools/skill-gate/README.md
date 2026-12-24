# skill-gate

Standalone local gate & personal skill repository CI toolkit implementing the **4-Tier (L1–L4) Skill Verification Architecture** (`agentskills.io` + `NVIDIA SkillEvaluator` + `obra/superpowers` + `addyosmani/agent-skills` + `Anthropic skill-creator` + `SkillsBench` + `Hugging Face Upskill`).

Zero external API keys or network calls are required for **Tier 1** (static spec + 4-axis scoring + security/AST/privacy) and **Tier 2** (offline bilingual ZH+EN trigger routing + inter-skill collision detection). **Tier 3** plugs cleanly into any local CLI/agent harness or runs offline replay fixtures in CI.

## Quickstart

```bash
# Make executable (already set)
chmod +x ./tools/skill-gate/skill-gate

# 1. Check a single skill (private mode vs public release mode)
./tools/skill-gate/skill-gate check skills/prompt-backfill --config .skill-gate.json --visibility private
./tools/skill-gate/skill-gate check skills/prompt-backfill --config .skill-gate.json --visibility public --strict

# 2. Audit an entire skills directory + detect Tier 2 inter-skill collisions
./tools/skill-gate/skill-gate check-repo skills --config .skill-gate.json --visibility public --fail-on-collision

# 3. Run Tier 2 offline bilingual trigger routing eval (Precision / Recall / F1 / Rank-1)
./tools/skill-gate/skill-gate route-eval skills/prompt-backfill --repo skills --min-f1 0.85

# 4. Run Tier 3 behavioral A/B Skill Lift, Negative Transfer & pass^k eval
#    4a. Offline replay in CI:
./tools/skill-gate/skill-gate eval skills/prompt-backfill --replay skills/prompt-backfill/evals/replay.json --runs 3 --k 3 --min-lift 0.10 --model-id "ci-replay-fixture"
#    4b. Live local runner (receives SKILL_GATE_PROMPT & SKILL_GATE_SKILL_MD env vars):
./tools/skill-gate/skill-gate eval skills/prompt-backfill --runner-cmd "python3 my_agent_wrapper.py" --runs 5 --k 3 --model-id "claude-sonnet"
#    4c. Role-separated holdout + redacted probe feedback (anti-overfitting):
./tools/skill-gate/skill-gate eval skills/prompt-backfill --runner-cmd "python3 my_agent_wrapper.py" --holdout "$SKILL_OVERLAY_DIR/prompt-backfill/holdout.json" --redacted --runs 3 --k 3 --min-lift 0.10

# 5. Scaffold pre-commit hook + GitHub Actions + GitLab CI into your personal skills repo
./tools/skill-gate/skill-gate init-ci <target-repo-path> --provider all
git -C <target-repo-path> config core.hooksPath .githooks
```

> **Private Privacy Denylist**: Keep public `.skill-gate.json` free of sensitive literals. Put private/internal regex patterns in a gitignored `skill-gate.local.json` alongside `.skill-gate.json` (or point `SKILL_GATE_PRIVATE_CONFIG` to a local file); `skill-gate` merges it automatically.

## Proof-Strength Honesty

Every report explicitly states **what was proved** and **what was NOT proved**:
- **L1:allowed** — Spec compliance, naming, prompt-injection/Unicode/secret/privacy regex hygiene.
- **L2:complete** — Link/anchor existence, orphan detection, progressive disclosure token/line budget, Python AST safety sinks, `evals/decisions.jsonl` decision-ledger schema (`DEC001`), offline bilingual TF-IDF trigger routing & repo collision matrix.
- **L4:verified** — Deterministic behavioral graders over With-Skill vs Baseline runs, Skill Lift ($\Delta$, normalized gain $g$), negative transfer ($\Delta_{\text{non-target}}$), early-fail false-efficiency warning, optional `--holdout` + `--redacted` generalization-gap / anti-overfitting check, and multi-run `pass^k` with explicit `model_id` & `temperature`.
