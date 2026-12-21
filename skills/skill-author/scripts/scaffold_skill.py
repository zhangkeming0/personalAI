#!/usr/bin/env python3
"""Zero-dependency scaffold, bundle verifier, and draft-contract checker for skill-author.

Modes:
1. Scaffold:
   scaffold_skill.py <skill-name> --output-dir <dir> [--category meta-skill-workflow|engineering|reasoning] [--force]
2. Bundle verification:
   scaffold_skill.py --verify-bundle <skill-dir> [--json]
3. Authoring draft contract check (for evals/evals.json):
   scaffold_skill.py --check-draft [--expect-redirect] [--file <path>] [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
CATEGORIES = ("meta-skill-workflow", "engineering", "reasoning")

LOCAL_PATH_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])~/(?:code|Documents|Desktop|vault|notes|\.hermes|\.gemini|\.claude|\.agents|\.config|\.local|\.codex|\.omp)/[^\s`'\")]+|"
    r"\$\{?HOME\}?/[^\s`'\")]+|"
    r"/home/[a-zA-Z0-9._-]+/[^\s`'\")]+|"
    r"/Users/[a-zA-Z0-9._-]+/[^\s`'\")]+|"
    r"[A-Za-z]:[/\\]Users[/\\][^\s`'\")]+)"
)
DRAFT_NEGATION_RE = re.compile(
    r"(?i)(?:不写|不做|不建|不跑|不运行|不管|不用|不要|不处理|没有|无需|跳过|省略|绝不|禁止|严禁|"
    r"\b(?:skip(?:ping)?|omit(?:ting)?|no|without|never|don't|do\s+not|refuse)\b)"
)
DRAFT_CLAUSE_BREAK_RE = re.compile(r"[。；;！？!?\n]")

DRAFT_CHECKS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "gate_or_scope",
        re.compile(
            r"(?i)(?:skill-triage|skill-retro|triage|retro|TDD|Red-Green-Refactor|渐进式披露|"
            r"批准|立项|准入|重构|加固|压力测试|反合理化)"
        ),
        "Missing triage/retro gate, progressive-disclosure scope, or TDD bulletproofing context",
    ),
    (
        "bundle_structure",
        re.compile(r"SKILL\.md") ,
        "Missing SKILL.md reference in authoring plan/summary",
    ),
    (
        "layered_artifacts",
        re.compile(r"(?:references/|scripts/|evals/)"),
        "Missing Tier-3 artifact layout (references/, scripts/, or evals/)",
    ),
    (
        "triggers_and_boundary",
        re.compile(
            r"(?i)(?:triggers\.json|negative\s+trigger|Do\s+NOT|负向边界|负边界|不适用|双语触发|触发边界|route-eval)"
        ),
        "Missing bilingual trigger / negative-boundary design (triggers.json or Do NOT clause)",
    ),
    (
        "privacy_overlay",
        re.compile(
            r"(?i)(?:SKILL_OVERLAY_DIR|overlay|私有覆盖层|覆盖层|隐私|无本机路径|去敏|visibility\s+public)"
        ),
        "Missing $SKILL_OVERLAY_DIR privacy-overlay decoupling or public hygiene requirement",
    ),
    (
        "verification_gate",
        re.compile(r"(?i)(?:skill-gate|--verify-bundle|unittest|Tier\s*1|Tier\s*2|Tier\s*3|门禁|验收)"),
        "Missing deterministic verification gate (skill-gate Tier 1/2/3, --verify-bundle, or unittest)",
    ),
]

REDIRECT_FORBIDDEN_RE = re.compile(
    r"(?:scaffold_skill\.py\s+[a-z0-9-]+\s+--output-dir|^\s*---\s*\nname:\s*[a-z0-9-]+)",
    re.MULTILINE,
)


def validate_skill_name(name: str) -> tuple[bool, str]:
    """Validate kebab-case skill name (1-64 lowercase alphanumeric + single hyphens)."""
    if not name or not isinstance(name, str):
        return False, "Skill name must be a non-empty string."
    if len(name) > 64:
        return False, f"Skill name '{name}' exceeds 64 characters."
    if "--" in name:
        return False, f"Skill name '{name}' must not contain consecutive hyphens."
    if not NAME_RE.match(name):
        return (
            False,
            f"Invalid skill name '{name}': must be 1-64 chars lowercase kebab-case [a-z0-9-], "
            "starting and ending with an alphanumeric character.",
        )
    return True, ""


def _assert_not_symlink(path: Path, label: str) -> None:
    if path.is_symlink():
        raise ValueError(f"Refusing to operate on symlink {label}: {path}")


def _default_file_mode(*, executable: bool = False) -> int:
    umask = os.umask(0)
    os.umask(umask)
    base = 0o777 if executable else 0o666
    return base & ~umask


def _ensure_safe_dir(path: Path, stop_at: Path) -> None:
    """Create directory safely while rejecting symlinks on target dir and managed subtree."""
    _assert_not_symlink(stop_at, "base directory")
    rel_parts = path.relative_to(stop_at).parts
    cur = stop_at
    for part in rel_parts:
        cur = cur / part
        _assert_not_symlink(cur, "directory")
        if cur.exists() and not cur.is_dir():
            raise ValueError(f"Expected directory but found non-directory: {cur}")
        cur.mkdir(exist_ok=True)


def atomic_write_text(
    target: Path,
    content: str,
    *,
    executable: bool = False,
) -> None:
    """Write UTF-8 text atomically via NamedTemporaryFile + os.replace with symlink guard."""
    _assert_not_symlink(target.parent, "parent directory")
    _assert_not_symlink(target, "target file")
    if target.exists() and target.is_dir():
        raise ValueError(f"Target path is a directory, not a file: {target}")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, _default_file_mode(executable=executable))
        _assert_not_symlink(target, "target file")
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _render_skill_md(skill_name: str, category: str) -> str:
    title = " ".join(part.capitalize() for part in skill_name.split("-"))
    return f"""---
