"""Frontmatter, body, token estimation, and reference parsing for SKILL.md."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None


FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---(?:\s*\n|\Z)", re.DOTALL)
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
FENCED_CODE_RE = re.compile(r"(?:```.*?```|~~~.*?~~~)", re.DOTALL)
INLINE_REF_RE = re.compile(
    r"(?:`|\()((?:references|scripts|templates|assets|evals)/[A-Za-z0-9_.\-/]+)(?:`|\))"
)
BACKTICK_SPAN_RE = re.compile(r"`([^`\n]+)`")
CMD_REL_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_./\-<>])((?:references|scripts|templates|assets|evals)/[A-Za-z0-9_.\-/]+)"
)
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)#\s]+)(?:#([^)\s]+))?\)")


@dataclass
class ParsedSkill:
    root: Path
    skill_md_path: Path
    raw_text: str
    frontmatter: dict[str, Any]
    frontmatter_error: str | None
    body: str
    body_start_line: int
    body_lines: int
    est_body_tokens: int
    est_desc_tokens: int
    content_sha256: str
    referenced_paths: list[tuple[str, int]] = field(default_factory=list)
    md_links: list[tuple[str, str | None, int]] = field(default_factory=list)


def estimate_tokens(text: str) -> int:
    """Bilingual (ZH+EN) token estimator without external tokenizer deps.

    Empirical approximation: ~1.5 tokens per CJK char (conservative upper bound
    across BPE tokenizers) and ~0.25 tokens per non-CJK char (~4 chars/token).
    """
    if not text:
        return 0
    cjk_count = len(CJK_CHAR_RE.findall(text))
    non_cjk = len(text) - cjk_count
    return int(cjk_count * 1.5 + non_cjk / 4.0)


def _strip_yaml_comment(value: str) -> str:
    """Remove inline '#' comments outside single/double quotes."""
    in_single = False
    in_double = False
    for idx, ch in enumerate(value):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or value[idx - 1].isspace():
                return value[:idx].strip()
    return value.strip()


def _parse_yaml_scalar(raw: str) -> tuple[Any, str | None]:
    val = _strip_yaml_comment(raw)
    if not val:
        return "", None
    if val[0] in ("'", '"'):
        quote = val[0]
        if len(val) < 2 or not val.endswith(quote):
            return val, f"Unclosed {quote}-quoted scalar in YAML frontmatter"
        return val[1:-1], None
    if val.startswith("["):
        if not val.endswith("]"):
            return val, "Unclosed inline list in YAML frontmatter"
        inner = val[1:-1].strip()
        if not inner:
            return [], None
        items: list[Any] = []
        for part in inner.split(","):
            item, err = _parse_yaml_scalar(part.strip())
            if err:
                return val, err
            items.append(item)
        return items, None
    return val, None


def _fallback_yaml_parse(raw_yaml: str) -> tuple[dict[str, Any], str | None]:
    """Fallback YAML parser supporting comments, folded/literal blocks, lists, and 1-level nested maps."""
    result: dict[str, Any] = {}
    current_key: str | None = None
    block_style: str | None = None
    nested_parent: str | None = None
    buf: list[str] = []

    def _flush_block() -> None:
        nonlocal current_key, block_style, buf
        if current_key is not None and block_style is not None:
            if block_style.startswith("|"):
                joined = "\n".join(buf)
                if block_style == "|" and joined:
                    joined += "\n"
                result[current_key] = joined
            else:
                result[current_key] = " ".join(s.strip() for s in buf if s.strip()).strip()
        current_key = None
        block_style = None
        buf = []

    for line in raw_yaml.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            if current_key is not None and block_style and block_style.startswith("|"):
                buf.append("")
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            _flush_block()
            nested_parent = None
            if ":" not in line:
                return result, f"Invalid YAML frontmatter line (missing ':'): {line.strip()[:60]}"
            k, v = line.split(":", 1)
            k = k.strip()
            if not k:
                return result, f"Invalid YAML frontmatter empty key: {line.strip()[:60]}"
            v_clean = _strip_yaml_comment(v)
            if v_clean in (">", ">-", "|", "|-"):
                current_key = k
                block_style = v_clean
                buf = []
            elif v_clean == "":
                result[k] = {}
                nested_parent = k
            else:
                parsed_val, err = _parse_yaml_scalar(v)
                if err:
                    return result, err
                result[k] = parsed_val
        elif current_key is not None and block_style is not None:
            buf.append(line[min(indent, 2) :] if block_style.startswith("|") else line.strip())
        elif nested_parent is not None:
            stripped = line.strip()
            if stripped.startswith("- "):
                if not isinstance(result.get(nested_parent), list):
                    result[nested_parent] = []
                item, err = _parse_yaml_scalar(stripped[2:].strip())
                if err:
                    return result, err
                result[nested_parent].append(item)
            elif ":" in stripped:
                sub_k, sub_v = stripped.split(":", 1)
                sub_k = sub_k.strip()
                parsed_val, err = _parse_yaml_scalar(sub_v)
                if err:
                    return result, err
                if not isinstance(result.get(nested_parent), dict):
                    result[nested_parent] = {}
                result[nested_parent][sub_k] = parsed_val
            else:
                return result, f"Invalid indented YAML line under '{nested_parent}': {stripped[:60]}"
        else:
            return result, f"Unexpected indented YAML line: {line.strip()[:60]}"

    _flush_block()
    return result, None


def strip_fenced_code(text: str) -> str:
    """Replace fenced code blocks with blank lines preserving line numbers."""
    def _repl(match: re.Match[str]) -> str:
        newlines = match.group(0).count("\n")
        return "\n" * newlines
    return FENCED_CODE_RE.sub(_repl, text)


def parse_skill_dir(skill_dir: Path) -> ParsedSkill:
    skill_md = skill_dir / "SKILL.md"
    raw_text = skill_md.read_text(encoding="utf-8", errors="replace")
    sha256 = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

    fm: dict[str, Any] = {}
    fm_err: str | None = None
    body = raw_text
    body_start_line = 1

    match = FRONTMATTER_RE.match(raw_text)
    if not match:
        fm_err = "Missing YAML frontmatter block delimited by '---'"
    else:
        raw_yaml = match.group(1)
        body = raw_text[match.end():]
        body_start_line = raw_text[: match.end()].count("\n") + 1
        if yaml is not None:
            try:
                loaded = yaml.safe_load(raw_yaml)
                if isinstance(loaded, dict):
                    fm = loaded
                else:
                    fm_err = "YAML frontmatter must parse to a mapping/dict"
            except Exception as exc:  # noqa: BLE001
                fm_err = f"Invalid YAML frontmatter: {exc}"
        else:
            fm, fm_err = _fallback_yaml_parse(raw_yaml)

    desc = str(fm.get("description", "") or "")
    body_lines = len(body.splitlines())

    # Extract explicit internal relative references and markdown links outside code blocks
    cleaned_body = strip_fenced_code(body)
    referenced_paths: list[tuple[str, int]] = []
    md_links: list[tuple[str, str | None, int]] = []

    for offset, line in enumerate(cleaned_body.splitlines()):
        lineno = body_start_line + offset
        line_refs: set[str] = set()
        for m in INLINE_REF_RE.finditer(line):
            cand = m.group(1).rstrip(".,;:)")
            if not cand.endswith("/") and "*" not in cand and "<" not in cand:
                line_refs.add(cand)
        for span in BACKTICK_SPAN_RE.finditer(line):
            inner = span.group(1)
            for m in CMD_REL_REF_RE.finditer(inner):
                cand = m.group(1).rstrip(".,;:)")
                if not cand.endswith("/") and "*" not in cand and "<" not in cand and not cand.startswith("evals/"):
                    line_refs.add(cand)
        for cand in sorted(line_refs):
            referenced_paths.append((cand, lineno))
        for m in MD_LINK_RE.finditer(line):
            target, anchor = m.group(1), m.group(2)
            if not target.startswith(("http://", "https://", "mailto:", "file://", "#")):
                md_links.append((target, anchor, lineno))

    return ParsedSkill(
        root=skill_dir,
        skill_md_path=skill_md,
        raw_text=raw_text,
        frontmatter=fm,
        frontmatter_error=fm_err,
        body=body,
        body_start_line=body_start_line,
        body_lines=body_lines,
        est_body_tokens=estimate_tokens(body),
        est_desc_tokens=estimate_tokens(desc),
        content_sha256=sha256,
        referenced_paths=referenced_paths,
        md_links=md_links,
    )


def discover_skill_dirs(repo_root: Path) -> list[Path]:
    """Find all directories containing SKILL.md, skipping hidden/cache dirs."""
    ignored = {".git", ".venv", "node_modules", "__pycache__", ".hub", ".curator_backups", ".locks", "quarantine"}
    found: list[Path] = []
    for path in sorted(repo_root.rglob("SKILL.md")):
        if any(part in ignored for part in path.relative_to(repo_root).parts):
            continue
        found.append(path.parent)
    return found
