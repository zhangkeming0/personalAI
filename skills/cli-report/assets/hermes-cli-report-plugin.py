"""Hermes Agent plugin for cli-report preview URLs.

- `transform_llm_output`: accepts Hermes's real keyword payload (`response_text`,
  `platform`, `session_id`, `turn_id`, `model`) and appends a single Ctrl+Click-able
  `http://127.0.0.1:<port>/...` preview line when a fresh report was published in the
  current turn (within 120s) on explicit interactive `cli`/`tui` platforms.
  Note: Hermes persists transformed replies with the current assistant turn (preserving
  the prompt-cache prefix; ~12 extra tokens in subsequent history). For strict 0-token
  history, use the `/cli-report` TUI widget or `/cli-report-url` command without enabling
  this plugin.
- `/cli-report-url`: prints the latest published report preview URL and hub link.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

HOOKS = ("transform_llm_output",)
_LAST_ANNOUNCED_KEY = ""
_INTERACTIVE_PLATFORMS = frozenset({"cli", "tui"})


def _report_dir() -> Path:
    env_dir = os.environ.get("CLI_REPORT_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "state")
    return base / "cli-report" / "reports"


def _read_latest() -> Optional[Dict[str, Any]]:
    latest = _report_dir() / "latest.json"
    if not latest.is_file() or latest.is_symlink():
        return None
    try:
        data = json.loads(latest.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def on_transform_llm_output(
    response_text: str = "",
    *,
    platform: Optional[str] = None,
    session_id: str = "",
    turn_id: str = "",
    **_kwargs: Any,
) -> Optional[str]:
    """Append fresh clickable preview URL once on explicit interactive cli/tui platforms."""
    global _LAST_ANNOUNCED_KEY
    if not response_text or len(response_text) < 40:
        return None
    norm_platform = (platform or "").strip().lower()
    if norm_platform not in _INTERACTIVE_PLATFORMS:
        return None
    latest = _read_latest()
    if not latest:
        return None
    url = str(latest.get("url") or "")
    ts = float(latest.get("timestamp") or 0.0)
    if not url.startswith("http://127.0.0.1:") or (time.time() - ts) > 120.0:
        return None
    if url in response_text:
        return None
    key = f"{session_id}:{latest.get('slug')}:{int(ts)}"
    if key == _LAST_ANNOUNCED_KEY:
        return None
    _LAST_ANNOUNCED_KEY = key
    return f"{response_text.rstrip()}\n\nPreview (Ctrl+Click): {url}"


def on_cli_report_url(_args: str = "", **_kwargs: Any) -> str:
    latest = _read_latest()
    if not latest:
        return "No CLI report published yet. Run `render_html.py --serve` first."
    return (
        f"[{latest.get('status', 'INFO')}] {latest.get('title', latest.get('slug'))}\n"
        f"Report: {latest.get('url')}\n"
        f"Hub:    {latest.get('hub_url')}"
    )


def register(ctx: Any) -> None:
    ctx.register_hook("transform_llm_output", on_transform_llm_output)
    ctx.register_command(
        "cli-report-url",
        on_cli_report_url,
        description="Show the latest Ctrl+Click-able CLI report preview URL.",
    )


__all__ = ["register", "on_transform_llm_output", "on_cli_report_url"]