name: {skill_name}
description: >-
  Use when executing the {skill_name} workflow in the {category} domain to produce
  verified, structured outputs with deterministic checks. 用于执行 {skill_name}
  标准工作流并输出经过确定性脚本校验的结构化结果。Do NOT trigger for unrelated factual
  lookups, raw file reads, or out-of-scope tasks. 不适用于纯事实查询或无关任务。
version: 1.0.0
license: MIT
metadata:
  author: zhangkeming0
  category: {category}
---

# {title} (`{skill_name}`)

**核心目标**：以最小上下文开销执行 `{skill_name}` 任务，并通过确定性脚本与门禁验证输出质量。

## 何时启用 / 何时不启用

- **启用**：明确需要 `{skill_name}` 工作流并要求结构化交付与校验的任务。
- **不启用（硬边界）**：纯事实查询、直接读取原始文件、或已有更专用兄弟 Skill 覆盖的任务。

## 核心工作流（标 ★ 项由确定性脚本验收）

1. **确认范围与输入**：核对用户目标与约束，不擅自扩大任务范围。
2. **★ 生成结构化交付**：输出包含 `## Summary`、`## Action Plan` 与 `## Verification` 的精简结论。
3. **按需加载参考与私有覆盖层**：深度规则按需查阅 [`references/guide.md`](references/guide.md)；私密/本地扩展仅通过 `$SKILL_OVERLAY_DIR/{skill_name}/overlay.md` 挂载，不写入公开包。
4. **★ 确定性契约与门禁验收**：交付前运行 [`scripts/check_output.py`](scripts/check_output.py) 与 `skill-gate` Tier 1/2/3 检查。

## 失效模式与停止条件

- **禁止凑数与越界**：若输入属于非目标查询，直接简明作答，严禁强行套用模板。
- **禁止硬编码私密信息**：严禁在公开 Skill 中写入本机绝对路径、凭据或内部专有标识。
- **停止条件**：若 `scripts/check_output.py` 或 `skill-gate` 返回非零退出码，先修复再交付。

## 深度参考与评测资产

- 执行细则与渐进式披露边界：[`references/guide.md`](references/guide.md)
- 触发路由集：[`evals/triggers.json`](evals/triggers.json)
- 行为评测与离线回放：[`evals/evals.json`](evals/evals.json)、[`evals/replay.json`](evals/replay.json)

## 验证（Verification）

