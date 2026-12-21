#!/usr/bin/env python3
"""Loopback-only local HTTP preview server and report hub for cli-report.

Solves terminal `file://` click restrictions (especially WSL2 + Windows Terminal)
by publishing rendered HTML reports to `$CLI_REPORT_DIR` and serving them over
`http://127.0.0.1:<port>/<slug>.html`, which supports direct Ctrl+Click in all
modern terminals.

Security & hygiene invariants:
- Binds strictly to 127.0.0.1 (never 0.0.0.0).
- Refuses symlinks, dotfiles, and path traversal outside report_dir.
- Writes state/manifests atomically (tempfile + os.replace).
- Detached daemon redirects stdio to DEVNULL so it never pollutes CLI TUI streams.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import html
import http.server
import json
import os
import platform
import re
import shutil
import signal
import socketserver
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

DEFAULT_PORT = 18765
DEFAULT_HOST = "127.0.0.1"
SLUG_SAFE_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def get_report_dir(override: Optional[Path] = None) -> Path:
    if override is not None:
        return override.expanduser().resolve()
    env_dir = os.environ.get("CLI_REPORT_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state).expanduser() if xdg_state else (Path.home() / ".local" / "state")
    return (base / "cli-report" / "reports").resolve()


def get_port(override: Optional[int] = None) -> int:
    if override is not None:
        p = int(override)
        if not (1 <= p <= 65535):
            raise ValueError(f"Port must be in range 1..65535, got {p}")
        return p
    env_port = os.environ.get("CLI_REPORT_PORT", "").strip()
    if env_port.isdigit():
        p = int(env_port)
        if 1024 <= p <= 65535:
            return p
    return DEFAULT_PORT


def _default_file_mode() -> int:
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask


def atomic_write_bytes(target: Path, data: bytes, *, mode: Optional[int] = None) -> None:
    if target.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cli_report_srv_", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp_name, _default_file_mode() if mode is None else mode)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(target: Path, payload: Any) -> None:
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    atomic_write_bytes(target, raw)


def sanitize_slug(raw: str) -> str:
    cleaned = SLUG_SAFE_RE.sub("-", (raw or "").strip()).strip("-.")
    if not cleaned:
        cleaned = dt.datetime.now().strftime("report-%Y%m%d-%H%M%S")
    if cleaned.lower().endswith(".html"):
        cleaned = cleaned[:-5]
    return cleaned[:96] or "report"


def _load_index(report_dir: Path) -> List[Dict[str, Any]]:
    idx_path = report_dir / "index.json"
    if not idx_path.is_file() or idx_path.is_symlink():
        return []
    try:
        data = json.loads(idx_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


@contextlib.contextmanager
def _index_lock(report_dir: Path) -> Iterator[None]:
    """Acquire exclusive advisory flock around index.json / latest.json read-modify-write."""
    lock_path = report_dir / ".index.lock"
    if fcntl is None or lock_path.is_symlink():
        yield
        return
    report_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def publish_report(
    html_path: Path,
    *,
    report_dir: Optional[Path] = None,
    port: Optional[int] = None,
    slug: Optional[str] = None,
    title: str = "CLI Completion Report",
    status: str = "",
    metrics: Optional[List[str]] = None,
    bars: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Publish a rendered HTML file into the hub dir and update latest/index manifests."""
    rdir = get_report_dir(report_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    srv_port = get_port(port)

    chosen_slug = sanitize_slug(slug or html_path.stem)
    dest_file = rdir / f"{chosen_slug}.html"
    html_bytes = html_path.read_bytes()
    atomic_write_bytes(dest_file, html_bytes)

    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"http://{DEFAULT_HOST}:{srv_port}/{chosen_slug}.html"
    entry: Dict[str, Any] = {
        "slug": chosen_slug,
        "title": title,
        "status": status or "INFO",
        "metrics": (metrics or [])[:4],
        "bars": (bars or [])[:8],
        "url": url,
        "hub_url": f"http://{DEFAULT_HOST}:{srv_port}/",
        "file": str(dest_file),
        "source_file": str(html_path.resolve()),
        "published_at": now_iso,
        "timestamp": time.time(),
    }

    with _index_lock(rdir):
        entries = [e for e in _load_index(rdir) if e.get("slug") != chosen_slug]
        entries.insert(0, entry)
        entries = entries[:50]
        atomic_write_json(rdir / "index.json", entries)
        atomic_write_json(rdir / "latest.json", entry)
    return entry


def fetch_healthz(port: int, timeout: float = 0.4) -> Optional[Dict[str, Any]]:
    url = f"http://{DEFAULT_HOST}:{port}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and data.get("ok") is True and data.get("service") == "cli-report-hub":
                return data
            return None
    except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def is_server_healthy(
    port: int,
    timeout: float = 0.4,
    *,
    expected_dir: Optional[Path] = None,
) -> bool:
    data = fetch_healthz(port, timeout=timeout)
    if data is None:
        return False
    if expected_dir is not None:
        srv_dir = data.get("dir")
        if not isinstance(srv_dir, str) or not srv_dir.strip():
            return False
        try:
            if Path(srv_dir).expanduser().resolve() != expected_dir.expanduser().resolve():
                return False
        except OSError:
            return False
    return True


def _stop_server_in_dir(old_dir: Path) -> None:
    pid_file = old_dir / ".server.pid"
    if not pid_file.is_file() or pid_file.is_symlink():
        return
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if pid > 1 and pid != os.getpid():
            os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        return


def ensure_server_running(
    *,
    report_dir: Optional[Path] = None,
    port: Optional[int] = None,
    wait_seconds: float = 2.0,
) -> bool:
    """Ensure the loopback static preview daemon is listening for report_dir; restart if dir mismatched."""
    rdir = get_report_dir(report_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    srv_port = get_port(port)

    if is_server_healthy(srv_port, expected_dir=rdir):
        return True

    # If a cli-report-hub daemon is already on srv_port serving a different dir, stop it before restarting
    existing = fetch_healthz(srv_port)
    if existing is not None:
        old_dir_str = existing.get("dir")
        if isinstance(old_dir_str, str) and old_dir_str.strip():
            _stop_server_in_dir(Path(old_dir_str))
            stop_deadline = time.monotonic() + 1.0
            while time.monotonic() < stop_deadline:
                if fetch_healthz(srv_port, timeout=0.15) is None:
                    break
                time.sleep(0.08)

    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "serve",
        "--port",
        str(srv_port),
        "--dir",
        str(rdir),
    ]
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if is_server_healthy(srv_port, timeout=0.25, expected_dir=rdir):
            return True
        time.sleep(0.1)
    return False


def open_in_browser(url_or_path: str) -> bool:
    """Best-effort open URL or file in host browser (WSL2, macOS, Linux)."""
    target = url_or_path
    is_wsl = bool(os.environ.get("WSL_DISTRO_NAME"))
    try:
        if is_wsl:
            if target.startswith(("http://", "https://")):
                for exe in ("explorer.exe", "/mnt/c/Windows/explorer.exe"):
                    if shutil.which(exe) or Path(exe).exists():
                        subprocess.Popen(
                            [exe, target],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True,
                        )
                        return True
            else:
                win_p = subprocess.run(
                    ["wslpath", "-w", target], capture_output=True, text=True, check=False
                )
                if win_p.returncode == 0 and win_p.stdout.strip():
                    for exe in ("explorer.exe", "/mnt/c/Windows/explorer.exe"):
                        if shutil.which(exe) or Path(exe).exists():
                            subprocess.Popen(
                                [exe, win_p.stdout.strip()],
                                stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                start_new_session=True,
                            )
                            return True
        sys_name = platform.system()
        opener = "open" if sys_name == "Darwin" else "xdg-open"
        if shutil.which(opener):
            subprocess.Popen(
                [opener, target],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
    except OSError:
        return False
    return False


def _render_hub_index(report_dir: Path, port: int) -> bytes:
    entries = _load_index(report_dir)
    rows: List[str] = []
    for item in entries:
        slug = html.escape(str(item.get("slug", "")))
        title = html.escape(str(item.get("title", slug)))
        status = html.escape(str(item.get("status", "INFO")).upper())
        ts = html.escape(str(item.get("published_at", "")))
        cls = {
            "DONE": "st-done",
            "PARTIAL": "st-partial",
            "BLOCKED": "st-blocked",
            "NEEDS_DECISION": "st-decision",
        }.get(status, "st-info")
        metrics_html = "".join(
            f'<span class="chip">{html.escape(str(m))}</span>' for m in (item.get("metrics") or [])[:4]
        )
        rows.append(
            f'<a class="card" href="/{slug}.html">'
            f'<div class="card-top"><span class="badge {cls}">{status}</span>'
            f'<span class="card-title">{title}</span><span class="card-time">{ts}</span></div>'
            f'<div class="chips">{metrics_html}</div></a>'
        )
    body = "".join(rows) if rows else '<p class="empty">No reports published yet. Run <code>render_html.py --serve</code>.</p>'
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>CLI Report Hub (127.0.0.1:{port})</title>
<style>
:root {{ --bg:#0d1117; --surf:#161b22; --bd:#30363d; --fg:#e6edf3; --mut:#8b949e; --acc:#58a6ff; }}
@media (prefers-color-scheme: light) {{ :root {{ --bg:#f6f8fa; --surf:#fff; --bd:#d0d7de; --fg:#1f2328; --mut:#656d76; --acc:#0969da; }} }}
* {{ box-sizing:border-box; }}
body {{ margin:0; padding:32px 18px; background:var(--bg); color:var(--fg); font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif; }}
main {{ max-width:900px; margin:0 auto; }}
h1 {{ font-size:20px; margin:0 0 6px; }}
.sub {{ color:var(--mut); margin:0 0 20px; font-size:13px; }}
.card {{ display:block; text-decoration:none; color:inherit; background:var(--surf); border:1px solid var(--bd); border-radius:10px; padding:14px 16px; margin-bottom:10px; transition:border-color .15s, transform .15s; }}
.card:hover {{ border-color:var(--acc); transform:translateY(-1px); }}
.card-top {{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; }}
.card-title {{ font-weight:600; flex:1; }}
.card-time {{ color:var(--mut); font-size:12px; font-family:ui-monospace,monospace; }}
.badge {{ font-size:11px; font-weight:700; padding:2px 9px; border-radius:999px; color:#fff; }}
.st-done {{ background:#238636; }} .st-partial {{ background:#9e6a03; }} .st-blocked {{ background:#da3633; }} .st-decision {{ background:#8957e5; }} .st-info {{ background:#6e7681; }}
.chips {{ display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }}
.chip {{ font-size:12px; color:var(--mut); background:rgba(110,118,129,.12); border:1px solid var(--bd); border-radius:6px; padding:1px 8px; }}
.empty {{ color:var(--mut); padding:24px; border:1px dashed var(--bd); border-radius:8px; text-align:center; }}
</style>
</head>
<body><main>
<h1>CLI Report Preview Hub</h1>
<p class="sub">Localhost-only static preview ({DEFAULT_HOST}:{port}) · Ctrl+Click ready</p>
{body}
</main></body></html>"""
    return page.encode("utf-8")


def make_handler(report_dir: Path, port: int):
    root = report_dir.resolve()

    class ReportHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            req_path = self.path.split("?", 1)[0].split("#", 1)[0]
            if req_path == "/healthz":
                payload = json.dumps(
                    {"ok": True, "service": "cli-report-hub", "port": port, "dir": str(root)}
                ).encode("utf-8")
                self._send(200, payload, "application/json; charset=utf-8")
                return
            if req_path in ("/", "/index.html"):
                self._send(200, _render_hub_index(root, port), "text/html; charset=utf-8")
                return
            if req_path == "/latest.json":
                lf = root / "latest.json"
                if lf.is_symlink():
                    self._send(403, b'{"error":"symlink refused"}', "application/json; charset=utf-8")
                    return
                if lf.is_file():
                    self._send(200, lf.read_bytes(), "application/json; charset=utf-8")
                else:
                    self._send(404, b'{"error":"no reports yet"}', "application/json; charset=utf-8")
                return
            if req_path == "/vendor/mermaid.min.js":
                raw_vf = root / "vendor" / "mermaid.min.js"
                if raw_vf.is_symlink() or (root / "vendor").is_symlink():
                    self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                    return
                vf = raw_vf.resolve()
                try:
                    vf.relative_to(root)
                except ValueError:
                    self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                    return
                if vf.is_file():
                    self._send(200, vf.read_bytes(), "application/javascript; charset=utf-8")
                else:
                    self._send(404, b"// mermaid.min.js not cached", "application/javascript; charset=utf-8")
                return

            rel = req_path.lstrip("/")
            if not rel or "/" in rel or rel.startswith(".") or not rel.endswith(".html"):
                self._send(404, b"Not Found", "text/plain; charset=utf-8")
                return
            raw_candidate = root / rel
            if raw_candidate.is_symlink():
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            candidate = raw_candidate.resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            if not candidate.is_file():
                self._send(404, b"Not Found", "text/plain; charset=utf-8")
                return
            self._send(200, candidate.read_bytes(), "text/html; charset=utf-8")

    return ReportHandler


class ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def run_server(report_dir: Path, port: int) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    server = ReusableTCPServer((DEFAULT_HOST, port), make_handler(report_dir, port))
    pid_file = report_dir / ".server.pid"
    try:
        atomic_write_bytes(pid_file, f"{os.getpid()}\n".encode("utf-8"), mode=0o600)
    except OSError:
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Localhost-only CLI Report HTTP preview hub.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_serve = sub.add_parser("serve", help="Run foreground loopback HTTP server.")
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--dir", type=Path, default=None)

    p_ensure = sub.add_parser("ensure", help="Ensure background preview server is running.")
    p_ensure.add_argument("--port", type=int, default=None)
    p_ensure.add_argument("--dir", type=Path, default=None)

    p_status = sub.add_parser("status", help="Check whether preview server is healthy.")
    p_status.add_argument("--port", type=int, default=None)
    p_status.add_argument("--dir", type=Path, default=None)

    args = parser.parse_args(argv)
    port = get_port(getattr(args, "port", None))

    if args.cmd == "serve":
        run_server(get_report_dir(args.dir), port)
        return 0
    if args.cmd == "ensure":
        ok = ensure_server_running(report_dir=args.dir, port=port)
        if ok:
            print(f"http://{DEFAULT_HOST}:{port}/")
            return 0
        print(f"WARN: failed to start preview server on {DEFAULT_HOST}:{port}", file=sys.stderr)
        return 1
    if args.cmd == "status":
        exp = get_report_dir(args.dir) if args.dir is not None else None
        ok = is_server_healthy(port, expected_dir=exp)
        print(json.dumps({"healthy": ok, "url": f"http://{DEFAULT_HOST}:{port}/"}))
        return 0 if ok else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
