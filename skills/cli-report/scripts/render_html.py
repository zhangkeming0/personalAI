#!/usr/bin/env python3
"""Render a CLI Agent Markdown report into a GitHub Primer–styled offline HTML page.

Features:
- Zero third-party dependencies & zero external CDN requests (100% offline)
- GitHub Primer Light/Dark color palette with interactive theme switch & sticky TOC bar
- Hero status banner, structured KPI cards, GitHub Alerts with inline Octicon-style SVGs
- Upgraded pure-SVG Auto-Graph engine (gridlines, rounded bars, delta sentiment coloring)
- Diff-tinted code blocks with one-click Copy buttons & smooth <details> accordions
- Optional `--serve` to publish to the localhost preview hub and print a Ctrl+Click-able
  `http://127.0.0.1:<port>/<slug>.html` URL, plus optional `--open`
- Full HTML escaping (XSS safe) + atomic writes with symlink refusal
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import report_server  # noqa: E402
from validate_report import split_kpi_items  # noqa: E402
import xml.etree.ElementTree as ET  # noqa: E402

STATUS_RE = re.compile(r"^\s{0,3}#{1,3}\s+\[(DONE|PARTIAL|BLOCKED|NEEDS_DECISION)\]\s+(.+)$")
SECTION_BANNER_RE = re.compile(r"^\s*[━─═]{2,}\s+`?([^`━─═]+?)`?\s+[━─═]{2,}\s*$")
INLINE_STATUS_RE = re.compile(r"\b(DONE|PARTIAL|BLOCKED|NEEDS_DECISION)\b")
METRICS_RE = re.compile(r"^\s*>\s*(?:指标|关键指标|Metrics|KPI)\s*[:：]\s*(.+)$", re.IGNORECASE)
ALERT_RE = re.compile(r"^\s*>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", re.IGNORECASE)
DIRECTIVE_OPEN_RE = re.compile(r"^\s{0,3}(:{3,})[ \t]*([A-Za-z][A-Za-z0-9-]*)(?:[ \t]+(.*))?$")
TABLE_SEP_RE = re.compile(r"^\s*\|[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|\s*$")
NUM_CELL_RE = re.compile(r"^\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z%µ]*)\s*$")
INLINE_CODE_RE = re.compile(r"`([^`]+)`")
BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

ALERT_ICONS: Dict[str, str] = {
    "note": '<svg class="alert-ico" viewBox="0 0 16 16" width="16" height="16" fill="currentColor"><path d="M0 8a8 8 0 1 1 16 0A8 8 0 0 1 0 8Zm8-6.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13ZM6.5 7.75A.75.75 0 0 1 7.25 7h1a.75.75 0 0 1 .75.75v2.75h.25a.75.75 0 0 1 0 1.5h-2a.75.75 0 0 1 0-1.5h.25v-2h-.25a.75.75 0 0 1-.75-.75ZM8 6a1 1 0 1 1 0-2 1 1 0 0 1 0 2Z"/></svg>',
    "tip": '<svg class="alert-ico" viewBox="0 0 16 16" width="16" height="16" fill="currentColor"><path d="M8 1.5c-2.363 0-4 1.69-4 3.75 0 .984.424 1.625.984 2.304l.214.253c.223.264.47.556.673.848.284.411.537.896.621 1.49a.75.75 0 0 1-1.484.211c-.04-.282-.163-.547-.37-.847a8.456 8.456 0 0 0-.542-.68c-.084-.1-.173-.205-.268-.32C3.201 7.75 2.5 6.766 2.5 5.25 2.5 2.31 4.863 0 8 0s5.5 2.31 5.5 5.25c0 1.516-.701 2.5-1.328 3.259-.095.115-.184.22-.268.319-.207.245-.383.453-.541.681-.208.3-.33.565-.37.847a.751.751 0 0 1-1.485-.212c.084-.593.337-1.078.621-1.489.203-.292.45-.584.673-.848.075-.088.147-.173.213-.253.561-.679.985-1.32.985-2.304 0-2.06-1.637-3.75-4-3.75ZM5.75 12h4.5a.75.75 0 0 1 0 1.5h-4.5a.75.75 0 0 1 0-1.5ZM6 15.25a.75.75 0 0 1 .75-.75h2.5a.75.75 0 0 1 0 1.5h-2.5a.75.75 0 0 1-.75-.75Z"/></svg>',
    "important": '<svg class="alert-ico" viewBox="0 0 16 16" width="16" height="16" fill="currentColor"><path d="M0 1.75C0 .784.784 0 1.75 0h12.5C15.216 0 16 .784 16 1.75v9.5A1.75 1.75 0 0 1 14.25 13H8.06l-2.573 2.573A1.458 1.458 0 0 1 3 14.543V13H1.75A1.75 1.75 0 0 1 0 11.25Zm1.75-.25a.25.25 0 0 0-.25.25v9.5c0 .138.112.25.25.25h2a.75.75 0 0 1 .75.75v2.19l2.72-2.72a.749.749 0 0 1 .53-.22h6.5a.25.25 0 0 0 .25-.25v-9.5a.25.25 0 0 0-.25-.25Zm7 2.25v2.5a.75.75 0 0 1-1.5 0v-2.5a.75.75 0 0 1 1.5 0ZM9 9a1 1 0 1 1-2 0 1 1 0 0 1 2 0Z"/></svg>',
    "warning": '<svg class="alert-ico" viewBox="0 0 16 16" width="16" height="16" fill="currentColor"><path d="M6.457 1.047c.659-1.234 2.427-1.234 3.086 0l6.082 11.378A1.75 1.75 0 0 1 14.082 15H1.918a1.75 1.75 0 0 1-1.543-2.575Zm1.763.707a.25.25 0 0 0-.44 0L1.698 13.132a.25.25 0 0 0 .22.368h12.164a.25.25 0 0 0 .22-.368Zm.53 3.996v2.5a.75.75 0 0 1-1.5 0v-2.5a.75.75 0 0 1 1.5 0ZM9 11a1 1 0 1 1-2 0 1 1 0 0 1 2 0Z"/></svg>',
    "caution": '<svg class="alert-ico" viewBox="0 0 16 16" width="16" height="16" fill="currentColor"><path d="M4.47.22A.749.749 0 0 1 5 0h6c.199 0 .389.079.53.22l4.25 4.25c.141.14.22.331.22.53v6a.749.749 0 0 1-.22.53l-4.25 4.25A.749.749 0 0 1 11 16H5a.749.749 0 0 1-.53-.22L.22 11.53A.749.749 0 0 1 0 11V5c0-.199.079-.389.22-.53Zm.84 1.28L1.5 5.31v5.38l3.81 3.81h5.38l3.81-3.81V5.31L10.69 1.5ZM8 4a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5A.75.75 0 0 1 8 4Zm0 8a1 1 0 1 1 0-2 1 1 0 0 1 0 2Z"/></svg>',
}
ALERT_ICONS["insight"] = ALERT_ICONS["tip"]


def _default_file_mode() -> int:
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask


def atomic_write_text(target: Path, content: str, *, mode: Optional[int] = None) -> None:
    """Safely write text to target using temp file + os.replace, refusing symlinks."""
    if target.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cli_report_html_", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_name, _default_file_mode() if mode is None else mode)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _parse_num(raw: str) -> Optional[Tuple[float, str]]:
    m = NUM_CELL_RE.match(raw or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "")), m.group(2)
    except ValueError:
        return None


def _render_inline(text: str) -> str:
    escaped = html.escape(text)
    code_slots: List[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        idx = len(code_slots)
        code_slots.append(f"<code>{match.group(1)}</code>")
        return f"\x00CODE{idx}\x00"

    def _safe_link(match: re.Match[str]) -> str:
        label, url = match.group(1), match.group(2)
        is_safe_rel = url.startswith("/") and not url.startswith("//")
        if url.startswith(("http://", "https://", "file://", "#")) or is_safe_rel:
            target = ' target="_blank" rel="noopener noreferrer"' if url.startswith(("http://", "https://")) else ""
            return f'<a href="{url}"{target}>{label}</a>'
        return f"{label} ({url})"

    protected = INLINE_CODE_RE.sub(_stash_code, escaped)
    protected = LINK_RE.sub(_safe_link, protected)
    protected = BOLD_RE.sub(r"<strong>\1</strong>", protected)
    for idx, code_html in enumerate(code_slots):
        protected = protected.replace(f"\x00CODE{idx}\x00", code_html)
    return protected


def _split_table_row(line: str) -> List[str]:
    """Split a GFM table row respecting backslash-escaped pipes (\\|) and inline code spans."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]
    cells: List[str] = []
    cur: List[str] = []
    in_code = False
    i = 0
    n = len(stripped)
    while i < n:
        ch = stripped[i]
        if ch == "\\" and not in_code and i + 1 < n and stripped[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            cur.append(ch)
            i += 1
            continue
        if ch == "|" and not in_code:
            cells.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def _format_kpi_card(raw: str) -> str:
    """Split a metric token into subtle label + prominent value when possible."""
    text = raw.strip()
    m = re.match(r"^([^:：\s]{2,18})(?:\s*[:：]\s*|\s+)(.+)$", text)
    if m:
        lbl, val = m.group(1), m.group(2)
        val_cls = "kpi-val"
        if re.search(r"\bPASS\b|100(?:\.0)?%|Grade A|0 Token|-\d", val, re.IGNORECASE):
            val_cls += " tone-good"
        elif re.search(r"\bFAIL\b|\bBLOCKED\b", val, re.IGNORECASE):
            val_cls += " tone-bad"
        elif re.search(r"\bWARN\b|\bPARTIAL\b|SKIPPED|未验证", val, re.IGNORECASE):
            val_cls += " tone-warn"
        return (
            f'<div class="kpi-card"><div class="kpi-label">{_render_inline(lbl)}</div>'
            f'<div class="{val_cls}">{_render_inline(val)}</div></div>'
        )
    return f'<div class="kpi-card"><div class="kpi-val">{_render_inline(text)}</div></div>'


def _build_auto_graph_svg(
    headers: List[str],
    rows: List[List[str]],
    captured_bars: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Build an inline GitHub-styled SVG chart for numeric GFM tables, if applicable."""
    if len(headers) < 2 or len(rows) < 2:
        return ""

    lower = [h.lower() for h in headers]
    before_idx = next((i for i, h in enumerate(lower) if h in {"before", "baseline", "old"}), None)
    after_idx = next((i for i, h in enumerate(lower) if h in {"after", "patched", "new"}), None)
    delta_idx = next((i for i, h in enumerate(lower) if h in {"delta", "change"}), None)
    status_idx = next((i for i, h in enumerate(lower) if h == "status"), None)

    width = 760
    label_w = 210
    val_w = 155
    bar_max_w = width - label_w - val_w - 28

    # Mode 1: Before vs After grouped comparison bar chart
    if before_idx is not None and after_idx is not None:
        items: List[Tuple[str, float, float, str, str, str]] = []
        for r in rows:
            if max(before_idx, after_idx) >= len(r):
                continue
            b = _parse_num(r[before_idx])
            a = _parse_num(r[after_idx])
            if b is None or a is None:
                continue
            delta_lbl = r[delta_idx] if delta_idx is not None and delta_idx < len(r) else ""
            st_lbl = r[status_idx].strip().lower() if status_idx is not None and status_idx < len(r) else ""
            items.append((r[0].strip("`"), b[0], a[0], b[1] or a[1], delta_lbl, st_lbl))
        if len(items) < 2:
            return ""
        max_val = max(max(abs(it[1]), abs(it[2])) for it in items) or 1.0
        row_h = 48
        top_pad = 38
        svg_h = top_pad + len(items) * row_h + 14
        parts = [
            f'<svg class="auto-chart" viewBox="0 0 {width} {svg_h}" role="img" aria-label="Before vs After comparison chart">',
            f'<rect x="{label_w}" y="8" width="10" height="10" rx="2" class="bar-before" />',
            f'<text x="{label_w + 16}" y="17" class="chart-legend muted">{html.escape(headers[before_idx])}</text>',
            f'<rect x="{label_w + 106}" y="8" width="10" height="10" rx="2" class="bar-after" />',
            f'<text x="{label_w + 122}" y="17" class="chart-legend accent">{html.escape(headers[after_idx])}</text>',
        ]
        # Subtle vertical quarter gridlines
        for frac in (0.25, 0.5, 0.75, 1.0):
            gx = label_w + bar_max_w * frac
            parts.append(f'<line x1="{gx:.1f}" y1="{top_pad - 6}" x2="{gx:.1f}" y2="{svg_h - 10}" class="chart-grid" />')
        for idx, (label, b_val, a_val, unit, delta_lbl, st_lbl) in enumerate(items):
            y = top_pad + idx * row_h
            bw = 0.0 if b_val == 0 else max(2.0, (abs(b_val) / max_val) * bar_max_w)
            aw = 0.0 if a_val == 0 else max(2.0, (abs(a_val) / max_val) * bar_max_w)
            short_lbl = label if len(label) <= 26 else label[:25] + "…"
            bar_cls = "bar-good" if st_lbl in {"good", "pass"} else ("bar-bad" if st_lbl in {"bad", "fail"} else "bar-after")
            parts.append(f'<text x="{label_w - 12}" y="{y + 22}" text-anchor="end" class="chart-label">{html.escape(short_lbl)}</text>')
            parts.append(f'<rect x="{label_w}" y="{y + 4}" width="{bw:.1f}" height="13" rx="4" class="bar-before" />')
            parts.append(f'<rect x="{label_w}" y="{y + 21}" width="{aw:.1f}" height="13" rx="4" class="{bar_cls}" />')
            unit_s = f" {unit}" if unit else ""
            val_text = f"{b_val:g} → {a_val:g}{unit_s}" + (f" ({delta_lbl})" if delta_lbl else "")
            parts.append(f'<text x="{label_w + max(bw, aw) + 10:.1f}" y="{y + 24}" class="chart-val">{html.escape(val_text)}</text>')
            if captured_bars is not None and len(captured_bars) < 8:
                captured_bars.append({"label": short_lbl, "value": a_val, "before": b_val, "delta": delta_lbl})
        parts.append("</svg>")
        return "\n".join(parts)

    # Mode 2: Single primary numeric column horizontal ladder chart
    num_col: Optional[int] = None
    for ci in range(1, len(headers)):
        if lower[ci] in {"status", "delta", "change"}:
            continue
        valid = sum(1 for r in rows if ci < len(r) and _parse_num(r[ci]) is not None)
        if valid >= 2 and valid >= len(rows) // 2 + (len(rows) % 2):
            num_col = ci
            break
    if num_col is None:
        return ""

    ladder_items: List[Tuple[str, float, str]] = []
    for r in rows:
        if num_col >= len(r):
            continue
        p = _parse_num(r[num_col])
        if p is not None:
            ladder_items.append((r[0].strip("`"), p[0], p[1]))
    if len(ladder_items) < 2:
        return ""

    max_val = max(abs(it[1]) for it in ladder_items) or 1.0
    row_h = 32
    top_pad = 30
    svg_h = top_pad + len(ladder_items) * row_h + 12
    parts = [
        f'<svg class="auto-chart" viewBox="0 0 {width} {svg_h}" role="img" aria-label="{html.escape(headers[num_col])} chart">',
        f'<text x="{label_w}" y="18" class="chart-legend accent">{html.escape(headers[num_col])}</text>',
    ]
    for frac in (0.25, 0.5, 0.75, 1.0):
        gx = label_w + bar_max_w * frac
        parts.append(f'<line x1="{gx:.1f}" y1="{top_pad - 4}" x2="{gx:.1f}" y2="{svg_h - 8}" class="chart-grid" />')
    for idx, (label, val, unit) in enumerate(ladder_items):
        y = top_pad + idx * row_h
        w = 0.0 if val == 0 else max(2.0, (abs(val) / max_val) * bar_max_w)
        short_lbl = label if len(label) <= 28 else "…" + label[-27:]
        unit_s = f" {unit}" if unit else ""
        parts.append(f'<text x="{label_w - 12}" y="{y + 16}" text-anchor="end" class="chart-label">{html.escape(short_lbl)}</text>')
        parts.append(f'<rect x="{label_w}" y="{y + 4}" width="{w:.1f}" height="16" rx="4" class="bar-after" />')
        parts.append(f'<text x="{label_w + w + 10:.1f}" y="{y + 16}" class="chart-val">{html.escape(f"{val:g}{unit_s}")}</text>')
        if captured_bars is not None and len(captured_bars) < 8:
            captured_bars.append({"label": short_lbl, "value": val})
    parts.append("</svg>")
    return "\n".join(parts)


_SVG_FORBIDDEN_TAGS = frozenset(
    {"script", "foreignobject", "iframe", "object", "embed", "applet", "meta", "link", "base", "set"}
)
_SVG_URL_ATTRS = frozenset({"href", "src", "action", "formaction", "poster", "data"})
_SVG_UNSAFE_SCHEME_RE = re.compile(r"^\s*(?:javascript|vbscript|data)\s*:", re.IGNORECASE)
_SVG_STYLE_UNSAFE_RE = re.compile(r"(?i)(?:javascript\s*:|vbscript\s*:|expression\s*\(|@import)")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _sanitize_svg(svg_text: str) -> str:
    """Sanitize compiled external SVG by stripping scripts, event handlers, and unsafe URI schemes."""
    try:
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        root = ET.fromstring(svg_text)
    except ET.ParseError:
        # Fallback regex sanitization when external tool emits non-strict XML
        cleaned = re.sub(
            r"(?is)<\s*(?:script|foreignobject|iframe|object|embed|applet)\b.*?</\s*(?:script|foreignobject|iframe|object|embed|applet)\s*>",
            "",
            svg_text,
        )
        cleaned = re.sub(r"(?i)\s+on[a-z0-9_-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", "", cleaned)
        cleaned = re.sub(
            r"(?i)\s+(?:xlink:)?href\s*=\s*(?:\"[^\"]*(?:javascript|vbscript|data)\s*:[^\"]*\"|'[^']*(?:javascript|vbscript|data)\s*:[^']*')",
            "",
            cleaned,
        )
        return _SVG_STYLE_UNSAFE_RE.sub("", cleaned)

    if _local_tag(root.tag) != "svg":
        return ""

    def _clean_elem(elem: ET.Element) -> None:
        # Remove forbidden child elements
        for child in list(elem):
            if _local_tag(child.tag) in _SVG_FORBIDDEN_TAGS:
                elem.remove(child)
                continue
            _clean_elem(child)

        # Clean attributes on current element
        for attr_name in list(elem.attrib.keys()):
            local_attr = _local_tag(attr_name)
            raw_val = elem.attrib.get(attr_name, "")
            decoded_val = html.unescape(raw_val)
            compact_val = re.sub(r"[\x00-\x20]+", "", decoded_val)
            if local_attr.startswith("on"):
                del elem.attrib[attr_name]
            elif local_attr in _SVG_URL_ATTRS:
                if _SVG_UNSAFE_SCHEME_RE.match(compact_val) or compact_val.startswith("//"):
                    del elem.attrib[attr_name]
            elif local_attr == "style":
                if _SVG_STYLE_UNSAFE_RE.search(decoded_val):
                    del elem.attrib[attr_name]

        if _local_tag(elem.tag) == "style" and elem.text:
            elem.text = _SVG_STYLE_UNSAFE_RE.sub("", elem.text)

    _clean_elem(root)
    return ET.tostring(root, encoding="unicode")


def _compile_external_svg(lang: str, code: str) -> Optional[str]:
    """Compile Graphviz dot or PlantUML blocks into sanitized inline SVG when local binaries exist."""
    cmd: Optional[List[str]] = None
    if lang in {"dot", "graphviz"} and shutil.which("dot"):
        cmd = ["dot", "-Tsvg"]
    elif lang in {"plantuml", "puml"} and shutil.which("plantuml"):
        cmd = ["plantuml", "-tsvg", "-pipe"]
    if not cmd:
        return None
    try:
        proc = subprocess.run(cmd, input=code, capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or "<svg" not in proc.stdout:
        return None
    svg_start = proc.stdout.find("<svg")
    svg_end = proc.stdout.rfind("</svg>")
    if svg_start == -1 or svg_end == -1:
        return None
    sanitized = _sanitize_svg(proc.stdout[svg_start : svg_end + 6])
    return sanitized or None


def _json_for_script_tag(value: str) -> str:
    """Serialize string as OWASP-safe JSON for embedding inside <script type='application/json'>."""
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_markdown_with_meta(
    md: str,
    page_title: Optional[str] = None,
    *,
    allow_cdn: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """Convert CLI report Markdown into GitHub Primer HTML and return (html, metadata)."""
    lines = md.splitlines()
    status_badge = ""
    hero_title = page_title or "CLI Agent Completion Report"
    hero_title_set = page_title is not None
    kpi_cards: List[str] = []
    body_blocks: List[str] = []
    toc_items: List[Tuple[str, str]] = []
    captured_bars: List[Dict[str, Any]] = []
    sec_counter = 0
    has_mermaid = False

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped.startswith("<!--"):
            i += 1
            continue

        # Full-width terminal section banner: ━━ `01 · 结论总览` ━━━━━━━━
        sbm = SECTION_BANNER_RE.match(line)
        if sbm:
            raw_lbl = sbm.group(1).strip()
            sec_counter += 1
            sec_id = f"sec-{sec_counter}"
            num_m = re.match(r"^(\d{1,2})\s*[·.:-]\s*(.+)$", raw_lbl)
            if num_m:
                num_s, name_s = num_m.group(1), num_m.group(2).strip()
                toc_items.append((sec_id, f"{num_s} · {name_s}"))
                body_blocks.append(
                    f'<div id="{sec_id}" class="sec-divider">'
                    f'<span class="sec-num">{html.escape(num_s)}</span>'
                    f'<span class="sec-name">{_render_inline(name_s)}</span>'
                    f'<span class="sec-rule"></span></div>'
                )
            else:
                toc_items.append((sec_id, raw_lbl))
                body_blocks.append(
                    f'<div id="{sec_id}" class="sec-divider">'
                    f'<span class="sec-name">{_render_inline(raw_lbl)}</span>'
                    f'<span class="sec-rule"></span></div>'
                )
            i += 1
            continue

        # Status hero header
        sm = STATUS_RE.match(line)
        if sm and not status_badge:
            status_badge = sm.group(1)
            hero_title = sm.group(2).strip()
            hero_title_set = True
            i += 1
            continue

        # Plain Markdown # H1 as hero title when no status header is present
        h1m = re.match(r"^\s{0,3}#\s+(.+)$", line)
        if h1m and not hero_title_set and not body_blocks:
            hero_title = h1m.group(1).strip()
            hero_title_set = True
            i += 1
            continue

        # Metrics blockquote -> KPI cards (unified splitter with validate_report & render_term)
        mm = METRICS_RE.match(line)
        if mm:
            parts = split_kpi_items(mm.group(1))
            kpi_cards.extend(parts[:4])
            i += 1
            continue

        # Fenced code block
        fm = re.match(r"^\s{0,3}(`{3,}|~{3,})([^\s`]*)", line)
        if fm:
            fchar, flen, lang = fm.group(1)[0], len(fm.group(1)), fm.group(2).lower()
            code_lines: List[str] = []
            i += 1
            while i < n:
                if re.match(rf"^\s{{0,3}}{re.escape(fchar)}{{{flen},}}\s*$", lines[i]):
                    i += 1
                    break
                code_lines.append(lines[i])
                i += 1
            raw_code = "\n".join(code_lines)
            if lang == "mermaid":
                has_mermaid = True
                safe_json = _json_for_script_tag(raw_code)
                body_blocks.append(
                    '<div class="diagram-card" data-zoom="1">'
                    '<div class="code-bar"><span class="code-lang">mermaid diagram</span>'
                    '<div class="bar-btns">'
                    '<button type="button" class="copy-btn" onclick="zoomDiagram(this,-0.15)">−</button>'
                    '<button type="button" class="copy-btn" onclick="zoomDiagram(this,0)">100%</button>'
                    '<button type="button" class="copy-btn" onclick="zoomDiagram(this,0.15)">+</button>'
                    '<button type="button" class="copy-btn" onclick="toggleDiagramSource(this)">Source</button>'
                    '<button type="button" class="copy-btn" onclick="copyDiagram(this)">Copy</button>'
                    '</div></div>'
                    f'<script type="application/json" class="mermaid-src">{safe_json}</script>'
                    '<div class="diagram-stage"><div class="diagram-svg-host"></div></div>'
                    f'<pre class="diagram-source"><code>{html.escape(raw_code)}</code></pre>'
                    '</div>'
                )
            elif lang in {"dot", "graphviz", "plantuml", "puml"}:
                compiled_svg = _compile_external_svg(lang, raw_code)
                if compiled_svg:
                    body_blocks.append(
                        f'<div class="diagram-card" data-zoom="1">'
                        f'<div class="code-bar"><span class="code-lang">{html.escape(lang)} svg</span>'
                        '<div class="bar-btns">'
                        '<button type="button" class="copy-btn" onclick="zoomDiagram(this,-0.15)">−</button>'
                        '<button type="button" class="copy-btn" onclick="zoomDiagram(this,0)">100%</button>'
                        '<button type="button" class="copy-btn" onclick="zoomDiagram(this,0.15)">+</button>'
                        '<button type="button" class="copy-btn" onclick="toggleDiagramSource(this)">Source</button>'
                        '</div></div>'
                        f'<div class="diagram-stage"><div class="diagram-svg-host">{compiled_svg}</div></div>'
                        f'<pre class="diagram-source" hidden><code>{html.escape(raw_code)}</code></pre>'
                        '</div>'
                    )
                else:
                    body_blocks.append(
                        f'<div class="code-wrap"><div class="code-bar"><span class="code-lang">{html.escape(lang)} (renderer not installed)</span>'
                        '<button type="button" class="copy-btn" onclick="copyCode(this)">Copy</button></div>'
                        f'<pre><code>{html.escape(raw_code)}</code></pre></div>'
                    )
            elif lang == "diff":
                rendered_diff = []
                for cl in code_lines:
                    esc = html.escape(cl)
                    if cl.startswith("+") and not cl.startswith("+++"):
                        rendered_diff.append(f'<span class="diff-line diff-add">{esc}</span>')
                    elif cl.startswith("-") and not cl.startswith("---"):
                        rendered_diff.append(f'<span class="diff-line diff-del">{esc}</span>')
                    elif cl.startswith("@@"):
                        rendered_diff.append(f'<span class="diff-line diff-hunk">{esc}</span>')
                    else:
                        rendered_diff.append(f'<span class="diff-line">{esc}</span>')
                body_blocks.append(
                    '<div class="code-wrap"><div class="code-bar"><span class="code-lang">diff</span>'
                    '<button type="button" class="copy-btn" onclick="copyCode(this)">Copy</button></div>'
                    '<pre class="diff-pre"><code>' + "\n".join(rendered_diff) + "</code></pre></div>"
                )
            else:
                lbl = html.escape(lang or "text")
                body_blocks.append(
                    f'<div class="code-wrap"><div class="code-bar"><span class="code-lang">{lbl}</span>'
                    '<button type="button" class="copy-btn" onclick="copyCode(this)">Copy</button></div>'
                    f'<pre><code>{html.escape(raw_code)}</code></pre></div>'
                )
            continue

        # ::: directive blocks (from OMP reports)
        dm = DIRECTIVE_OPEN_RE.match(line)
        if dm:
            colons, dtype, dtitle = dm.group(1), dm.group(2).lower(), (dm.group(3) or "").strip()
            inner: List[str] = []
            i += 1
            while i < n:
                if re.match(rf"^\s{{0,3}}:{len(colons),}\s*$", lines[i]) or lines[i].strip() == colons:
                    i += 1
                    break
                inner.append(lines[i])
                i += 1
            inner_html = "<br>".join(_render_inline(x) for x in inner if x.strip())
            if dtype in {"details", "fold"}:
                summary = html.escape(dtitle or "Details")
                body_blocks.append(
                    f'<details class="fold-block"><summary>{summary}</summary>'
                    f'<div class="fold-body">{inner_html}</div></details>'
                )
            elif dtype in {"stats", "metrics"}:
                for x in inner:
                    cleaned = x.strip().lstrip("-* ").strip()
                    if cleaned and len(kpi_cards) < 4:
                        kpi_cards.append(cleaned)
            else:
                tone = dtype if dtype in {"warning", "caution", "important", "insight", "tip", "note"} else "note"
                title_lbl = html.escape(dtitle or tone.upper())
                ico = ALERT_ICONS.get(tone, ALERT_ICONS["note"])
                body_blocks.append(
                    f'<div class="callout callout-{tone}">'
                    f'<div class="callout-title">{ico}<span>{title_lbl}</span></div>'
                    f'<div class="callout-body">{inner_html}</div></div>'
                )
            continue

        # GFM Alert blockquote -> full bordered Card with tinted header band
        am = ALERT_RE.match(line)
        if am:
            kind = am.group(1).lower()
            alert_lines: List[str] = []
            i += 1
            while i < n and lines[i].lstrip().startswith(">"):
                alert_lines.append(lines[i].lstrip()[1:].lstrip())
                i += 1
            if not status_badge and alert_lines:
                st_m = INLINE_STATUS_RE.search(alert_lines[0])
                if st_m:
                    status_badge = st_m.group(1)
                    if hero_title == (page_title or "CLI Agent Completion Report"):
                        cleaned_t = re.sub(r"^[`*✅⚠️🛑🟣\s]*(?:DONE|PARTIAL|BLOCKED|NEEDS_DECISION)[`*\s—:-]*", "", alert_lines[0]).strip()
                        if cleaned_t:
                            hero_title = cleaned_t
            ico = ALERT_ICONS.get(kind, ALERT_ICONS["note"])
            body_blocks.append(
                f'<section class="callout callout-card callout-{kind}">'
                f'<div class="callout-title">{ico}<span>{html.escape(kind.upper())}</span></div>'
                f'<div class="callout-body">{"<br>".join(_render_inline(x) for x in alert_lines if x.strip())}</div></section>'
            )
            continue

        # GFM Table (including 1-column terminal Alert Cards like `| ⚠ WARNING · ... |`)
        if "|" in line and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1]):
            headers = _split_table_row(line)
            i += 2
            trows: List[List[str]] = []
            while i < n and "|" in lines[i] and lines[i].strip():
                trows.append(_split_table_row(lines[i]))
                i += 1
            if len(headers) == 1:
                hdr_m = re.search(r"\b(WARNING|IMPORTANT|CAUTION|TIP|NOTE|INSIGHT)\b", headers[0], re.IGNORECASE)
                if hdr_m:
                    kind = hdr_m.group(1).lower()
                    ico = ALERT_ICONS.get(kind, ALERT_ICONS["note"])
                    body_html = "<br>".join(_render_inline(r[0]) for r in trows if r and r[0].strip())
                    body_blocks.append(
                        f'<section class="callout callout-card callout-{kind}">'
                        f'<div class="callout-title">{ico}<span>{_render_inline(headers[0])}</span></div>'
                        f'<div class="callout-body">{body_html}</div></section>'
                    )
                    continue
            # Detect numeric columns for clean right alignment
            num_cols = set()
            for ci in range(1, len(headers)):
                if sum(1 for r in trows if ci < len(r) and _parse_num(r[ci]) is not None) >= max(1, len(trows) // 2):
                    num_cols.add(ci)
            thead = "".join(
                f'<th class="{"num" if ci in num_cols else ""}">{_render_inline(h)}</th>'
                for ci, h in enumerate(headers)
            )
            tbody_rows = []
            for r in trows:
                cells = []
                for idx_c in range(len(headers)):
                    val = r[idx_c] if idx_c < len(r) else ""
                    uval = val.strip().upper()
                    cls = ' class="num"' if idx_c in num_cols else ""
                    if uval in {"PASS", "GOOD", "DONE"}:
                        cells.append(f'<td><span class="pill pill-good">{html.escape(val)}</span></td>')
                    elif uval in {"FAIL", "BAD", "BLOCKED"}:
                        cells.append(f'<td><span class="pill pill-bad">{html.escape(val)}</span></td>')
                    elif uval in {"WARN", "SKIPPED", "PARTIAL", "PENDING"}:
                        cells.append(f'<td><span class="pill pill-warn">{html.escape(val)}</span></td>')
                    else:
                        cells.append(f"<td{cls}>{_render_inline(val)}</td>")
                tbody_rows.append("<tr>" + "".join(cells) + "</tr>")
            table_html = (
                f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead>'
                f'<tbody>{"".join(tbody_rows)}</tbody></table></div>'
            )
            chart_svg = _build_auto_graph_svg(headers, trows, captured_bars=captured_bars)
            body_blocks.append(table_html + (f'<div class="chart-wrap">{chart_svg}</div>' if chart_svg else ""))
            continue

        # Headings (also indexed into top sticky TOC)
        hm = re.match(r"^\s{0,3}(#{1,4})\s+(.+)$", line)
        if hm:
            lvl = min(4, max(2, len(hm.group(1))))
            heading_text = hm.group(2).strip()
            sec_counter += 1
            sec_id = f"sec-{sec_counter}"
            if lvl <= 3:
                toc_items.append((sec_id, heading_text))
            body_blocks.append(f'<h{lvl} id="{sec_id}">{_render_inline(heading_text)}</h{lvl}>')
            i += 1
            continue

        # Bold standalone section header (e.g. **已完成（Verified）**)
        bm = re.match(r"^\*\*([^*]{2,48})\*\*\s*$", stripped)
        if bm:
            sec_counter += 1
            sec_id = f"sec-{sec_counter}"
            sec_title = bm.group(1).strip()
            toc_items.append((sec_id, sec_title))
            body_blocks.append(f'<h3 id="{sec_id}" class="sec-heading">{html.escape(sec_title)}</h3>')
            i += 1
            continue

        # Unordered / Ordered lists
        if re.match(r"^\s*[-*]\s+", line):
            items_html: List[str] = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                items_html.append(f"<li>{_render_inline(re.sub(r'^\s*[-*]\s+', '', lines[i]))}</li>")
                i += 1
            body_blocks.append("<ul>" + "".join(items_html) + "</ul>")
            continue

        if re.match(r"^\s*\d+\.\s+", line):
            items_html = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                items_html.append(f"<li>{_render_inline(re.sub(r'^\s*\d+\.\s+', '', lines[i]))}</li>")
                i += 1
            body_blocks.append("<ol>" + "".join(items_html) + "</ol>")
            continue

        # Merge consecutive plain paragraph lines cleanly
        para_lines = [stripped]
        i += 1
        while i < n:
            nxt = lines[i]
            ns = nxt.strip()
            if (
                not ns
                or ns.startswith(("<!--", "#", ">", "```", "~~~", ":::", "- ", "* "))
                or re.match(r"^\d+\.\s+", ns)
                or SECTION_BANNER_RE.match(nxt)
                or ("|" in nxt and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1]))
            ):
                break
            para_lines.append(ns)
            i += 1
        body_blocks.append(f"<p>{_render_inline(' '.join(para_lines))}</p>")

    badge_cls = {
        "DONE": "status-done",
        "PARTIAL": "status-partial",
        "BLOCKED": "status-blocked",
        "NEEDS_DECISION": "status-decision",
    }.get(status_badge, "status-neutral")
    hero_cls = badge_cls.replace("status-", "hero-")
    badge_html = f'<span class="status-badge {badge_cls}">{html.escape(status_badge)}</span>' if status_badge else ""

    kpi_html = ""
    if kpi_cards:
        cards = "".join(_format_kpi_card(k) for k in kpi_cards[:4])
        kpi_html = f'<section class="kpi-grid">{cards}</section>'

    toc_html = ""
    if toc_items:
        pills = "".join(
            f'<a class="toc-pill" href="#{sid}">{html.escape(lbl)}</a>' for sid, lbl in toc_items[:8]
        )
        toc_html = f'<div class="toc-links">{pills}</div>'

    generated_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M")

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="auto">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(hero_title)}</title>
<style>
:root {{
  --canvas: #0d1117; --surface: #161b22; --surface-2: #21262d; --border: #30363d; --border-muted: #21262d;
  --fg: #e6edf3; --fg-muted: #8b949e; --accent: #58a6ff; --accent-soft: rgba(56,139,253,.14);
  --good: #3fb950; --good-bg: rgba(46,160,67,.15); --good-solid: #238636;
  --warn: #d29922; --warn-bg: rgba(187,128,9,.16); --warn-solid: #9e6a03;
  --bad: #f85149; --bad-bg: rgba(248,81,73,.15); --bad-solid: #da3633;
  --purple: #a371f7; --purple-bg: rgba(137,87,229,.16); --purple-solid: #8957e5;
  --shadow: 0 8px 24px rgba(1,4,9,.45);
}}
@media (prefers-color-scheme: light) {{
  :root[data-theme="auto"] {{
    --canvas: #f6f8fa; --surface: #ffffff; --surface-2: #f6f8fa; --border: #d0d7de; --border-muted: #d8dee4;
    --fg: #1f2328; --fg-muted: #656d76; --accent: #0969da; --accent-soft: rgba(9,105,218,.09);
    --good: #1a7f37; --good-bg: rgba(26,127,55,.12); --good-solid: #1f883d;
    --warn: #9a6700; --warn-bg: rgba(154,103,0,.12); --warn-solid: #9a6700;
    --bad: #cf222e; --bad-bg: rgba(207,34,46,.12); --bad-solid: #cf222e;
    --purple: #8250df; --purple-bg: rgba(130,80,223,.12); --purple-solid: #8250df;
    --shadow: 0 4px 16px rgba(31,35,40,.08);
  }}
}}
:root[data-theme="light"] {{
  --canvas: #f6f8fa; --surface: #ffffff; --surface-2: #f6f8fa; --border: #d0d7de; --border-muted: #d8dee4;
  --fg: #1f2328; --fg-muted: #656d76; --accent: #0969da; --accent-soft: rgba(9,105,218,.09);
  --good: #1a7f37; --good-bg: rgba(26,127,55,.12); --good-solid: #1f883d;
  --warn: #9a6700; --warn-bg: rgba(154,103,0,.12); --warn-solid: #9a6700;
  --bad: #cf222e; --bad-bg: rgba(207,34,46,.12); --bad-solid: #cf222e;
  --purple: #8250df; --purple-bg: rgba(130,80,223,.12); --purple-solid: #8250df;
  --shadow: 0 4px 16px rgba(31,35,40,.08);
}}
* {{ box-sizing: border-box; }}
html {{ scroll-behavior: smooth; }}
body {{
  margin: 0; background: var(--canvas); color: var(--fg);
  font: 14px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif;
}}
.topbar {{
  position: sticky; top: 0; z-index: 20;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 10px 22px; background: var(--surface); border-bottom: 1px solid var(--border);
  backdrop-filter: blur(8px);
}}
.toc-links {{ display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }}
.toc-pill {{
  font-size: 12px; color: var(--fg-muted); text-decoration: none; padding: 3px 10px;
  border-radius: 999px; border: 1px solid transparent; transition: all .15s;
}}
.toc-pill:hover {{ color: var(--fg); background: var(--surface-2); border-color: var(--border); }}
.top-actions {{ display: flex; gap: 8px; align-items: center; flex-shrink: 0; }}
.tool-btn {{
  cursor: pointer; font-size: 12px; font-weight: 500; color: var(--fg);
  background: var(--surface-2); border: 1px solid var(--border); border-radius: 6px; padding: 4px 10px;
}}
.tool-btn:hover {{ border-color: var(--accent); color: var(--accent); }}
.wrap {{ max-width: 980px; margin: 24px auto 48px; padding: 0 16px; }}
main {{
  background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
  box-shadow: var(--shadow); overflow: hidden;
}}
header.hero {{
  padding: 24px 32px 20px; border-bottom: 1px solid var(--border);
  border-top: 4px solid var(--accent); background: linear-gradient(180deg, var(--accent-soft), transparent 85%);
}}
header.hero.hero-done {{ border-top-color: var(--good-solid); background: linear-gradient(180deg, var(--good-bg), transparent 85%); }}
header.hero.hero-partial {{ border-top-color: var(--warn-solid); background: linear-gradient(180deg, var(--warn-bg), transparent 85%); }}
header.hero.hero-blocked {{ border-top-color: var(--bad-solid); background: linear-gradient(180deg, var(--bad-bg), transparent 85%); }}
header.hero.hero-decision {{ border-top-color: var(--purple-solid); background: linear-gradient(180deg, var(--purple-bg), transparent 85%); }}
.hero-row {{ display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }}
.hero h1 {{ margin: 0; font-size: 21px; font-weight: 600; line-height: 1.35; letter-spacing: -.01em; }}
.hero-meta {{ margin-top: 8px; font-size: 12px; color: var(--fg-muted); display: flex; gap: 14px; flex-wrap: wrap; }}
.status-badge {{
  font-size: 11.5px; font-weight: 700; padding: 3px 11px; border-radius: 999px;
  letter-spacing: .04em; color: #fff; text-transform: uppercase;
}}
.status-done {{ background: var(--good-solid); }} .status-partial {{ background: var(--warn-solid); }}
.status-blocked {{ background: var(--bad-solid); }} .status-decision {{ background: var(--purple-solid); }} .status-neutral {{ background: var(--fg-muted); }}
.content {{ padding: 28px 36px 38px; }}
.kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; margin: 0 0 28px; }}
.kpi-card {{
  background: var(--surface-2); border: 1px solid var(--border); border-left: 3px solid var(--accent);
  border-radius: 10px; padding: 12px 15px; transition: transform .15s, border-color .15s;
}}
.kpi-card:hover {{ transform: translateY(-1px); border-color: var(--accent); }}
.kpi-label {{ font-size: 11.5px; color: var(--fg-muted); text-transform: uppercase; letter-spacing: .03em; margin-bottom: 3px; }}
.kpi-val {{ font-size: 15px; font-weight: 650; color: var(--fg); }}
.tone-good {{ color: var(--good); }} .tone-bad {{ color: var(--bad); }} .tone-warn {{ color: var(--warn); }}
.sec-divider {{
  display: flex; align-items: center; gap: 10px; margin: 36px 0 18px; scroll-margin-top: 68px;
}}
.sec-divider:first-child {{ margin-top: 6px; }}
.sec-num {{
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; font-weight: 700;
  color: var(--accent); background: var(--accent-soft); border: 1px solid var(--border);
  padding: 2px 8px; border-radius: 6px; letter-spacing: .04em;
}}
.sec-name {{ font-size: 15.5px; font-weight: 650; color: var(--fg); white-space: nowrap; }}
.sec-rule {{ flex: 1; height: 1px; background: linear-gradient(90deg, var(--border), transparent); }}
h2, h3, h4 {{ margin: 34px 0 14px; font-weight: 600; scroll-margin-top: 68px; }}
h2 {{ font-size: 17px; padding-bottom: 8px; border-bottom: 1px solid var(--border-muted); }}
h3, .sec-heading {{ font-size: 15px; color: var(--fg); display: flex; align-items: center; gap: 8px; }}
.sec-heading::before {{ content: ""; width: 4px; height: 15px; border-radius: 2px; background: var(--accent); display: inline-block; }}
p, ul, ol {{ margin: 12px 0 18px; }}
li {{ margin: 6px 0; }}
code {{
  background: var(--surface-2); border: 1px solid var(--border-muted); padding: 1px 6px;
  border-radius: 5px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px;
}}
.table-wrap {{
  display: block; width: fit-content; max-width: 100%; overflow-x: auto;
  margin: 18px 0 24px; border: 1px solid var(--border); border-radius: 10px;
  box-shadow: 0 2px 8px rgba(1,4,9,.12);
}}
table {{ width: auto; border-collapse: collapse; font-size: 13px; }}
th, td {{ border-bottom: 1px solid var(--border-muted); padding: 9px 16px; text-align: left; }}
th {{ background: var(--surface-2); font-weight: 600; color: var(--fg); white-space: nowrap; }}
tbody tr:nth-child(even) {{ background: rgba(110,118,129,.04); }}
tbody tr:hover {{ background: var(--accent-soft); }}
tbody tr:last-child td {{ border-bottom: none; }}
th.num, td.num {{ text-align: right; font-variant-numeric: tabular-nums; font-family: ui-monospace, SFMono-Regular, monospace; white-space: nowrap; }}
.pill {{ display: inline-block; font-size: 11px; font-weight: 700; padding: 2px 9px; border-radius: 999px; letter-spacing: .03em; }}
.pill-good {{ background: var(--good-bg); color: var(--good); }}
.pill-bad {{ background: var(--bad-bg); color: var(--bad); }}
.pill-warn {{ background: var(--warn-bg); color: var(--warn); }}
.chart-wrap {{
  margin: 16px 0 26px; padding: 16px 18px; border: 1px solid var(--border);
  border-radius: 10px; background: var(--surface-2);
}}
.auto-chart {{ width: 100%; height: auto; display: block; }}
.chart-grid {{ stroke: var(--border); stroke-dasharray: 3 3; stroke-width: 1; opacity: .7; }}
.chart-label {{ fill: var(--fg); font-size: 12px; font-weight: 500; }}
.chart-val {{ fill: var(--fg-muted); font-size: 11.5px; font-family: ui-monospace, SFMono-Regular, monospace; }}
.chart-legend {{ font-size: 11.5px; font-weight: 600; }}
.chart-legend.muted {{ fill: var(--fg-muted); }} .chart-legend.accent {{ fill: var(--accent); }}
.bar-before {{ fill: var(--fg-muted); opacity: .48; }}
.bar-after {{ fill: var(--accent); }}
.bar-good {{ fill: var(--good); }}
.bar-bad {{ fill: var(--bad); }}
.callout {{
  border: 1px solid var(--border); border-radius: 10px; margin: 18px 0 24px;
  overflow: hidden; background: var(--surface); box-shadow: 0 2px 10px rgba(1,4,9,.14);
}}
.callout-title {{
  display: flex; align-items: center; gap: 8px; padding: 9px 15px;
  font-size: 12px; font-weight: 700; letter-spacing: .05em;
  background: var(--accent-soft); color: var(--accent); border-bottom: 1px solid var(--border-muted);
}}
.callout-body {{ padding: 13px 16px; line-height: 1.65; color: var(--fg); }}
.callout-tip, .callout-insight {{ border-color: rgba(63,185,80,.42); }}
.callout-tip .callout-title, .callout-insight .callout-title {{ background: var(--good-bg); color: var(--good); }}
.callout-warning {{ border-color: rgba(210,153,34,.45); }}
.callout-warning .callout-title {{ background: var(--warn-bg); color: var(--warn); }}
.callout-caution {{ border-color: rgba(248,81,73,.45); }}
.callout-caution .callout-title {{ background: var(--bad-bg); color: var(--bad); }}
.callout-important {{ border-color: rgba(163,113,247,.45); }}
.callout-important .callout-title {{ background: var(--purple-bg); color: var(--purple); }}
.alert-ico {{ flex-shrink: 0; }}
.fold-block {{ border: 1px solid var(--border); border-radius: 8px; margin: 14px 0; background: var(--surface-2); overflow: hidden; }}
.fold-block summary {{ cursor: pointer; font-weight: 600; padding: 10px 14px; list-style: none; display: flex; align-items: center; gap: 8px; }}
.fold-block summary::before {{ content: "▸"; transition: transform .15s; color: var(--fg-muted); }}
.fold-block[open] summary::before {{ transform: rotate(90deg); }}
.fold-body {{ padding: 10px 14px 14px; border-top: 1px solid var(--border); color: var(--fg-muted); background: var(--surface); }}
.code-wrap, .diagram-card {{ border: 1px solid var(--border); border-radius: 10px; margin: 18px 0 24px; overflow: hidden; background: var(--surface-2); }}
.code-bar {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 6px 12px; border-bottom: 1px solid var(--border); }}
.bar-btns {{ display: flex; gap: 6px; align-items: center; }}
.code-lang {{ font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .05em; color: var(--fg-muted); }}
.copy-btn {{
  cursor: pointer; font-size: 11px; color: var(--fg-muted); background: transparent;
  border: 1px solid var(--border); border-radius: 5px; padding: 2px 8px;
}}
.copy-btn:hover {{ color: var(--fg); border-color: var(--accent); }}
.diagram-stage {{ overflow: auto; padding: 18px 16px; background: var(--surface); text-align: center; }}
.diagram-svg-host {{ display: inline-block; transform-origin: top center; transition: transform .15s ease; }}
.diagram-svg-host svg {{ max-width: 100%; height: auto; display: block; margin: 0 auto; }}
.diagram-card.rendered .diagram-source:not(.show-src) {{ display: none; }}
.diagram-source[hidden] {{ display: none; }}
pre {{ margin: 0; padding: 14px; overflow-x: auto; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px; line-height: 1.55; }}
pre code {{ background: none; border: none; padding: 0; }}
.diff-pre {{ padding: 8px 0; }}
.diff-line {{ display: block; padding: 0 14px; }}
.diff-add {{ background: var(--good-bg); color: var(--good); }}
.diff-del {{ background: var(--bad-bg); color: var(--bad); }}
.diff-hunk {{ background: var(--accent-soft); color: var(--accent); }}
a {{ color: var(--accent); text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
@media print {{ .topbar, .copy-btn {{ display: none; }} body {{ background: #fff; }} main {{ box-shadow: none; border: none; }} }}
</style>
</head>
<body>
<nav class="topbar">
  {toc_html or '<span class="toc-pill">CLI Report</span>'}
  <div class="top-actions">
    <button type="button" class="tool-btn" onclick="toggleTheme()">Theme</button>
    <button type="button" class="tool-btn" onclick="window.print()">Print</button>
  </div>
</nav>
<div class="wrap">
<main>
  <header class="hero {hero_cls}">
    <div class="hero-row">{badge_html}<h1>{html.escape(hero_title)}</h1></div>
    <div class="hero-meta"><span>Generated {html.escape(generated_at)}</span><span>Offline Self-Contained · GitHub Primer Style</span></div>
  </header>
  <div class="content">
    {kpi_html}
    {"".join(body_blocks)}
  </div>
</main>
</div>
<script>
function isLightTheme() {{
  const cur = document.documentElement.getAttribute("data-theme");
  return cur === "light" || (cur === "auto" && window.matchMedia("(prefers-color-scheme: light)").matches);
}}
function toggleTheme() {{
  document.documentElement.setAttribute("data-theme", isLightTheme() ? "dark" : "light");
  if (window.__renderMermaidAll) window.__renderMermaidAll();
}}
function copyCode(btn) {{
  const code = btn.closest(".code-wrap").querySelector("code").innerText;
  if (navigator.clipboard) {{
    navigator.clipboard.writeText(code).then(() => {{
      btn.textContent = "Copied"; setTimeout(() => btn.textContent = "Copy", 1200);
    }});
  }}
}}
function copyDiagram(btn) {{
  const card = btn.closest(".diagram-card");
  const src = card.querySelector(".mermaid-src");
  let text = "";
  if (src) {{
    try {{ text = JSON.parse(src.textContent || '""'); }} catch {{ text = src.textContent || ""; }}
  }} else {{
    const code = card.querySelector("code");
    text = code ? (code.textContent || "") : "";
  }}
  if (text && navigator.clipboard) {{
    navigator.clipboard.writeText(text).then(() => {{
      btn.textContent = "Copied"; setTimeout(() => btn.textContent = "Copy", 1200);
    }});
  }}
}}
function toggleDiagramSource(btn) {{
  const card = btn.closest(".diagram-card");
  const pre = card.querySelector(".diagram-source");
  if (!pre) return;
  if (pre.hasAttribute("hidden")) {{ pre.removeAttribute("hidden"); pre.classList.add("show-src"); }}
  else {{ pre.classList.toggle("show-src"); if (!card.classList.contains("rendered")) pre.setAttribute("hidden", ""); }}
}}
function zoomDiagram(btn, delta) {{
  const card = btn.closest(".diagram-card");
  const host = card.querySelector(".diagram-svg-host");
  if (!host) return;
  let z = delta === 0 ? 1 : Math.min(2.5, Math.max(0.45, parseFloat(card.dataset.zoom || "1") + delta));
  card.dataset.zoom = z.toFixed(2);
  host.style.transform = z === 1 ? "" : "scale(" + z + ")";
}}
{"" if not has_mermaid else ('''
(function loadMermaid() {
  const allowCdn = ''' + ("true" if allow_cdn else "false") + ''';
  const sources = [];
  if (location.protocol.startsWith("http")) sources.push("/vendor/mermaid.min.js");''' + (
    '\n  sources.push("https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js");' if allow_cdn else ""
) + '''
  function tryNext(idx) {
    if (idx >= sources.length) return;
    const s = document.createElement("script");
    s.src = sources[idx];
    s.onload = () => initMermaid();
    s.onerror = () => tryNext(idx + 1);
    document.head.appendChild(s);
  }
  async function initMermaid() {
    if (!window.mermaid) return;
    window.__renderMermaidAll = async function() {
      const dark = !isLightTheme();
      window.mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: dark ? "dark" : "default",
        flowchart: { htmlLabels: true, curve: "basis" },
        sequence: { useMaxWidth: true, mirrorActors: false },
      });
      const cards = document.querySelectorAll(".diagram-card");
      let seq = 0;
      for (const card of cards) {
        const srcEl = card.querySelector(".mermaid-src");
        const host = card.querySelector(".diagram-svg-host");
        if (!srcEl || !host) continue;
        try {
          const diagramText = JSON.parse(srcEl.textContent || '""');
          const out = await window.mermaid.render("mmd-" + Date.now() + "-" + (++seq), diagramText);
          host.innerHTML = out.svg;
          card.classList.add("rendered");
        } catch (err) {
          host.textContent = "";
          const box = document.createElement("div");
          box.style.color = "var(--warn)";
          box.style.fontSize = "12px";
          box.textContent = "Mermaid render error: " + String(err);
          host.appendChild(box);
        }
      }
    };
    await window.__renderMermaidAll();
  }
  tryNext(0);
})();
''')}
</script>
</body>
</html>
"""
    meta = {
        "title": hero_title,
        "status": status_badge or "INFO",
        "metrics": kpi_cards[:4],
        "bars": captured_bars[:8],
    }
    return doc, meta


def render_markdown_to_html(md: str, page_title: Optional[str] = None, *, allow_cdn: bool = False) -> str:
    """Backward-compatible helper returning only the rendered HTML string."""
    doc, _ = render_markdown_with_meta(md, page_title=page_title, allow_cdn=allow_cdn)
    return doc


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render CLI report Markdown to GitHub Primer–styled offline HTML with optional localhost preview."
    )
    parser.add_argument("--input", required=True, help="Input Markdown file path, or '-' for stdin.")
    parser.add_argument("--output", required=True, type=Path, help="Output HTML file path.")
    parser.add_argument("--title", default=None, help="Optional fallback HTML page title.")
    parser.add_argument(
        "--allow-cdn",
        action="store_true",
        help="Opt in to jsDelivr CDN fallback for Mermaid when local /vendor/mermaid.min.js is unavailable.",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Publish to $CLI_REPORT_DIR, ensure localhost HTTP server is running, and print a Ctrl+Click-able URL.",
    )
    parser.add_argument("--slug", default=None, help="Optional URL slug when --serve is enabled.")
    parser.add_argument("--port", type=int, default=None, help="Preview HTTP port (default: 18765).")
    parser.add_argument("--report-dir", type=Path, default=None, help="Override $CLI_REPORT_DIR.")
    parser.add_argument("--open", action="store_true", dest="open_browser", help="Also open in host browser.")
    args = parser.parse_args(argv)

    md = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
    rendered, meta = render_markdown_with_meta(md, page_title=args.title, allow_cdn=args.allow_cdn)
    atomic_write_text(args.output, rendered)

    preview_url = ""
    if args.serve:
        entry = report_server.publish_report(
            args.output,
            report_dir=args.report_dir,
            port=args.port,
            slug=args.slug,
            title=meta["title"],
            status=meta["status"],
            metrics=meta["metrics"],
            bars=meta["bars"],
        )
        ok = report_server.ensure_server_running(report_dir=args.report_dir, port=args.port)
        preview_url = entry["url"]
        if ok:
            print(preview_url)
        else:
            print(f"{preview_url} (start server via: python3 {SCRIPT_DIR / 'report_server.py'} serve)", file=sys.stderr)

    if args.open_browser:
        report_server.open_in_browser(preview_url or str(args.output.resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