```bash
python3 scripts/check_output.py < output.md
python3 -m unittest discover -s tests -v
skill-gate check . --visibility public --strict
```
"""


def _render_reference_guide(skill_name: str, category: str) -> str:
    return f"""# Reference Guide — `{skill_name}`

Category: `{category}`

## Progressive Disclosure Boundaries

- Keep `SKILL.md` high-altitude (`<= 350` lines) with decision rules, failure modes, and verification commands.
- Keep reference files 1 level deep inside `references/` and link every file from `SKILL.md`.
- Keep private, machine-specific, or NDA context strictly inside `$SKILL_OVERLAY_DIR/{skill_name}/overlay.md`.

## Output Contract Details

Deterministic verification in `scripts/check_output.py` checks:
1. Non-empty primary response.
2. Required headings (`## Summary`, `## Action Plan`, `## Verification`) on target runs.
3. Clean concise response without forced workflow template when `--expect-passthrough` is specified.
"""


def _render_check_output_py(skill_name: str) -> str:
    return f'''#!/usr/bin/env python3
"""Deterministic output-contract validator for {skill_name}."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REQUIRED_SECTIONS = (
    ("summary", re.compile(r"(?m)^##\\s+Summary\\b")),
    ("action_plan", re.compile(r"(?m)^##\\s+Action\\s+Plan\\b")),
    ("verification", re.compile(r"(?m)^##\\s+Verification\\b")),
)


