#!/usr/bin/env bash
# Sync skills/ from personalAI into Hermes, Antigravity (agy), omp, Codex, or Claude Code skill directories.
# Usage:
#   ./scripts/sync_skills.sh [--copy] [--force] [--dry-run] [--with-omp-dir] [--with-codex] [--with-claude]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HERMES_DIR="${HERMES_HOME:-${HOME}/.hermes}"
MODE="symlink"
DRY_RUN=0
FORCE=0
WITH_OMP_DIR=0
WITH_CODEX=0
WITH_CLAUDE=0

for arg in "$@"; do
  case "$arg" in
    --copy) MODE="copy" ;;
    --force) FORCE=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --with-omp-dir) WITH_OMP_DIR=1 ;;
    --with-codex) WITH_CODEX=1 ;;
    --with-claude) WITH_CLAUDE=1 ;;
    -h|--help)
      echo "Usage: $0 [--copy] [--force] [--dry-run] [--with-omp-dir] [--with-codex] [--with-claude]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

get_hermes_category() {
  local skill_md="$1"
  # Parse YAML frontmatter only (between first and second '---' lines)
  if awk 'NR==1 && $0 ~ /^---[[:space:]]*$/ {in_fm=1; next} in_fm && $0 ~ /^---[[:space:]]*$/ {exit} in_fm {print}' "$skill_md" 2>/dev/null | grep -Eq '^[[:space:]]*category:[[:space:]]*meta-skill-workflow([[:space:]]*#.*)?$'; then
    echo "meta-workflow"
  else
    echo "software-development"
  fi
}

install_one() {
  local src="$1"
  local dest="$2"
  local parent
  parent="$(dirname "$dest")"

  if [[ $DRY_RUN -eq 1 ]]; then
    echo "[DRY-RUN:${MODE}] ${dest} -> ${src}"
    return 0
  fi

  mkdir -p "$parent"
  if [[ "$MODE" == "symlink" ]]; then
    if [[ -L "$dest" || ! -e "$dest" ]]; then
      ln -sfn "$src" "$dest"
      echo "[LINK] ${dest} -> ${src}"
    else
      echo "[SKIP] Real directory exists at ${dest}; back up or pass --copy --force to replace"
    fi
  else
    if [[ -e "$dest" && ! -L "$dest" && $FORCE -ne 1 ]]; then
      echo "[SKIP] Refusing to overwrite existing real path at ${dest} without --force"
      return 0
    fi
    rm -rf "$dest"
    cp -r "$src" "$dest"
    echo "[COPY] ${src} -> ${dest}"
  fi
}

for skill_dir in "${REPO_ROOT}"/skills/*; do
  [[ -f "${skill_dir}/SKILL.md" ]] || continue
  skill_name="$(basename "$skill_dir")"

  # cli-report is scoped strictly to AGY + Hermes (keep OMP native reporting untouched)
  if [[ "$skill_name" == "cli-report" ]]; then
    if [[ -d "${HOME}/.gemini/config" ]]; then
      install_one "$skill_dir" "${HOME}/.gemini/config/skills/${skill_name}"
    fi
    if [[ -d "${HERMES_DIR}/skills" ]]; then
      hermes_cat="$(get_hermes_category "${skill_dir}/SKILL.md")"
      install_one "$skill_dir" "${HERMES_DIR}/skills/${hermes_cat}/${skill_name}"
    fi
    continue
  fi

  # 1. Antigravity (agy) & omp shared standard directory (~/.agents/skills)
  install_one "$skill_dir" "${HOME}/.agents/skills/${skill_name}"

  # 2. Hermes Agent (${HERMES_HOME:-~/.hermes}/skills/<category>/<skill-name>)
  if [[ -d "${HERMES_DIR}/skills" ]]; then
    hermes_cat="$(get_hermes_category "${skill_dir}/SKILL.md")"
    install_one "$skill_dir" "${HERMES_DIR}/skills/${hermes_cat}/${skill_name}"
  fi

  # 3. Optional dedicated omp agent skills dir (~/.omp/agent/skills)
  if [[ $WITH_OMP_DIR -eq 1 && -d "${HOME}/.omp/agent" ]]; then
    install_one "$skill_dir" "${HOME}/.omp/agent/skills/${skill_name}"
  fi

  # 4. Optional Codex skills dir (~/.codex/skills)
  if [[ $WITH_CODEX -eq 1 && -d "${HOME}/.codex" ]]; then
    install_one "$skill_dir" "${HOME}/.codex/skills/${skill_name}"
  fi

  # 5. Optional Claude Code skills dir (~/.claude/skills)
  if [[ $WITH_CLAUDE -eq 1 && -d "${HOME}/.claude" ]]; then
    install_one "$skill_dir" "${HOME}/.claude/skills/${skill_name}"
  fi
done

# 5. Optional cli-report native host adapters (Hermes widget + plugin only)
CLI_REPORT_ASSETS="${REPO_ROOT}/skills/cli-report/assets"
if [[ -d "${CLI_REPORT_ASSETS}" && -d "${HERMES_DIR}" ]]; then
  install_one "${CLI_REPORT_ASSETS}/hermes-cli-report-widget.mjs" "${HERMES_DIR}/tui-widgets/cli-report.mjs"
  install_one "${CLI_REPORT_ASSETS}/hermes-plugin.yaml" "${HERMES_DIR}/plugins/cli-report/plugin.yaml"
  install_one "${CLI_REPORT_ASSETS}/hermes-cli-report-plugin.py" "${HERMES_DIR}/plugins/cli-report/__init__.py"
  echo "[NOTE] Run 'hermes plugins enable cli-report' to activate the Hermes cli-report plugin."
fi
