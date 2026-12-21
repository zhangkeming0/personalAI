# Optional Usage Telemetry Schema (`--usage-file`)

`scripts/usage_audit.py` accepts an optional `--usage-file <telemetry.json>` file to power deterministic zombie detection, pinned exemptions, and high-usage eval-debt prioritization.

## Top-Level Format

A UTF-8 JSON object mapping each `<skill-name>` (matching frontmatter `name` in `SKILL.md`) to a telemetry record object:

```json
{
  "my-active-skill": {
    "use_count": 21,
    "last_used_at": "2026-12-02T09:57:35.240458+00:00",
    "patch_count": 4,
    "state": "active",
    "pinned": false
  },
  "stale-legacy-skill": {
    "use_count": 2,
    "last_used_at": "2026-08-10T14:20:00+00:00",
    "patch_count": 0,
    "state": "active",
    "pinned": false
  },
  "pinned-release-runbook": {
    "use_count": 0,
    "last_used_at": null,
    "patch_count": 1,
    "state": "active",
    "pinned": true
  }
}
```

> A wrapped variant `{"skills": { "<skill-name>": { ... } }}` is also accepted by `scripts/usage_audit.py`.

## Field Reference

| Field | Type | Required | Description |
| :--- | :--- | :---: | :--- |
| `use_count` | `integer` | Yes | Cumulative invocations of the skill. `0` flags `zombie_or_deprecate` unless `pinned: true`. Values `>= 5` elevate `missing_eval_debt` to `priority: high`. |
| `last_used_at` | `string \| null` | Yes | ISO-8601 UTC timestamp (e.g. `2026-12-02T09:57:35+00:00` or `...Z`) of the last invocation, or `null` if never used. |
| `patch_count` | `integer` | No | Number of iterative edits/patches applied to the skill (useful context when assessing churn vs usage). |
| `state` | `string` | No | Lifecycle state: `"active"` (default), `"archived"`, or `"deprecated"`. Archived/deprecated entries are skipped from active remediation buckets. |
| `pinned` | `boolean` | No | When `true`, explicitly exempts the skill from `zombie_or_deprecate` flagging (e.g. low-frequency emergency or quarterly runbooks). Defaults to `false`. |
| `created_at` / `first_seen_at` | `string \| null` | No | Optional ISO-8601 UTC timestamp when the skill was authored or first observed. Skills within the 14-day grace window (`--grace-days 14`) are exempted from `zombie_or_deprecate` and reported under `exempt_grace`. |

### Ignored Auxiliary Fields

Extra fields commonly emitted by agent runtimes (such as `view_count`, `created_by`, `last_viewed_at`, `last_patched_at`, `archived_at`, `patch_generation`) are safely ignored without error.

## Graceful Degradation Rules

1. **No `--usage-file` provided**: `scripts/usage_audit.py` still runs `slim_down`, `merge_or_disambiguate`, and `missing_eval_debt` (treating all discovered skills as active) while reporting `telemetry_loaded: false` and skipping zombie detection.
2. **Skill present in repo but absent from `--usage-file`**: Treated as `use_count = 0`, `pinned = false`, `state = "active"` and flagged in `zombie_or_deprecate` with reason `no_telemetry_record (use_count=0)`.
3. **Malformed `last_used_at`**: Safely ignored (treated as `null`) rather than crashing the audit pipeline.
