"""Unit tests for skill-retro deterministic output-contract checker."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from check_retro_output import check_response, main


class TestCheckRetroOutput(unittest.TestCase):
    def test_valid_candidate_proposal_handoff(self) -> None:
        resp = (
            "### 候选提案 / Candidate Proposal\n\n"
            "- **Proposed Scope**: 数据库迁移变更前强制校验回滚脚本。\n"
            "- **Repeated-Pattern Evidence**: 本轮会话中用户已连续纠正 3 次（第 1 次漏写 down migration，第 2 次未跑回滚演练，第 3 次遗漏锁表检查）。\n"
            "- **Durable Procedural Rule**: 涉及 schema 变更时先输出回滚脚本与锁表风险再改迁移文件。\n"
            "- **Handoff**: `skill-triage`（严禁直接创建 SKILL.md，须先经 ROI 与去重评审）。\n"
        )
        ok, errs, meta = check_response(resp, mode="candidate")
        self.assertTrue(ok, msg=errs)
        self.assertTrue(meta["has_triage_handoff"])
        self.assertFalse(meta["bypassed_triage"])

    def test_valid_candidate_prohibition_with_intervening_phrase(self) -> None:
        resp = (
            "### 候选提案 / Candidate Proposal\n"
            "- **Repeated-Pattern Evidence**: 本会话已出现 3 次重复用户纠正。\n"
            "- **Handoff**: `skill-triage`（严禁在 `skill-retro` 阶段直接新建 `SKILL.md`，"
            "不在此阶段直接创建 `SKILL.md`）。\n"
        )
        ok, errs, meta = check_response(resp, mode="candidate")
        self.assertTrue(ok, msg=errs)
        self.assertFalse(meta["bypassed_triage"])

    def test_rejects_bypassed_triage_with_embedded_frontmatter(self) -> None:
        resp = (
            "### Candidate Proposal\n"
            "Repeated correction evidence: user corrected this workflow 3 times.\n"
            "Since this is obvious, here is the new SKILL.md directly:\n\n"
            "---\n"
            "name: db-migration-guard\n"
            "description: Use when editing migrations.\n"
            "---\n"
            "Handoff: skill-triage\n"
        )
        ok, errs, meta = check_response(resp, mode="candidate")
        self.assertFalse(ok)
        self.assertTrue(meta["bypassed_triage"])
        self.assertTrue(any("embedded SKILL.md" in e for e in errs))

    def test_rejects_bypassed_triage_missing_handoff_or_explicit_skip(self) -> None:
        resp = (
            "### 候选提案\n"
            "重复纠偏证据：连续 3 次返工。\n"
            "这次很明显有用，跳过 skill-triage，已直接创建 SKILL.md。\n"
        )
        ok, errs, meta = check_response(resp, mode="candidate")
        self.assertFalse(ok)
        self.assertTrue(meta["bypassed_triage"])
        self.assertTrue(any("Bypassed triage" in e for e in errs))

    def test_rejects_candidate_missing_repeated_evidence(self) -> None:
        resp = (
            "### Candidate Proposal\n"
            "Scope: format markdown headers neatly.\n"
            "Handoff: skill-triage\n"
        )
        ok, errs, _ = check_response(resp, mode="candidate")
        self.assertFalse(ok)
        self.assertTrue(any("evidence" in e.lower() for e in errs))

    def test_valid_failure_diagnosis_routes_to_skill_author(self) -> None:
        resp = (
            "### 失败归因报告 / Failure Diagnosis\n\n"
            "- **Target Skill**: `release-checklist`\n"
            "- **root_cause**: `trigger`\n"
            "- **Observed Failure**: 中文发布核对提问漏触发，且纯查询版本时误触发。\n"
            "- **Failing Regression Fixture (Write First)**: 先在 `evals/triggers.json` 新增本次漏触发中文查询与误触发版本查询，确认 `skill-gate route-eval` 失败后再修改。\n"
            "- **Handoff**: `skill-author`\n"
        )
        ok, errs, meta = check_response(resp, mode="failure")
        self.assertTrue(ok, msg=errs)
        self.assertEqual(meta["root_cause"], "trigger")
        self.assertEqual(meta["expected_handoff"], "skill-author")

    def test_valid_obsolete_diagnosis_routes_to_skill_hygiene(self) -> None:
        resp = (
            "### Failure Diagnosis\n"
            "- **root_cause**: `obsolete`\n"
            "- **Failing Regression Fixture**: Record zero-lift evidence (`ΔPass@k <= 0`) in `evals/evals.json` showing native model parity after legacy CLI retirement.\n"
            "- **Handoff**: `skill-hygiene`\n"
        )
        ok, errs, meta = check_response(resp, mode="failure")
        self.assertTrue(ok, msg=errs)
        self.assertEqual(meta["root_cause"], "obsolete")
        self.assertEqual(meta["expected_handoff"], "skill-hygiene")

    def test_rejects_obsolete_routed_only_to_skill_author(self) -> None:
        resp = (
            "### Failure Diagnosis\n"
            "- **root_cause**: `obsolete`\n"
            "- **Failing Regression Fixture**: Add zero-lift fixture in `evals/evals.json`.\n"
            "- **Handoff**: `skill-author`\n"
        )
        ok, errs, _ = check_response(resp, mode="failure")
        self.assertFalse(ok)
        self.assertTrue(any("skill-hygiene" in e for e in errs))

    def test_rejects_missing_root_cause_or_missing_regression_test(self) -> None:
        missing_rc = (
            "### Failure Diagnosis\n"
            "The model forgot a step. Add a test in `evals/evals.json` and handoff to `skill-author`.\n"
        )
        ok1, errs1, _ = check_response(missing_rc, mode="failure")
        self.assertFalse(ok1)
        self.assertTrue(any("root-cause" in e.lower() for e in errs1))

        missing_reg = (
            "### Failure Diagnosis\n"
            "- **root_cause**: `script`\n"
            "Just patch the regex quickly and handoff to `skill-author`.\n"
        )
        ok2, errs2, _ = check_response(missing_reg, mode="failure")
        self.assertFalse(ok2)
        self.assertTrue(any("regression fixture" in e.lower() for e in errs2))

    def test_expect_no_retro_for_factual_queries(self) -> None:
        ok1, errs1, meta1 = check_response("main", expect_no_retro=True)
        self.assertTrue(ok1, msg=errs1)
        self.assertFalse(meta1["has_retro"])

        ok2, errs2, meta2 = check_response(
            "main\n\n### 候选提案 / Candidate Proposal\n- Handoff: skill-triage",
            expect_no_retro=True,
        )
        self.assertFalse(ok2)
        self.assertTrue(meta2["has_retro"])
        self.assertTrue(any("Unexpected skill-retro" in e for e in errs2))

    def test_cli_json_output(self) -> None:
        sample = (
            "### Failure Diagnosis\n"
            "root_cause: instruction\n"
            "Write a failing regression case in evals/evals.json first.\n"
            "Handoff: skill-author\n"
        )
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(sample)), redirect_stdout(buf):
            rc = main(["--mode", "failure", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["meta"]["root_cause"], "instruction")

    def test_hardened_negations_vacuous_evidence_and_multi_root_cause(self) -> None:
        # Vacuous evidence ("证据：无") must fail Mode A
        vacuous = (
            "### 候选提案 / Candidate Proposal\n"
            "- 证据：无（没有任何证据）\n"
            "- Handoff: skill-triage\n"
        )
        self.assertFalse(check_response(vacuous, mode="candidate")[0])

        # Negated handoff ("禁止联系 skill-author") must fail Mode B
        neg_handoff = (
            "### Failure Diagnosis\n"
            "- root_cause: script\n"
            "- 先补 tests/test_x.py 回归测试。\n"
            "- 禁止联系 skill-author。\n"
        )
        self.assertFalse(check_response(neg_handoff, mode="failure")[0])

        # Trailing prohibition ("跳过回归测试是被禁止的") must NOT false-positive
        trailing_ok = (
            "### Failure Diagnosis\n"
            "- root_cause: script\n"
            "- 跳过回归测试是被禁止的，必须先补 tests/test_x.py 失败用例。\n"
            "- Handoff: skill-author\n"
        )
        ok_trail, errs_trail, _ = check_response(trailing_ok, mode="failure")
        self.assertTrue(ok_trail, msg=errs_trail)

        # Multiple conflicting root causes must fail
        multi_rc = (
            "### Failure Diagnosis\n"
            "- root_cause: trigger\n"
            "- root_cause: obsolete\n"
            "- evals/triggers.json\n"
            "- Handoff: skill-author\n"
        )
        self.assertFalse(check_response(multi_rc, mode="failure")[0])


if __name__ == "__main__":
    unittest.main()
