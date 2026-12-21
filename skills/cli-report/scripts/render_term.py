#!/usr/bin/env python3
"""CJK-aware rich ANSI terminal renderer for cli-report Markdown.

Renders a CLI completion report directly in any terminal with:
- Colored `01 / 02 / 03` full-width section dividers with generous vertical spacing
- Content-fit (auto-width) rounded Unicode tables (never stretched across empty width)
- True full-bordered colored Cards for Warning / Important / Tip / Caution / Note
- Inline Unicode horizontal bar charts beneath numeric comparison tables
- Zero third-party dependencies & full CJK/wide-character display width alignment
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path
from typing import List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_report import split_kpi_for_render  # noqa: E402

STATUS_RE = re.compile(r"^\s{0,3}#{1,3}\s+\[(DONE|PARTIAL|BLOCKED|NEEDS_DECISION)\]\s+(.+)$")
SECTION_BANNER_RE = re.compile(r"^\s*[━─═]{2,}\s+`?([^`━─═]+?)`?\s+[━─═]{2,}\s*$")
METRICS_RE = re.compile(r"^\s*>\s*(?:指标|关键指标|Metrics|KPI)\s*[:：]\s*(.+)$", re.IGNORECASE)
ALERT_RE = re.compile(r"^\s*>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", re.IGNORECASE)
DIRECTIVE_OPEN_RE = re.compile(r"^\s{0,3}(:{3,})[ \t]*([A-Za-z][A-Za-z0-9-]*)(?:[ \t]+(.*))?$")
TABLE_SEP_RE = re.compile(r"^\s*\|[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|\s*$")
NUM_CELL_RE = re.compile(r"^\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z%µ]*)\s*$")
ANSI_STRIP_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|[\x80-\x9f]"
)

# ANSI SGR helpers (24-bit truecolor with clean reset)
RST = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
FG_TEXT = "\x1b[38;2;230;237;243m"
FG_MUTED = "\x1b[38;2;139;148;158m"
FG_BORDER = "\x1b[38;2;72;79;88m"
FG_ACCENT = "\x1b[38;2;88;166;255m"
FG_GOOD = "\x1b[38;2;63;185;80m"
FG_WARN = "\x1b[38;2;210;153;34m"
FG_BAD = "\x1b[38;2;248;81;73m"
FG_PURPLE = "\x1b[38;2;163;113;247m"
BG_GOOD = "\x1b[48;2;35;134;54m\x1b[38;2;255;255;255m"
BG_WARN = "\x1b[48;2;158;106;3m\x1b[38;2;255;255;255m"
BG_BAD = "\x1b[48;2;218;54;51m\x1b[38;2;255;255;255m"
BG_PURPLE = "\x1b[48;2;137;87;229m\x1b[38;2;255;255;255m"


def display_width(text: str) -> int:
    """Calculate terminal cell width accounting for CJK fullwidth chars and ANSI escapes."""
    clean = ANSI_STRIP_RE.sub("", text)
    width = 0
    for ch in clean:
        if unicodedata.combining(ch):
            continue
        ea = unicodedata.east_asian_width(ch)
        width += 2 if ea in ("W", "F") else 1
    return width


def pad_right(text: str, target_w: int) -> str:
    gap = target_w - display_width(text)
    return text + (" " * max(0, gap))


def pad_left(text: str, target_w: int) -> str:
    gap = target_w - display_width(text)
    return (" " * max(0, gap)) + text


def wrap_display(text: str, max_w: int) -> List[str]:
    """Wrap plain text cleanly to fit within max_w terminal cells (CJK-safe)."""
    if max_w < 8:
        max_w = 8
    out: List[str] = []
    for raw_line in text.splitlines() or [""]:
        cur = ""
        cur_w = 0
        for ch in raw_line:
            cw = 0 if unicodedata.combining(ch) else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1)
            if cur and cur_w + cw > max_w:
                out.append(cur)
                cur = ch
                cur_w = cw
            else:
                cur += ch
                cur_w += cw
        out.append(cur)
    return out


def fit_display(txt: str, w: int, right: bool = False) -> str:
    """Truncate to width w with an ellipsis, then pad; CJK-aware and never exceeds w."""
    if w <= 0:
        return ""
    if display_width(txt) > w:
        budget = w - 1 if w >= 2 else w
        acc = ""
        aw = 0
        for ch in txt:
            cw = 0 if unicodedata.combining(ch) else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1)
            if aw + cw > budget:
                break
            acc += ch
            aw += cw
        txt = acc + ("…" if w >= 2 else "")
    return pad_left(txt, w) if right else pad_right(txt, w)


def _strip_md_inline(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return text.strip()


def _parse_num(raw: str) -> Optional[Tuple[float, str]]:
    m = NUM_CELL_RE.match(raw or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "")), m.group(2)
    except ValueError:
        return None


def _split_row(line: str) -> List[str]:
    """Split a GFM table row respecting backslash-escaped pipes (\\|) and inline code spans."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: List[str] = []
    cur: List[str] = []
    in_code = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and not in_code and i + 1 < n and s[i + 1] == "|":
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