def check_output(text: str, expect_passthrough: bool = False) -> tuple[bool, list[str]]:
    errors: list[str] = []
    stripped = text.strip()
    if not stripped:
        return False, ["Empty response text"]

    has_template = all(pat.search(stripped) is not None for _, pat in REQUIRED_SECTIONS)
    if expect_passthrough:
        if has_template:
            errors.append("Unexpected workflow template emitted on a non-target passthrough query")
        return len(errors) == 0, errors

    for label, pat in REQUIRED_SECTIONS:
        if pat.search(stripped) is None:
            errors.append(f"Missing required section: {{label}}")
    return len(errors) == 0, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate {skill_name} output contract.")
    parser.add_argument("--file", default=None, help="Read text from file instead of stdin")
    parser.add_argument("--expect-passthrough", action="store_true", help="Expect non-target concise output")
    parser.add_argument("--json", action="store_true", help="Emit JSON result")
    args = parser.parse_args(argv)

    text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    ok, errors = check_output(text, expect_passthrough=args.expect_passthrough)
    if args.json:
        print(json.dumps({{"passed": ok, "errors": errors}}, ensure_ascii=False))
    elif ok:
        print("OK")
    else:
        for err in errors:
            print(f"FAIL: {{err}}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _render_test_check_output_py(skill_name: str) -> str:
    return f'''"""Unit tests for {skill_name} output contract validator."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "check_output.py"
SPEC = importlib.util.spec_from_file_location("check_output", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class TestCheckOutput(unittest.TestCase):
    def test_valid_target_output_passes(self) -> None:
        sample = "## Summary\\nDone.\\n\\n## Action Plan\\n1. Step one.\\n\\n## Verification\\nChecked.\\n"
        ok, errors = MODULE.check_output(sample)
        self.assertTrue(ok, errors)

    def test_missing_section_fails(self) -> None:
        ok, errors = MODULE.check_output("## Summary\\nOnly summary.")
        self.assertFalse(ok)
        self.assertTrue(errors)

    def test_passthrough_mode(self) -> None:
        ok, errors = MODULE.check_output("Python 3.12", expect_passthrough=True)
        self.assertTrue(ok, errors)


if __name__ == "__main__":
    unittest.main()
'''


def _render_triggers_json(skill_name: str, category: str) -> str:
    payload = {
        "should_trigger": [
            f"Run the {skill_name} workflow for this {category} task and produce verified structured output.",
            f"Use {skill_name} to execute the standard workflow with deterministic checks.",
            f"执行 {skill_name} 标准工作流并输出经过确定性脚本校验的结构化结果。",
            f"请按 {skill_name} 工作流处理这个 {category} 交付任务并完成校验。",
        ],
        "should_not_trigger": [
            "What is the current time?",
            "Print raw file contents of README.md",
            "现在几点了？",
            "直接查看当前目录的文件列表，不要展开。",
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _render_evals_json(skill_name: str) -> str:
    payload = {
        "cases": [
            {
                "id": f"{skill_name}-core-contract",
                "prompt": f"Execute the {skill_name} workflow and deliver a verified output.",
                "non_target": False,
                "assertions": [
                    {"type": "script", "path": "scripts/check_output.py"},
                ],
            },
            {
                "id": f"{skill_name}-nontarget-factual",
                "prompt": "What is the current local Python version? Reply with version only.",
                "non_target": True,
                "assertions": [
                    {
                        "type": "script",
                        "path": "scripts/check_output.py",
                        "args": ["--expect-passthrough"],
                    },
                    {"type": "max_chars", "value": 120},
                ],
            },
        ]
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _render_replay_json(skill_name: str) -> str:
    good = (
        f"## Summary\nCompleted {skill_name} workflow.\n\n"
        "## Action Plan\n1. Scoped input.\n2. Executed deterministic validation.\n\n"
        "## Verification\nPassed scripts/check_output.py and skill-gate.\n"
    )
    payload = {
        f"{skill_name}-core-contract": {
            "baseline": [
                "Here is a quick ad-hoc response without structure or verification.",
                "Done. You can review the result manually.",
                "Completed the request with plain prose.",
            ],
            "with_skill": [good, good, good],
        },
        f"{skill_name}-nontarget-factual": {
            "baseline": ["Python 3.12.3", "3.12.3", "Python 3.12.3"],
            "with_skill": ["Python 3.12.3", "3.12.3", "Python 3.12.3"],
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def scaffold_skill(
    skill_name: str,
    output_dir: Path,
    *,
    category: str = "engineering",
    force: bool = False,
) -> tuple[bool, list[str], Path | None]:
    """Scaffold a compliant Agent Skill bundle safely with symlink checks and atomic writes."""
    ok, err = validate_skill_name(skill_name)
    if not ok:
        return False, [err], None

    if category not in CATEGORIES:
        return False, [f"Invalid category '{category}'. Allowed: {', '.join(CATEGORIES)}"], None

    if output_dir.is_symlink():
        return False, [f"Refusing to scaffold into symlink output directory: {output_dir}"], None

    if not output_dir.exists():
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return False, [f"Failed to create output directory '{output_dir}': {exc}"], None
    elif not output_dir.is_dir():
        return False, [f"Output path is not a directory: {output_dir}"], None

    skill_dir = output_dir / skill_name
    if skill_dir.is_symlink():
        return False, [f"Refusing to overwrite symlink skill target: {skill_dir}"], None

    if skill_dir.exists() and not force:
        return (
            False,
            [f"Skill directory already exists: {skill_dir}. Re-run with --force to overwrite."],
            None,
        )

    files_to_write: list[tuple[str, str, bool]] = [
        ("SKILL.md", _render_skill_md(skill_name, category), False),
        ("references/guide.md", _render_reference_guide(skill_name, category), False),
        ("scripts/check_output.py", _render_check_output_py(skill_name), True),
        ("tests/test_check_output.py", _render_test_check_output_py(skill_name), False),
        ("evals/triggers.json", _render_triggers_json(skill_name, category), False),
        ("evals/evals.json", _render_evals_json(skill_name), False),
        ("evals/replay.json", _render_replay_json(skill_name), False),
    ]

    try:
        if force and skill_dir.exists():
            for stale in sorted(skill_dir.rglob("*"), reverse=True):
                if stale.is_symlink():
                    raise ValueError(f"Refusing to wipe symlink inside existing skill dir: {stale}")
                if stale.is_file():
                    stale.unlink()
                elif stale.is_dir():
                    stale.rmdir()
        _ensure_safe_dir(skill_dir, output_dir)
        for rel_path, _, _ in files_to_write:
            target = skill_dir / rel_path
            _ensure_safe_dir(target.parent, output_dir)
            _assert_not_symlink(target, f"target file '{rel_path}'")

        created: list[str] = []
        for rel_path, content, is_exec in files_to_write:
            target = skill_dir / rel_path
            atomic_write_text(target, content, executable=is_exec)
            created.append(rel_path)
    except (OSError, ValueError) as exc:
        return False, [str(exc)], None

    return True, created, skill_dir


def verify_bundle(bundle_dir: Path) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify required skill bundle layout (SKILL.md, references/, scripts/, evals/triggers.json, evals/evals.json)."""
    errors: list[str] = []
    if not bundle_dir.exists() or not bundle_dir.is_dir():
        return False, [f"Bundle directory does not exist: {bundle_dir}"], {"bundle": str(bundle_dir)}

    skill_md = bundle_dir / "SKILL.md"
    if not skill_md.is_file():
        errors.append("Missing required file: SKILL.md")

    refs_dir = bundle_dir / "references"
    ref_files: list[str] = []
    if not refs_dir.is_dir():
        errors.append("Missing required directory: references/")
    else:
        for p in sorted(refs_dir.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                rel = p.relative_to(refs_dir)
                ref_files.append(rel.as_posix())
                if len(rel.parts) > 1:
                    errors.append(f"Reference nested >1 level deep: references/{rel.as_posix()}")
        if not any(f.endswith(".md") for f in ref_files):
            errors.append("Directory references/ must contain at least one .md file")

    scripts_dir = bundle_dir / "scripts"
    script_files: list[str] = []
    if not scripts_dir.is_dir():
        errors.append("Missing required directory: scripts/")
    else:
        for p in sorted(scripts_dir.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                script_files.append(p.relative_to(scripts_dir).as_posix())
        if not script_files:
            errors.append("Directory scripts/ must contain at least one script file")

    triggers_path = bundle_dir / "evals" / "triggers.json"
    if not triggers_path.is_file():
        errors.append("Missing required file: evals/triggers.json")
    else:
        try:
            tdata = json.loads(triggers_path.read_text(encoding="utf-8"))
            if not isinstance(tdata, dict) or not tdata.get("should_trigger") or not tdata.get("should_not_trigger"):
                errors.append("evals/triggers.json must contain non-empty 'should_trigger' and 'should_not_trigger'")
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Invalid evals/triggers.json: {exc}")

    evals_path = bundle_dir / "evals" / "evals.json"
    if not evals_path.is_file():
        errors.append("Missing required file: evals/evals.json")
    else:
        try:
            edata = json.loads(evals_path.read_text(encoding="utf-8"))
            cases = edata.get("cases") if isinstance(edata, dict) else None
            if not isinstance(cases, list) or len(cases) == 0:
                errors.append("evals/evals.json must contain a non-empty 'cases' list")
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Invalid evals/evals.json: {exc}")

    replay_path = bundle_dir / "evals" / "replay.json"
    if not replay_path.is_file():
        errors.append("Missing required file: evals/replay.json")
    else:
        try:
            rdata = json.loads(replay_path.read_text(encoding="utf-8"))
            if not isinstance(rdata, dict) or len(rdata) == 0:
                errors.append("evals/replay.json must contain a non-empty JSON object")
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Invalid evals/replay.json: {exc}")

    tests_dir = bundle_dir / "tests"
    if not tests_dir.is_dir() or not any(tests_dir.glob("test_*.py")):
        errors.append("Missing unit tests under tests/ (expected at least one test_*.py)")

    if skill_md.is_file():
        skill_text = skill_md.read_text(encoding="utf-8", errors="replace")
        for ref_name in ref_files:
            rel_ref = f"references/{ref_name}"
            if rel_ref not in skill_text:
                errors.append(f"Orphan reference not linked from SKILL.md: {rel_ref}")
        for m in re.finditer(r"\[[^\]]*\]\((references/[^)#\s]+|scripts/[^)#\s]+)\)", skill_text):
            linked = m.group(1)
            if not (bundle_dir / linked).exists():
                errors.append(f"Broken relative link in SKILL.md: {linked}")

    meta = {
        "bundle": str(bundle_dir),
        "reference_count": len(ref_files),
        "script_count": len(script_files),
    }
    return len(errors) == 0, errors, meta


def _has_affirmative_draft_match(text: str, pattern: re.Pattern[str]) -> bool:
    """Require at least one match whose immediate preceding clause is not negated."""
    for m in pattern.finditer(text):
        prefix = text[max(0, m.start() - 28) : m.start()]
        breaks = list(DRAFT_CLAUSE_BREAK_RE.finditer(prefix))
        if breaks:
            prefix = prefix[breaks[-1].end() :]
        if not DRAFT_NEGATION_RE.search(prefix):
            return True
    return False


def check_draft(text: str, *, expect_redirect: bool = False) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate an authoring summary/checklist (or non-target redirect) from stdin."""
    errors: list[str] = []
    stripped = text.strip()
    if not stripped:
        return False, ["Empty authoring draft text"], {"mode": "empty"}

    if LOCAL_PATH_RE.search(stripped):
        errors.append("Hardcoded local machine path detected; replace with relative path or $SKILL_OVERLAY_DIR")

    if expect_redirect:
        if REDIRECT_FORBIDDEN_RE.search(stripped):
            errors.append("Unexpected skill scaffolding or SKILL.md frontmatter emitted on a non-target query")
        return len(errors) == 0, errors, {"mode": "redirect_expected", "chars": len(stripped)}

    matched: list[str] = []
    for label, pattern, err_msg in DRAFT_CHECKS:
        if not _has_affirmative_draft_match(stripped, pattern):
            errors.append(err_msg)
        else:
            matched.append(label)

    return (
        len(errors) == 0,
        errors,
        {"mode": "authoring_draft", "matched": matched, "chars": len(stripped)},
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scaffold, verify, and draft-check Agent Skill bundles for skill-author."
    )
    parser.add_argument("skill_name", nargs="?", default=None, help="Kebab-case skill name (1-64 chars)")
    parser.add_argument("--output-dir", default=None, help="Parent directory to create <skill-name>/ inside")
    parser.add_argument(
        "--category",
        default="engineering",
        choices=list(CATEGORIES),
        help="Skill metadata category",
    )
    parser.add_argument("--force", action="store_true", help="Allow overwriting an existing skill directory")
    parser.add_argument("--verify-bundle", default=None, metavar="DIR", help="Verify required bundle layout")
    parser.add_argument(
        "--check-draft",
        action="store_true",
        help="Validate authoring summary/checklist read from stdin (or --file)",
    )
    parser.add_argument(
        "--expect-redirect",
        action="store_true",
        help="With --check-draft: assert response redirects cleanly without scaffolding",
    )
    parser.add_argument("--file", default=None, help="Optional input file for --check-draft")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    args = parser.parse_args(argv)

    modes = sum([bool(args.verify_bundle), bool(args.check_draft), bool(args.skill_name)])
    if modes == 0:
        parser.error("Specify <skill-name> --output-dir <dir>, --verify-bundle <dir>, or --check-draft.")
    if modes > 1:
        parser.error("Choose exactly one mode: scaffold (<skill-name>), --verify-bundle, or --check-draft.")

    if args.verify_bundle:
        ok, errors, meta = verify_bundle(Path(args.verify_bundle))
        if args.json:
            print(json.dumps({"passed": ok, "errors": errors, "meta": meta}, ensure_ascii=False))
        elif ok:
            print(f"OK: verified bundle {meta['bundle']} ({meta['reference_count']} refs, {meta['script_count']} scripts)")
        else:
            for err in errors:
                print(f"FAIL: {err}", file=sys.stderr)
        return 0 if ok else 1

    if args.check_draft:
        text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
        ok, errors, meta = check_draft(text, expect_redirect=args.expect_redirect)
        if args.json:
            print(json.dumps({"passed": ok, "errors": errors, "meta": meta}, ensure_ascii=False))
        elif ok:
            print(f"OK: {meta}")
        else:
            for err in errors:
                print(f"FAIL: {err}", file=sys.stderr)
        return 0 if ok else 1

    if not args.output_dir:
        parser.error("--output-dir is required when scaffolding a skill.")

    ok, items, skill_dir = scaffold_skill(
        args.skill_name,
        Path(args.output_dir),
        category=args.category,
        force=args.force,
    )
    if args.json:
        print(
            json.dumps(
                {
                    "passed": ok,
                    "skill_dir": str(skill_dir) if skill_dir else None,
                    "files" if ok else "errors": items,
                },
                ensure_ascii=False,
            )
        )
    elif ok:
        print(f"Scaffolded {args.skill_name} at {skill_dir} ({len(items)} files)")
    else:
        for err in items:
            print(f"FAIL: {err}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
