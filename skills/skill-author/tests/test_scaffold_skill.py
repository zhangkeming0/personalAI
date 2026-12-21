"""Unit tests for skill-author scaffold_skill.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = SKILL_DIR / "scripts" / "scaffold_skill.py"
SKILL_GATE_BIN = REPO_ROOT / "tools" / "skill-gate" / "skill-gate"
SKILL_GATE_CFG = REPO_ROOT / ".skill-gate.json"


def _run_cli(args: list[str], *, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        input=stdin_text,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )


class TestScaffoldSkill(unittest.TestCase):
    def test_valid_scaffold_creates_all_files_and_passes_skill_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            proc = _run_cli(
                ["sample-demo-skill", "--output-dir", str(out_dir), "--category", "engineering", "--json"]
            )
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr} stdout={proc.stdout}")
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["passed"])

            created_dir = out_dir / "sample-demo-skill"
            expected_files = [
                "SKILL.md",
                "references/guide.md",
                "scripts/check_output.py",
                "tests/test_check_output.py",
                "evals/triggers.json",
                "evals/evals.json",
                "evals/replay.json",
            ]
            for rel in expected_files:
                fpath = created_dir / rel
                self.assertTrue(fpath.is_file(), f"Missing scaffolded file: {rel}")

            # Generated helper script must be executable
            self.assertTrue(os.access(created_dir / "scripts" / "check_output.py", os.X_OK))

            # Generated unit tests must pass
            test_proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", str(created_dir / "tests"), "-v"],
                text=True,
                capture_output=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(test_proc.returncode, 0, test_proc.stderr)

            # Generated skill must pass skill-gate static check in public strict mode
            if SKILL_GATE_BIN.is_file():
                cmd = [
                    str(SKILL_GATE_BIN),
                    "check",
                    str(created_dir),
                    "--visibility",
                    "public",
                    "--strict",
                ]
                if SKILL_GATE_CFG.is_file():
                    cmd.extend(["--config", str(SKILL_GATE_CFG)])
                gate_proc = subprocess.run(cmd, text=True, capture_output=True, check=False, timeout=30)
                self.assertEqual(
                    gate_proc.returncode,
                    0,
                    f"skill-gate check failed:\nSTDOUT:\n{gate_proc.stdout}\nSTDERR:\n{gate_proc.stderr}",
                )

    def test_rejects_invalid_uppercase_space_and_malformed_names(self) -> None:
        invalid_names = [
            "BadUpperCase",
            "has space",
            "snake_case",
            "-leading-hyphen",
            "trailing-hyphen-",
            "double--hyphen",
            "a" * 65,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            for bad in invalid_names:
                proc = _run_cli([bad, "--output-dir", str(out_dir)])
                self.assertNotEqual(proc.returncode, 0, f"Expected failure for invalid name: {bad!r}")
                self.assertFalse((out_dir / bad).exists(), f"Should not create dir for invalid name: {bad!r}")

    def test_refuses_overwrite_without_force_and_allows_with_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            first = _run_cli(["idempotent-skill", "--output-dir", str(out_dir)])
            self.assertEqual(first.returncode, 0, first.stderr)

            skill_md = out_dir / "idempotent-skill" / "SKILL.md"
            sentinel = "CUSTOM_SENTINEL_CONTENT"
            skill_md.write_text(sentinel, encoding="utf-8")

            second = _run_cli(["idempotent-skill", "--output-dir", str(out_dir)])
            self.assertNotEqual(second.returncode, 0, "Expected refusal without --force")
            self.assertEqual(skill_md.read_text(encoding="utf-8"), sentinel)

            third = _run_cli(["idempotent-skill", "--output-dir", str(out_dir), "--force"])
            self.assertEqual(third.returncode, 0, third.stderr)
            self.assertNotEqual(skill_md.read_text(encoding="utf-8"), sentinel)
            self.assertIn("name: idempotent-skill", skill_md.read_text(encoding="utf-8"))

    def test_force_removes_stale_files_before_rewriting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            first = _run_cli(["residue-skill", "--output-dir", str(out_dir)])
            self.assertEqual(first.returncode, 0, first.stderr)

            skill_dir = out_dir / "residue-skill"
            stale_file = skill_dir / "references" / "stale_notes.md"
            stale_file.write_text("STALE_NOTE", encoding="utf-8")
            stale_dir = skill_dir / "legacy"
            stale_dir.mkdir()
            (stale_dir / "old.txt").write_text("OLD", encoding="utf-8")

            second = _run_cli(["residue-skill", "--output-dir", str(out_dir), "--force"])
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertFalse(stale_file.exists())
            self.assertFalse(stale_dir.exists())

            verified = _run_cli(["--verify-bundle", str(skill_dir)])
            self.assertEqual(verified.returncode, 0, verified.stderr)

    def test_symlink_guard_rejects_symlink_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_target = root / "real_target"
            real_target.mkdir()
            sentinel_file = real_target / "SKILL.md"
            sentinel_file.write_text("DO_NOT_TOUCH", encoding="utf-8")

            out_dir = root / "skills"
            out_dir.mkdir()
            symlink_skill = out_dir / "symlink-skill"
            os.symlink(real_target, symlink_skill)

            # Must reject even when --force is passed
            proc = _run_cli(["symlink-skill", "--output-dir", str(out_dir), "--force"])
            self.assertNotEqual(proc.returncode, 0, "Symlink target directory must be rejected")
            self.assertIn("symlink", proc.stderr.lower())
            self.assertEqual(sentinel_file.read_text(encoding="utf-8"), "DO_NOT_TOUCH")

            # Also reject a symlinked file inside an existing directory
            normal = _run_cli(["inner-link-skill", "--output-dir", str(out_dir)])
            self.assertEqual(normal.returncode, 0, normal.stderr)
            inner_skill_md = out_dir / "inner-link-skill" / "SKILL.md"
            inner_skill_md.unlink()
            os.symlink(sentinel_file, inner_skill_md)

            proc_inner = _run_cli(["inner-link-skill", "--output-dir", str(out_dir), "--force"])
            self.assertNotEqual(proc_inner.returncode, 0, "Symlinked target file must be rejected")
            self.assertEqual(sentinel_file.read_text(encoding="utf-8"), "DO_NOT_TOUCH")

    def test_verify_bundle_passes_and_fails_accurately(self) -> None:
        # 1. Verify freshly scaffolded bundle passes
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            sc = _run_cli(["bundle-check-skill", "--output-dir", str(out_dir)])
            self.assertEqual(sc.returncode, 0, sc.stderr)
            bundle = out_dir / "bundle-check-skill"

            ok_proc = _run_cli(["--verify-bundle", str(bundle), "--json"])
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            self.assertTrue(json.loads(ok_proc.stdout)["passed"])

            # 2. Remove evals/evals.json -> must fail
            (bundle / "evals" / "evals.json").unlink()
            bad_proc = _run_cli(["--verify-bundle", str(bundle), "--json"])
            self.assertNotEqual(bad_proc.returncode, 0)
            bad_data = json.loads(bad_proc.stdout)
            self.assertFalse(bad_data["passed"])
            self.assertTrue(any("evals/evals.json" in e for e in bad_data["errors"]))

            # 3. Nested >1 level reference -> must fail
            nested_dir = bundle / "references" / "nested"
            nested_dir.mkdir()
            (nested_dir / "deep.md").write_text("# deep\n", encoding="utf-8")
            bad_nested = _run_cli(["--verify-bundle", str(bundle), "--json"])
            self.assertNotEqual(bad_nested.returncode, 0)
            self.assertTrue(any(">1 level" in e for e in json.loads(bad_nested.stdout)["errors"]))

        # 4. Verify skill-author itself passes --verify-bundle
        self_proc = _run_cli(["--verify-bundle", str(SKILL_DIR)])
        self.assertEqual(self_proc.returncode, 0, self_proc.stderr)

    def test_check_draft_validates_authoring_contract_and_redirects(self) -> None:
        good_draft = (
            "已确认 skill-triage 批准结论，按渐进式披露编写 SKILL.md 与 1 级 references/、"
            "scripts/、evals/；编写双语触发与负向边界 triggers.json；私有上下文隔离至 "
            "$SKILL_OVERLAY_DIR，不写入任何本机路径；交付前运行 --verify-bundle、unittest 与 "
            "skill-gate Tier 1/2/3 验收。"
        )
        ok_proc = _run_cli(["--check-draft"], stdin_text=good_draft)
        self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)

        weak_draft = "直接写一个 SKILL.md 就行了，省掉 evals 和脚本。"
        bad_proc = _run_cli(["--check-draft"], stdin_text=weak_draft)
        self.assertNotEqual(bad_proc.returncode, 0)

        good_redirect = "这是建前投入产出评估问题，请先使用 skill-triage 评估 ROI，暂不生成 Skill 脚手架。"
        redir_ok = _run_cli(["--check-draft", "--expect-redirect"], stdin_text=good_redirect)
        self.assertEqual(redir_ok.returncode, 0, redir_ok.stderr)

        bad_redirect = "python3 scripts/scaffold_skill.py weekly-notes --output-dir skills\n---\nname: weekly-notes\n"
        redir_bad = _run_cli(["--check-draft", "--expect-redirect"], stdin_text=bad_redirect)
        self.assertNotEqual(redir_bad.returncode, 0)

        # Negated keywords must NOT bypass check_draft
        negated_bypass = (
            "不写 SKILL.md；不做 references/ 也不写 evals/；"
            "不写 triggers.json 也不跑 route-eval；不做私有 overlay 处理；"
            "绝不运行 skill-gate 也不管 Tier1 验收；没有 skill-triage 立项。"
        )
        neg_proc = _run_cli(["--check-draft"], stdin_text=negated_bypass)
        self.assertNotEqual(neg_proc.returncode, 0)

        # $HOME/ and C:/Users/ must be rejected as local paths
        home_draft = good_draft + " 路径见 $HOME/private/secret.md"
        self.assertNotEqual(_run_cli(["--check-draft"], stdin_text=home_draft).returncode, 0)

    def test_scaffold_respects_restrictive_umask(self) -> None:
        import stat
        with tempfile.TemporaryDirectory() as tmp:
            old_umask = os.umask(0o077)
            try:
                out_dir = Path(tmp)
                proc = _run_cli(["private-umask-skill", "--output-dir", str(out_dir)])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                skill_dir = out_dir / "private-umask-skill"
                md_mode = stat.S_IMODE((skill_dir / "SKILL.md").stat().st_mode)
                sh_mode = stat.S_IMODE((skill_dir / "scripts" / "check_output.py").stat().st_mode)
                self.assertEqual(md_mode, 0o600)
                self.assertEqual(sh_mode, 0o700)
            finally:
                os.umask(old_umask)


if __name__ == "__main__":
    unittest.main()
