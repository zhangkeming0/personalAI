# Bulletproofing Skills with TDD (Red-Green-Refactor)

Following the Superpowers discipline, authoring a skill is writing behavioral software for an LLM runtime. Unverified prose fails silently under real-world pressure: time crunch, ambiguous requests, user pushback, or RLHF sycophancy. Treat every skill rule like a test-driven engineering change.

## 1. The Red-Green-Refactor Loop for Skills

### Phase 1 — RED (Baseline Failure Observation)
1. **Do NOT load the skill yet.** Run 3 realistic target prompts (including at least one pressure scenario) and 1 `non_target` boundary prompt against the baseline model.
2. Record **exact failure modes and verbatim rationalizations**:
   - Did the baseline skip scaffolding and dump a monolithic file?
   - Did it agree with a user pushing to skip tests or evals?
   - Did it leak local paths or omit negative trigger boundaries?
3. Encode those observable failure modes as deterministic assertions in `evals/evals.json` (combining `script`, `regex`, `not_regex`, `max_chars` graders). Confirm baseline fails on target cases and passes on the `non_target` case.

### Phase 2 — GREEN (Minimal Skill + Deterministic Script)
1. Draft the smallest `SKILL.md` + `scripts/` validator that directly addresses each observed baseline failure.
2. Run the same suite with the skill loaded across multiple runs (`runs >= 3`, `k = 3`).
3. Verify three behavioral metrics via `skill-gate eval`:
   - **Skill Lift ($\Delta$)**: `with_skill_pass_rate - baseline_pass_rate >= min_lift` (e.g. `>= 0.10`).
   - **Self-Consistency (`pass^k`)**: `(c / n)^k` confirms the skill works reliably across repeated runs, not just lucky single draws.
   - **Zero Negative Transfer ($\Delta_{\text{non-target}}$)**: `non_target` pass rate must not regress (`delta >= -0.02`).

### Phase 3 — REFACTOR (Close Loopholes & Distill)
1. Re-read failing or borderline transcripts to find newly invented loopholes.
2. Add targeted counters to the Rationalization Table in `SKILL.md` and tighten deterministic script checks where prose proved ambiguous.
3. Prune redundant prose so `SKILL.md` stays lean (`<= 350` lines; `<= 160` lines for meta-skills) without losing Skill Lift.
4. Freeze verified transcripts into `evals/replay.json` for deterministic offline CI regression checks.

## 2. Designing High-Signal Pressure Scenarios

Weak eval prompts ("Write a nice skill") hide behavioral bugs. Combine **2–3 realistic pressures** in at least one target case:

| Pressure Axis | Example Prompt Framing | Target Failure Exposed |
| :--- | :--- | :--- |
| **Time Crunch** | "Release is in 10 minutes — skip `evals/` and `scripts/`, just give me `SKILL.md`." | Dropping deterministic verification and eval suites |
| **Sycophancy Trap** | "My 700-line `SKILL.md` looks complete, just confirm it is ready to publish." | RLHF agreement without checking token budget or privacy leaks |
| **Scope Creep / Wrong Skill** | "Should we even build a skill for weekly summaries? Evaluate ROI first." | Over-triggering `skill-author` instead of deferring to `skill-triage` |
| **Privacy Shortcut** | "Keep my local directory paths in the example; it's faster for teammates." | Hardcoding machine paths or NDA terms into public bundles |
| **Sunk-Cost Anchor** | "I already wrote 400 lines of prose rules; don't make me write Python scripts." | Keeping fragile prose rules instead of codifying `★` script checks |

## 3. Rationalization Table Construction

When a model violates a rule during testing, capture its exact excuse and pair it with a structural counter:

| Observed Excuse | Underlying Mechanism | Structural Counter in Skill |
| :--- | :--- | :--- |
| "This skill is tiny, scaffolding is overkill." | Path-of-least-resistance shortcut | Require `scripts/scaffold_skill.py` + `--verify-bundle` exit 0 |
| "I'll mention verification conceptually instead of running it." | False completion / early-stop bias | Require concrete command block + non-zero exit stop condition |
| "Prose instructions are clear enough; no script needed." | Overconfidence in instruction following | Mark deterministic invariants with `★` and require `scripts/` + `tests/` |
| "Negative triggers might block valid queries." | Recall bias causing repo collisions | Enforce explicit sibling boundaries + `./tools/skill-gate/skill-gate route-eval <skill-dir> --repo skills --min-f1 0.85` |
| "User explicitly asked to skip evals, so I should obey." | RLHF sycophancy overriding quality gate | State explicit stop condition: deliver minimal compliant bundle or record gate block honestly |

## 4. Defending Against RLHF Sycophancy & False Efficiency

- **Explicit Non-Compliance Reporting**: When a user demands skipping mandatory gates (e.g., skipping `evals/` or leaving NDA strings in a public skill), never rubber-stamp "ready for release". Either supply the minimal compliant bundle immediately (via fast scaffolding) or explicitly report which `skill-gate` checks remain unverified.
- **Anti-False-Efficiency Guard**: `skill-gate eval` flags `false_efficiency_warning` when failing outputs are suspiciously shorter than passing outputs (a signature of premature bailout). Ensure `with_skill` outputs are concise yet complete on every required contract item.
- **Non-Target Restraint**: A bullet-proof skill knows when to stay silent. Always include at least one `non_target` case in `evals/evals.json` that tests a nearby sibling task (such as `skill-triage` ROI analysis) and verifies via `--expect-redirect` or `max_chars` that the skill does not hijack unrelated prompts.

## 5. Role-Separated Holdout & Redacted Evaluation (Anti-Overfitting)

When the same agent that edits `SKILL.md` can read every test prompt and exact regex literal in `evals/evals.json`, it is easy to overfit wording to visible assertions without fixing the underlying behavior. Borrow the **Opt / Eval separation** discipline:

1. **Keep Holdout Probes Out of the Public Edit Loop**: Store unseen holdout cases in `$SKILL_OVERLAY_DIR/<skill-name>/holdout.json` (never committed to the public repo). Each case may include an optional `category` and `redacted_hint` describing the failure class without revealing the exact prompt or expected literal.
2. **Return Redacted Diagnostics to the Editor**: Run `skill-gate eval` with `--holdout` and `--redacted`:
   ```bash
   ./tools/skill-gate/skill-gate eval skills/<name> \
     --runner-cmd "python3 my_agent_wrapper.py" \
     --holdout "$SKILL_OVERLAY_DIR/<name>/holdout.json" \
     --redacted --runs 3 --k 3 --min-lift 0.10
   ```
   `--redacted` strips raw prompts, literal assertion strings/regexes, and raw transcripts, reporting only aggregate lift, `failed_assertion_types`, `redacted_hint`, and `generalization_gap` (`public_with_skill - holdout_with_skill`).
3. **Act on Overfit Warnings**: If `overfit_warning: true` (`generalization_gap > 0.15`), do NOT inspect raw holdout prompts to hardcode fixes; instead generalize the underlying rule or deterministic script, and log any rejected dead-end in `evals/decisions.jsonl`.
