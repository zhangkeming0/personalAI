#!/usr/bin/env python3
"""Unit tests for skill-triage deterministic scorer and 8-field report validator."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "triage_score.py"
sys.path.insert(0, str(SCRIPT_PATH.parent))

import triage_score  # noqa: E402


VALID_DECISION_REPORT = """# Skill 建设决策报告：SQL 迁移安全评审

**结论**：`Build`
**总分**：20 / 25

## 1. 需求描述
10 人研发团队每周进行 8 次数据库变更评审，需检查锁表与回滚风险。

## 2. 建设必要性
不带规范时模型在 4/5 案例里漏检在线 DDL 锁表与回滚脚本。

## 3. 替代方案
短提示词无法覆盖多数据库差异，Tool/MCP 仅能执行 lint 无法替代评审方法。

## 4. 价值评估
高频且团队共用，每次避免线上回滚收益远高于维护成本。

## 5. 建设优先级
高

## 6. MVP 方案
仅覆盖 MySQL/PostgreSQL 在线 DDL 锁表与回滚检查两项核心规则。

## 7. 验证方案
准备 10 条历史真实迁移脚本验证漏报率下降 >= 40%。

## 8. 停止标准
若真实评审漏检改善不足 15% 或月调用低于 3 次则停止维护。
"""


class TestTriageScore(unittest.TestCase):
    def test_build_verdict_high_score(self) -> None:
        res = triage_score.score_triage(
            freq=4,
            stability=4,
            gap=4,
            cost=4,
            audience=3,
            gap_evidence="无指令时 4/5 真实迁移漏检锁表风险与回滚脚本",
        )
        self.assertEqual(res.total_score, 19)
        self.assertEqual(res.effective_gap, 4)
        self.assertFalse(res.gap_capped)
        self.assertEqual(res.base_verdict, "Build")
        self.assertEqual(res.verdict, "Build")
        self.assertEqual(res.priority, "高")
        self.assertFalse(res.requires_trial)

    def test_prototype_verdict_mid_score(self) -> None:
        res = triage_score.score_triage(
            freq=3,
            stability=3,
            gap=4,
            cost=3,
            audience=2,
            gap_evidence="3/5 案例漏写破坏性变更说明",
        )
        self.assertEqual(res.total_score, 15)
        self.assertEqual(res.verdict, "Prototype")
        self.assertEqual(res.priority, "中")
        self.assertTrue(res.requires_trial)
        self.assertTrue(any("3-5" in step for step in res.next_steps))

    def test_reject_verdict_low_score(self) -> None:
        res = triage_score.score_triage(
            freq=2,
            stability=2,
            gap=2,
            cost=3,
            audience=2,
        )
        self.assertEqual(res.total_score, 11)
        self.assertEqual(res.verdict, "Reject")
        self.assertEqual(res.priority, "低")
        self.assertFalse(res.gap_capped)
        self.assertIsNotNone(res.recommended_alternative)

    def test_missing_gap_evidence_hard_caps_at_two(self) -> None:
        res = triage_score.score_triage(
            freq=4,
            stability=4,
            gap=5,
            cost=4,
            audience=3,
            gap_evidence="   ",
        )
        self.assertEqual(res.raw_gap, 5)
        self.assertEqual(res.effective_gap, 2)
        self.assertTrue(res.gap_capped)
        # 4 + 4 + 2 + 4 + 3 = 17 -> drops from Build (20) to Prototype (17)
        self.assertEqual(res.total_score, 17)
        self.assertEqual(res.verdict, "Prototype")
        self.assertTrue(res.requires_trial)

    def test_veto_signal_downgrades(self) -> None:
        # Non-skill veto downgrades Build -> Use Non-Skill
        res_mcp = triage_score.score_triage(
            freq=5,
            stability=4,
            gap=4,
            cost=4,
            audience=4,
            gap_evidence="模型无法直接读取生产监控接口",
            vetoes=["external_connector"],
        )
        self.assertEqual(res_mcp.base_verdict, "Build")
        self.assertEqual(res_mcp.verdict, "Use Non-Skill")
        self.assertIn("Tool / MCP", res_mcp.recommended_alternative or "")

        # Single non-replacement veto downgrades Build -> Prototype
        res_single = triage_score.score_triage(
            freq=4,
            stability=4,
            gap=4,
            cost=4,
            audience=4,
            gap_evidence="偶尔格式不统一",
            vetoes=["generic_knowledge"],
        )
        self.assertEqual(res_single.verdict, "Prototype")

        # Multiple vetoes downgrade Build -> Reject
        res_multi = triage_score.score_triage(
            freq=4,
            stability=4,
            gap=4,
            cost=4,
            audience=4,
            gap_evidence="偶尔格式不统一",
            vetoes=["generic_knowledge", "high_variance"],
        )
        self.assertEqual(res_multi.verdict, "Reject")

        # Single veto on Prototype -> Reject
        res_proto_veto = triage_score.score_triage(
            freq=3,
            stability=3,
            gap=3,
            cost=3,
            audience=3,
            gap_evidence="结构偶发漂移",
            vetoes=["high_variance"],
        )
        self.assertEqual(res_proto_veto.verdict, "Reject")

    def test_existing_match_triggers_patch_existing(self) -> None:
        res = triage_score.score_triage(
            freq=4,
            stability=4,
            gap=4,
            cost=4,
            audience=3,
            gap_evidence="现有评审漏了回滚检查项",
            existing_match="prompt-backfill",
        )
        self.assertEqual(res.verdict, "Patch Existing")
        self.assertEqual(res.existing_match, "prompt-backfill")

        # Low score (<=12 Reject zone) must stay Reject even with --existing-match
        low_match = triage_score.score_triage(
            freq=1,
            stability=1,
            gap=1,
            cost=1,
            audience=1,
            gap_evidence="有证据",
            existing_match="prompt-backfill",
        )
        self.assertEqual(low_match.total_score, 5)
        self.assertEqual(low_match.verdict, "Reject")

    def test_check_report_valid_and_invalid(self) -> None:
        ok, errors, meta = triage_score.check_decision_report(VALID_DECISION_REPORT)
        self.assertTrue(ok, f"Unexpected errors: {errors}")
        self.assertEqual(meta["verdict"], "Build")
        self.assertEqual(meta["matched_section_count"], 8)

        # Missing section fails
        missing_stop = VALID_DECISION_REPORT.replace("## 8. 停止标准", "## 8. 备注")
        ok2, errors2, _ = triage_score.check_decision_report(missing_stop)
        self.assertFalse(ok2)
        self.assertTrue(any("停止标准" in e for e in errors2))

        # Missing verdict fails
        no_verdict = VALID_DECISION_REPORT.replace("`Build`", "值得做")
        ok3, errors3, _ = triage_score.check_decision_report(no_verdict)
        self.assertFalse(ok3)
        self.assertTrue(any("verdict" in e.lower() for e in errors3))

        # Prematurely drafted SKILL.md frontmatter fails (including reversed key order & quotes)
        with_draft = (
            VALID_DECISION_REPORT
            + "\n---\ndescription: \"review sql migrations\"\nname: 'sql-review'\n---\n"
        )
        ok4, errors4, meta4 = triage_score.check_decision_report(with_draft)
        self.assertFalse(ok4)
        self.assertTrue(meta4["has_drafted_skill"])
        self.assertTrue(any("SKILL.md" in e for e in errors4))

        # Conflicting verdicts on conclusion line or score/verdict mismatch must fail
        conflicting = VALID_DECISION_REPORT.replace("**结论**：`Build`", "**结论**：先写 Build，最终其实是 Reject")
        ok5, _, _ = triage_score.check_decision_report(conflicting)
        self.assertFalse(ok5)

        score_mismatch = VALID_DECISION_REPORT.replace("**总分**：20 / 25", "**总分**：8 / 25")
        ok6, _, _ = triage_score.check_decision_report(score_mismatch)
        self.assertFalse(ok6)

    def test_check_report_recomputes_five_dimensions(self) -> None:
        consistent = (
            VALID_DECISION_REPORT
            .replace("**总分**：20 / 25", "**总分**：20 / 25")
            .replace("## 2. 建设必要性", (
                "## 五维得分与否决信号\n\n"
                "| 维度 | 得分 (1-5) | 评分依据 |\n"
                "| :--- | :---: | :--- |\n"
                "| 使用频率 | 4 | 每周 2 次 |\n"
                "| 流程稳定性 | 4 | 规则清晰 |\n"
                "| 默认表现差距 | 4 | 漏检锁表 |\n"
                "| 出错代价 | 4 | 线上回滚 |\n"
                "| 受益人数 | 4 | 8 人团队 |\n\n"
                "## 2. 建设必要性"
            ))
        )
        ok, errors, _ = triage_score.check_decision_report(consistent)
        self.assertTrue(ok, errors)

        inflated = consistent.replace("**总分**：20 / 25", "**总分**：25 / 25")
        ok_inflated, errors_inflated, _ = triage_score.check_decision_report(inflated)
        self.assertFalse(ok_inflated)
        self.assertTrue(any("five-dimension" in e for e in errors_inflated))

        missing_total = consistent.replace("**总分**：20 / 25\n", "")
        ok_missing, errors_missing, _ = triage_score.check_decision_report(missing_total)
        self.assertFalse(ok_missing)
        self.assertTrue(any("no '总分" in e for e in errors_missing))

    def test_check_report_non_target_mode(self) -> None:
        ok, errors, _ = triage_score.check_decision_report(
            "main", expect_no_report=True
        )
        self.assertTrue(ok, f"Unexpected errors: {errors}")

        ok_bad, _, _ = triage_score.check_decision_report(
            VALID_DECISION_REPORT, expect_no_report=True
        )
        self.assertFalse(ok_bad)

    def test_cli_json_and_check_report_stdin(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_PATH),
                "--freq",
                "4",
                "--stability",
                "4",
                "--gap",
                "5",
                "--cost",
                "4",
                "--audience",
                "3",
                "--existing-match",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["gap_capped"])
        self.assertEqual(payload["effective_gap"], 2)
        self.assertEqual(payload["verdict"], "Patch Existing")

        proc_check = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--check-report", "--json"],
            input=VALID_DECISION_REPORT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_check.returncode, 0, proc_check.stderr)
        check_payload = json.loads(proc_check.stdout)
        self.assertTrue(check_payload["passed"])


if __name__ == "__main__":
    unittest.main()