def _paint(color: str, text: str, use_color: bool) -> str:
    return f"{color}{text}{RST}" if use_color else text


def _render_card(title: str, body_lines: List[str], color: str, max_width: int, use_color: bool) -> List[str]:
    """Render a full-bordered rounded Unicode Card sized naturally to its content."""
    clean_lines = [_strip_md_inline(b) for b in body_lines if b.strip()]
    max_inner = max(4, min(max_width - 4, 84))
    safe_title = _strip_md_inline(title)
    wrapped: List[str] = []
    for ln in clean_lines:
        wrapped.extend(wrap_display(ln, max_inner))
    if not wrapped:
        wrapped = [""]
    inner_w = max([min(display_width(safe_title) + 2, max_inner)] + [display_width(ln) for ln in wrapped])
    inner_w = min(inner_w, max_inner)

    title_budget = max(0, inner_w - 2)
    title_w = display_width(safe_title)
    if title_w > title_budget:
        safe_title = fit_display(safe_title, title_budget).rstrip()
        title_w = display_width(safe_title)
    top_bar_len = max(0, inner_w - title_w - 1)
    top = f"╭─ {safe_title} {'─' * top_bar_len}╮"
    bot = f"╰{'─' * (inner_w + 2)}╯"

    out = [_paint(color + BOLD, top, use_color)]
    for ln in wrapped:
        padded = pad_right(ln, inner_w)
        left_b = _paint(color, "│", use_color)
        right_b = _paint(color, "│", use_color)
        out.append(f"{left_b} {padded} {right_b}")
    out.append(_paint(color, bot, use_color))
    return out


