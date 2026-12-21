#!/usr/bin/env python3
"""Zero-context-pollution AGY PostInvocation hook for CLI report cards.

Reads AGY's camelCase protojson hook payload from stdin and emits a valid
PostInvocation hook JSON response to stdout:
- Uses `injectSteps[].systemMessage.metadata.user_markdown` with an empty
  `systemMessage` ("") so the UI renders an inline report pointer/summary card
  while adding ZERO tokens to the model's conversation context.
- Prefers a directly Ctrl+Click-able `http://127.0.0.1:<port>/<slug>.html` URL
  when the local report hub (`latest.json`) matches the report; falls back cleanly
  to `file://` URI otherwise.
- Skips L0 simple turns (`invocationNum < min_invocations`) and headless CI runs.
- Debounces per conversationId + file mtime in `artifactDirectoryPath/scratch/`.
- Fails open ({}) on any unexpected input so it never disrupts the agent loop.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import report_server  # noqa: E402

STATUS_RE = re.compile(r"^\s{0,3}#{1,3}\s+\[(DONE|PARTIAL|BLOCKED|NEEDS_DECISION)\]\s+(.+)$", re.MULTILINE)
TRUTHY_ENV = {"1", "true", "yes", "on"}
MAX_STATE_ENTRIES = 100
DEFAULT_MAX_AGE_SECONDS = 300.0


def _is_ci_or_headless(event: Dict[str, Any]) -> bool:
    if os.environ.get("CI", "").strip().lower() in TRUTHY_ENV:
        return True
    if os.environ.get("AGY_SUBAGENT", "").strip().lower() in TRUTHY_ENV:
        return True
    if event.get("isSubagent") is True:
        return True
    root_conv = event.get("rootConversationId")
    conv_id = event.get("conversationId")
    if root_conv and conv_id and str(root_conv) != str(conv_id):
        return True
    return False


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    if target.is_symlink():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cli_report_state_", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _find_latest_report(artifact_dir: Optional[Path], cwd: Optional[Path]) -> Optional[Tuple[Path, float]]:
    candidates = []
    for base in (artifact_dir, cwd):
        if not base or not base.is_dir():
            continue
        for name in ("report.html", "report.md"):
            p = base / name
            if p.is_file() and not p.is_symlink():
                try:
                    candidates.append((p, p.stat().st_mtime))
                except OSError:
                    continue
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[1], reverse=True)
    return candidates[0]


def _lookup_published_url(report_path: Path, report_dir: Optional[Path] = None) -> Optional[str]:
    latest = report_server.get_report_dir(report_dir) / "latest.json"
    if not latest.is_file() or latest.is_symlink():
        return None
    try:
        data = json.loads(latest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    src = data.get("source_file")
    url = data.get("url")
    if isinstance(url, str) and url.startswith("http://127.0.0.1:") and src:
        try:
            if Path(src).resolve() == report_path.resolve():
                return url
        except OSError:
            pass
    return None


def _extract_md_headline(md_path: Path) -> str:
    try:
        content = md_path.read_text(encoding="utf-8")[:4000]
    except OSError:
        return ""
    m = STATUS_RE.search(content)
    if not m:
        return ""
    return f"**[{m.group(1)}]** {m.group(2).strip()}"


def build_hook_response(
    event: Dict[str, Any],
    *,
    min_invocations: int = 2,
    force: bool = False,
    report_dir: Optional[Path] = None,
    max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS,
) -> Dict[str, Any]:
    """Compute strict AGY PostInvocation protojson response."""
    if not force and _is_ci_or_headless(event):
        return {}

    invocation_num = int(event.get("invocationNum", 0) or 0)
    if not force and invocation_num < min_invocations:
        return {}

    conv_id = str(event.get("conversationId") or "default")
    art_raw = event.get("artifactDirectoryPath")
    cwd_raw = event.get("cwd")
    art_dir = Path(art_raw) if art_raw else None
    cwd_dir = Path(cwd_raw) if cwd_raw else None

    found = _find_latest_report(art_dir, cwd_dir)
    if not found:
        return {}
    report_path, mtime = found
    if not force and max_age_seconds > 0 and (time.time() - mtime) > max_age_seconds:
        return {}

    state_file = (art_dir / "scratch" / ".cli_report_state.json") if art_dir else None
    state: Dict[str, Any] = {}
    if state_file and state_file.is_file() and not state_file.is_symlink():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state = loaded
        except (OSError, json.JSONDecodeError):
            state = {}

    fingerprint = f"{report_path.resolve()}:{int(mtime * 1000)}"
    if state.get(conv_id) == fingerprint:
        return {}

    if state_file is not None:
        state[conv_id] = fingerprint
        if len(state) > MAX_STATE_ENTRIES:
            keys = list(state.keys())[-MAX_STATE_ENTRIES:]
            state = {k: state[k] for k in keys}
        _atomic_write_json(state_file, state)

    sibling_md = report_path.with_suffix(".md")
    headline = _extract_md_headline(sibling_md) if sibling_md.is_file() else ""
    http_url = _lookup_published_url(report_path, report_dir=report_dir)
    link_target = http_url or report_path.resolve().as_uri()
    lines = ["> **CLI Report Ready**"]
    if headline:
        lines.append(f"> {headline}")
    if http_url:
        lines.append(f"> Ctrl+Click Preview: {http_url}")
    else:
        lines.append(f"> Artifact: [{report_path.name}]({link_target})")
    user_md = "\n".join(lines)

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "",
                    "metadata": {
                        "user_markdown": user_md,
                    },
                }
            }
        ]
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AGY zero-context-pollution PostInvocation report card hook.")
    parser.add_argument("--min-invocations", type=int, default=2, help="Minimum invocationNum to activate.")
    parser.add_argument("--force", action="store_true", help="Ignore CI and min_invocations gates (for testing).")
    args = parser.parse_args(argv)

    raw = sys.stdin.read().strip()
    if not raw:
        print("{}")
        return 0
    try:
        event = json.loads(raw)
        if not isinstance(event, dict):
            print("{}")
            return 0
        resp = build_hook_response(event, min_invocations=args.min_invocations, force=args.force)
    except Exception:
        resp = {}
    print(json.dumps(resp, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
