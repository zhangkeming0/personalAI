# Progressive Disclosure & Context Distillation Guide

Agent Skills compete with user tasks, code files, and conversation history for a finite context window. Over-stuffed skills degrade reasoning quality and trigger negative transfer on unrelated tasks. This guide defines the 3-tier loading architecture, rule altitude, script codification criteria, and privacy boundaries enforced by `skill-author`.

## 1. Three-Tier Token Budgets

| Tier | Loaded When | Artifact | Recommended Budget | Hard Gate (`skill-gate`) |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1: Discovery** | Always on (system catalog) | YAML `name` + `description` | `<= 150–190` est tokens | Warn `> 220` tokens; Error `> 1024` chars |
| **Tier 2: Core Workflow** | Only when skill triggers | `SKILL.md` body | `<= 160` lines (meta) / `<= 350` lines (general), `<= 3500` tokens | Warn `> 350` lines; Error `> 500` lines or `> 5000` tokens |
| **Tier 3: On-Demand Detail** | Lazy-loaded by explicit link or subprocess | `references/*.md`, `scripts/*.py`, `evals/*.json` | Focused per topic; scripts execute out-of-band | `SPEC009` if `references/` nested `> 1` level; `REF004` on orphan files |

### Tier 1 Front-Loading Rules
- Put **positive activation cues** first (`Use when ...` + `用于...`), using concrete task verbs and domain nouns.
- Put **negative trigger boundaries** second (`Do NOT trigger for ...` + `不适用于...`), naming sibling skills and excluded tasks explicitly so lexical routers penalize false positives cleanly.
- Maintain **ZH+EN language parity**: if the body contains Chinese guidance, include concise Chinese trigger keywords in `description` to prevent `DISC004`.

## 2. Rule Altitude Calibration

Keep instructions at the right altitude so the model neither loses invariants nor drowns in brittle micromanagement:

- **High Altitude (belongs in `SKILL.md`)**:
  - Trigger boundaries and sibling skill handoffs.
  - Ordered workflow stages, hard invariants, and stopping conditions.
  - Explicit `★` markers distinguishing code-enforced rules from advisory guidance.
  - Concise failure-mode / rationalization table and exact verification commands.
- **Low Altitude (belongs in `references/*.md`)**:
  - Extended rubrics, scoring matrices, domain checklists, and worked examples.
  - Detailed rationale, academic/engineering citations, and protocol schemas.
- **Avoid Mid-Altitude Bloat**:
  - Never repeat the same rule in three different paragraphs.
  - Never paste long script source code or raw JSON fixtures inside `SKILL.md`; invoke scripts via CLI and link files directly.

## 3. One-Level `references/` & Zero-Orphan Invariant

1. Store all reference markdown files directly under `references/<topic>.md` — **never** nest subdirectories such as `references/sub/foo.md` (`SPEC009`).
2. Every file under `references/` and `scripts/` MUST be explicitly linked from `SKILL.md` with a clear **"when to read / when to run"** cue (`REF004`).
3. Every markdown link and relative anchor (`references/file.md#heading`) MUST resolve cleanly (`REF001`, `REF002`, `REF003`).
4. Never leave template placeholders (`<YOUR_...>` or unfinished markers) in `SKILL.md` or `references/` (`SPEC008`).

## 4. When to Codify Prose into `scripts/`

Prose instructions are probabilistic; Python scripts are deterministic. Move a rule into `scripts/` whenever it meets any of these criteria:

| Criterion | Keep in Prose (`SKILL.md` / `references/`) | Codify in `scripts/` + `tests/` |
| :--- | :--- | :--- |
| Check type | Semantic judgment, design trade-offs, tone | Regex, JSON schema, directory layout, counts, AST/security scans |
| Repeatability | Context-dependent adaptation | Identical pass/fail oracle across models and runs |
| Failure cost | Minor style drift | Structural corruption, missing files, security/privacy leak |
| Runtime context cost | Short principle (`< 3` lines) | Multi-step validation better executed via exit code than tokens |

### Mandatory Script Safety Rules (`AST001`–`AST006`)
- Use **zero-dependency Python 3 stdlib** so scripts run identically in CI and local sandboxes.
- Never call `eval`, `exec`, `__import__`, `os.system`, `os.popen`, `subprocess(..., shell=True)`, `pickle.loads`, or unsafe `yaml.load`.
- For any file write: reject symlinks with `Path.is_symlink()` first, write to `tempfile.NamedTemporaryFile(dir=parent, delete=False)`, flush/sync, and commit via `os.replace()`.
- Always use raw string literals (`r"..."`) for regular expressions to avoid Python 3.12+ `SyntaxWarning` (`AST006`).

## 5. `$SKILL_OVERLAY_DIR` Privacy & Public Distribution Boundary

Public skills must remain portable and leak-free across machines, employers, and repositories:

- **Forbidden in public skill bundles** (`PRIV001`, `PRIV002`, `SEC007`):
  - Machine-specific paths (user home directories, drive letters, local vault paths).
  - Proprietary repo/engine identifiers, internal domains, or employer-sensitive career phrasing.
  - API keys, tokens, or private key headers.
- **Local Overlay Mounting Protocol**:
  - Store private domain terminology, internal CLI flags, or proprietary workflows outside the public repo at `$SKILL_OVERLAY_DIR/<skill-name>/overlay.md`.
  - Document the optional overlay hook in `SKILL.md` or `references/` without hardcoding any absolute path.
  - Validate every public release with `./tools/skill-gate/skill-gate check <skill-dir> --config .skill-gate.json --visibility public --strict` before committing.