def _render_table(headers: List[str], rows: List[List[str]], max_width: int, use_color: bool) -> List[str]:
    """Render a compact, content-fit rounded Unicode table (never stretched to full width)."""
    ncols = len(headers)
    clean_h = [_strip_md_inline(h) for h in headers]
    clean_r = [[_strip_md_inline(r[c] if c < len(r) else "") for c in range(ncols)] for r in rows]

    # Right-align numeric columns
    num_cols = set()
    for ci in range(1, ncols):
        if sum(1 for r in clean_r if _parse_num(r[ci]) is not None) >= max(1, len(clean_r) // 2):
            num_cols.add(ci)

    widths = [display_width(h) for h in clean_h]
    for r in clean_r:
        for ci, cell in enumerate(r):
            widths[ci] = max(widths[ci], display_width(cell))

    # Shrink widest column until it fits; floor at 1 so narrow terminals never overflow
    total_w = sum(widths) + 3 * ncols + 1
    while total_w > max_width and max(widths) > 1:
        widest = widths.index(max(widths))
        widths[widest] -= 1
        total_w = sum(widths) + 3 * ncols + 1
    while total_w > max_width and ncols > 1:
        ncols -= 1
        widths = widths[:ncols]
        clean_h = clean_h[:ncols]
        clean_r = [r[:ncols] for r in clean_r]
        num_cols = {c for c in num_cols if c < ncols}
        total_w = sum(widths) + 3 * ncols + 1

    _fit = fit_display

    def _color_status(cell: str, padded: str) -> str:
        u = cell.strip().upper()
        if u in {"PASS", "GOOD", "DONE"}:
            return _paint(FG_GOOD + BOLD, padded, use_color)
        if u in {"FAIL", "BAD", "BLOCKED"}:
            return _paint(FG_BAD + BOLD, padded, use_color)
        if u in {"WARN", "SKIPPED", "PARTIAL", "PENDING"}:
            return _paint(FG_WARN + BOLD, padded, use_color)
        return padded

    top = _paint(FG_BORDER, "╭" + "┬".join("─" * (w + 2) for w in widths) + "╮", use_color)
    mid = _paint(FG_BORDER, "├" + "┼".join("─" * (w + 2) for w in widths) + "┤", use_color)
    bot = _paint(FG_BORDER, "╰" + "┴".join("─" * (w + 2) for w in widths) + "╯", use_color)
    sep = _paint(FG_BORDER, "│", use_color)

    hdr_cells = [_paint(FG_ACCENT + BOLD, _fit(clean_h[ci], widths[ci], ci in num_cols), use_color) for ci in range(ncols)]
    out = [top, f"{sep} " + f" {sep} ".join(hdr_cells) + f" {sep}", mid]
    for r in clean_r:
        cells = [_color_status(r[ci], _fit(r[ci], widths[ci], ci in num_cols)) for ci in range(ncols)]
        out.append(f"{sep} " + f" {sep} ".join(cells) + f" {sep}")
    out.append(bot)

    # Optional inline Unicode hbars chart when numeric columns have >= 2 rows
    lower_h = [h.lower() for h in clean_h]
    before_ci = next((i for i, h in enumerate(lower_h) if h in {"before", "baseline", "old"}), None)
    after_ci = next((i for i, h in enumerate(lower_h) if h in {"after", "patched", "new"}), None)
    delta_ci = next((i for i, h in enumerate(lower_h) if h in {"delta", "change"}), None)
    status_ci = next((i for i, h in enumerate(lower_h) if h == "status"), None)

    def _bar_str(val: float, max_v: float, bar_w: int, color: str, char: str = "█") -> str:
        if abs(val) == 0 or max_v <= 0:
            return " " * bar_w
        cells_f = (abs(val) / max_v) * bar_w
        full = int(cells_f)
        rem = round((cells_f - full) * 8)
        tip = ("▏▎▍▌▋▊▉█"[rem - 1] if rem > 0 else "") if char == "█" else ""
        raw_b = (char * full) + tip
        return pad_right(_paint(color, raw_b or ("▏" if char == "█" else "░"), use_color), bar_w)

    if before_ci is not None and after_ci is not None and len(clean_r) >= 2:
        paired = []
        for r in clean_r:
            b = _parse_num(r[before_ci])
            a = _parse_num(r[after_ci])
            if b is not None and a is not None:
                d_s = r[delta_ci] if delta_ci is not None and delta_ci < len(r) else ""
                st_s = r[status_ci].strip().lower() if status_ci is not None and status_ci < len(r) else ""
                paired.append((r[0], b[0], a[0], b[1] or a[1], d_s, st_s))
        if len(paired) >= 2:
            bar_w = min(22, max(10, max_width - 48))
            lbl_w = min(20, max(display_width(x[0]) for x in paired))
            out.append("")
            legend = (
                f"  {_paint(FG_MUTED, '▓ ' + clean_h[before_ci], use_color)}   "
                f"{_paint(FG_GOOD, '█ ' + clean_h[after_ci], use_color)}"
            )
            out.append(legend)
            for lbl, b_val, a_val, unit, d_s, st_s in paired[:6]:
                row_max = max(abs(b_val), abs(a_val)) or 1.0
                a_col = FG_GOOD if st_s in {"good", "pass"} else (FG_BAD if st_s in {"bad", "fail"} else FG_ACCENT)
                unit_s = f" {unit}" if unit else ""
                delta_s = f" ({d_s})" if d_s else ""
                out.append(f"  {_fit(lbl, lbl_w)}  {_bar_str(b_val, row_max, bar_w, FG_MUTED, '▓')}  {_paint(FG_MUTED, f'{b_val:g}{unit_s}', use_color)}")
                out.append(f"  {' ' * lbl_w}  {_bar_str(a_val, row_max, bar_w, a_col, '█')}  {_paint(a_col + BOLD, f'{a_val:g}{unit_s}{delta_s}', use_color)}")
    elif num_cols and len(clean_r) >= 2:
        ci = min(num_cols)
        parsed = [(r[0], _parse_num(r[ci])) for r in clean_r]
        valid = [(lbl, p[0], p[1]) for lbl, p in parsed if p is not None]
        if len(valid) >= 2:
            max_v = max(abs(v) for _, v, _ in valid) or 1.0
            bar_w = min(24, max(10, max_width - 42))
            lbl_w = min(22, max(display_width(lbl) for lbl, _, _ in valid))
            out.append("")
            out.append(_paint(FG_MUTED, f"  ▸ {clean_h[ci]}", use_color))
            for lbl, val, unit in valid[:8]:
                unit_s = f" {unit}" if unit else ""
                out.append(f"  {_fit(lbl, lbl_w)}  {_bar_str(val, max_v, bar_w, FG_ACCENT)}  {_paint(FG_MUTED, f'{val:g}{unit_s}', use_color)}")
    return out


def render_markdown_to_terminal(md: str, *, width: int = 88, use_color: bool = True) -> str:
    """Render cli-report Markdown into a spacious, card-based terminal string."""
    lines = md.splitlines()
    out: List[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("<!--"):
            i += 1
            continue

        # Status Hero Banner
        sm = STATUS_RE.match(line)
        if sm:
            st, title = sm.group(1), sm.group(2).strip()
            bg = {"DONE": BG_GOOD, "PARTIAL": BG_WARN, "BLOCKED": BG_BAD, "NEEDS_DECISION": BG_PURPLE}.get(st, BG_GOOD)
            badge = _paint(bg + BOLD, f" {st} ", use_color)
            title_budget = max(1, width - display_width(st) - 4)
            title_txt = fit_display(_strip_md_inline(title), title_budget).rstrip()
            out.append(f"{badge}  {_paint(FG_TEXT + BOLD, title_txt, use_color)}")
            out.append("")
            i += 1
            continue

        # Metrics strip -> compact fit-width horizontal table
        mm = METRICS_RE.match(line)
        if mm:
            parts = split_kpi_for_render(mm.group(1))
            if parts:
                hdrs, vals = [], []
                for p in parts:
                    m_kv = re.match(r"^([^:：\s]{2,14})(?:\s*[:：]\s*|\s+)(.+)$", p)
                    if m_kv:
                        hdrs.append(m_kv.group(1))
                        vals.append(m_kv.group(2))
                    else:
                        hdrs.append("KPI")
                        vals.append(p)
                out.extend(_render_table(hdrs, [vals], width, use_color))
                out.append("")
            i += 1
            continue

        # Full-width numbered section divider with generous vertical breathing room
        sbm = SECTION_BANNER_RE.match(line)
        if sbm:
            lbl = sbm.group(1).strip()
            if out and out[-1] != "":
                out.append("")
            out.append("")
            rule_len = max(6, width - display_width(lbl) - 5)
            bar = _paint(FG_ACCENT + BOLD, f"━━ {lbl} ", use_color) + _paint(FG_BORDER, "━" * rule_len, use_color)
            out.append(bar)
            out.append("")
            i += 1
            continue

        # GFM Alert -> Full-bordered colored Card
        am = ALERT_RE.match(line)
        if am:
            kind = am.group(1).upper()
            alines: List[str] = []
            i += 1
            while i < n and lines[i].lstrip().startswith(">"):
                alines.append(lines[i].lstrip()[1:].lstrip())
                i += 1
            tone_map = {
                "WARNING": (FG_WARN, "⚠ WARNING"),
                "CAUTION": (FG_BAD, "🛑 CAUTION"),
                "IMPORTANT": (FG_PURPLE, "◆ IMPORTANT"),
                "TIP": (FG_GOOD, "✦ TIP"),
                "NOTE": (FG_ACCENT, "ℹ NOTE"),
            }
            col, title = tone_map.get(kind, (FG_ACCENT, kind))
            out.extend(_render_card(title, alines, col, width, use_color))
            out.append("")
            continue

        # Fenced code blocks (diff coloring + rounded card frame)
        fm = re.match(r"^\s{0,3}(`{3,}|~{3,})([^\s`]*)", line)
        if fm:
            fchar, flen, lang = fm.group(1)[0], len(fm.group(1)), (fm.group(2) or "text").lower()
            clines: List[str] = []
            i += 1
            while i < n:
                if re.match(rf"^\s{{0,3}}{re.escape(fchar)}{{{flen},}}\s*$", lines[i]):
                    i += 1
                    break
                clines.append(lines[i])
                i += 1
            max_inner = max(24, min(width - 4, 84))
            inner_w = max([display_width(lang) + 2] + [min(max_inner, display_width(cl)) for cl in clines or [""]])
            top_bar_len = max(1, inner_w - display_width(lang) - 1)
            out.append(_paint(FG_BORDER, f"╭─ {lang} {'─' * top_bar_len}╮", use_color))
            lb = _paint(FG_BORDER, "│", use_color)
            for cl in clines:
                segs = wrap_display(cl, max_inner) if cl else [""]
                for seg in segs:
                    padded = pad_right(seg, inner_w)
                    if lang == "diff":
                        if cl.startswith("+") and not cl.startswith("+++"):
                            padded = _paint(FG_GOOD, padded, use_color)
                        elif cl.startswith("-") and not cl.startswith("---"):
                            padded = _paint(FG_BAD, padded, use_color)
                        elif cl.startswith("@@"):
                            padded = _paint(FG_ACCENT, padded, use_color)
                    out.append(f"{lb} {padded} {lb}")
            out.append(_paint(FG_BORDER, f"╰{'─' * (inner_w + 2)}╯", use_color))
            out.append("")
            continue

        # ::: directive blocks (details / callouts)
        dm = DIRECTIVE_OPEN_RE.match(line)
        if dm:
            colons, dtype, dtitle = dm.group(1), dm.group(2).lower(), (dm.group(3) or "").strip()
            inner_lines: List[str] = []
            i += 1
            while i < n:
                if re.match(rf"^\s{{0,3}}:{len(colons),}\s*$", lines[i]) or lines[i].strip() == colons:
                    i += 1
                    break
                inner_lines.append(lines[i])
                i += 1
            if dtype in {"details", "fold"}:
                out.extend(_render_card(f"▸ {dtitle or 'Details'}", inner_lines, FG_MUTED, width, use_color))
            else:
                out.extend(_render_card(dtitle or dtype.upper(), inner_lines, FG_ACCENT, width, use_color))
            out.append("")
            continue

        # GFM Table -> 1-col Alert Card OR content-fit rounded Unicode table (+ optional hbars)
        if "|" in line and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1]):
            if out and out[-1] != "":
                out.append("")
            headers = _split_row(line)
            i += 2
            trows: List[List[str]] = []
            while i < n and "|" in lines[i] and lines[i].strip():
                trows.append(_split_row(lines[i]))
                i += 1
            if len(headers) == 1:
                hdr_m = re.search(r"\b(WARNING|IMPORTANT|CAUTION|TIP|NOTE|INSIGHT)\b", headers[0], re.IGNORECASE)
                if hdr_m:
                    tone_map = {
                        "WARNING": FG_WARN,
                        "CAUTION": FG_BAD,
                        "IMPORTANT": FG_PURPLE,
                        "TIP": FG_GOOD,
                        "INSIGHT": FG_GOOD,
                        "NOTE": FG_ACCENT,
                    }
                    col = tone_map.get(hdr_m.group(1).upper(), FG_ACCENT)
                    body_lines = [r[0] for r in trows if r and r[0].strip()]
                    out.extend(_render_card(_strip_md_inline(headers[0]), body_lines, col, width, use_color))
                    out.append("")
                    continue
            out.extend(_render_table(headers, trows, width, use_color))
            out.append("")
            continue

        # Standard Markdown headings -> colored banner with generous spacing
        hm = re.match(r"^\s{0,3}(#{1,4})\s+(.+)$", line)
        if hm:
            lbl = _strip_md_inline(hm.group(2).strip())
            if out and out[-1] != "":
                out.append("")
            out.append("")
            rule_len = max(6, width - display_width(lbl) - 5)
            out.append(_paint(FG_ACCENT + BOLD, f"━━ {lbl} ", use_color) + _paint(FG_BORDER, "━" * rule_len, use_color))
            out.append("")
            i += 1
            continue

        # Lists & paragraphs
        if re.match(r"^\s*[-*]\s+", line):
            bullet = _paint(FG_ACCENT, "•", use_color)
            body = _strip_md_inline(re.sub(r"^\s*[-*]\s+", "", line))
            for idx_l, wl in enumerate(wrap_display(body, width - 4)):
                out.append(f"  {bullet} {wl}" if idx_l == 0 else f"    {wl}")
            i += 1
            continue

        body = _strip_md_inline(stripped)
        for wl in wrap_display(body, width):
            out.append(wl)
        out.append("")
        i += 1

    # Trim trailing blank lines
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Render cli-report Markdown with auto-width tables and colored cards in terminal.")
    parser.add_argument("input", nargs="?", default="-", help="Input Markdown file path, or '-' for stdin.")
    parser.add_argument("--width", type=int, default=None, help="Target terminal width in columns.")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI color codes.")
    args = parser.parse_args(argv)

    md = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
    term_w = args.width or min(96, shutil.get_terminal_size((88, 24)).columns)
    use_color = not args.no_color and os.environ.get("NO_COLOR") is None
    sys.stdout.write(render_markdown_to_terminal(md, width=term_w, use_color=use_color))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
