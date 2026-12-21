"""Unit tests for prompt-backfill output contract checker."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from check_backfill_output import check_response


class TestCheckBackfillOutput(unittest.TestCase):
    def test_valid_two_item_backfill(self) -> None:
        resp = (
            "建议先对热点模块做 profile 基线，再评估是否拆分为异步队列。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. **问题定义（#3）**：先确认瓶颈在计算还是 I/O。\n"
            "> 2. **二阶影响（#4）**：引入异步队列会增加幂等与排查复杂度。\n"
        )
        ok, errs, meta = check_response(resp)
        self.assertTrue(ok, msg=errs)
        self.assertEqual(meta["item_count"], 2)

    def test_rejects_dumping_over_three_items(self) -> None:
        resp = (
            "这是给你的架构建议，建议采用分层解耦方案。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. 维度一\n> 2. 维度二\n> 3. 维度三\n> 4. 维度四\n"
        )
        ok, errs, _ = check_response(resp)
        self.assertFalse(ok)
        self.assertTrue(any("outside allowed range" in e for e in errs))

    def test_rejects_backfill_replacing_main_answer(self) -> None:
        resp = "> **补充（你未提但影响结论）**：\n> 1. 先检查问题定义。\n"
        ok, errs, _ = check_response(resp)
        self.assertFalse(ok)
        self.assertTrue(any("too short" in e for e in errs))

    def test_accepts_honest_full_coverage(self) -> None:
        resp = "按你的设计执行即可。这几点你都覆盖了，我没补充。"
        ok, errs, meta = check_response(resp)
        self.assertTrue(ok, msg=errs)
        self.assertEqual(meta["mode"], "full_coverage_declared")

    def test_factual_query_forbids_backfill(self) -> None:
        ok1, _, _ = check_response("Python 3.14.4", expect_no_backfill=True)
        self.assertTrue(ok1)
        ok2, _, _ = check_response(
            "Python 3.14.4\n\n> **补充（你未提但影响结论）**：\n> 1. 建议升级。",
            expect_no_backfill=True,
        )
        self.assertFalse(ok2)

        # Unbolded backfill marker must also be rejected on non-target factual queries
        ok3, _, _ = check_response(
            "Python 3.14.4\n\n补充（你未提但影响结论）：\n1. 建议升级。",
            expect_no_backfill=True,
        )
        self.assertFalse(ok3)

    def test_hardened_full_coverage_subitems_and_fenced_blocks(self) -> None:
        # Negated full-coverage or bare declaration without main answer must fail
        self.assertFalse(check_response("这个问题需要分两部分看，我不认为这几点你都覆盖了。")[0])
        self.assertFalse(check_response("这几点你都覆盖了")[0])

        # Indented sub-bullets under 1 top-level dimension must count as 1, not 4
        nested = (
            "建议先采集真实 profile 基线再决定并发改造方式。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. **对抗审查（#6）**：\n"
            ">    - 子要点 A\n"
            ">    - 子要点 B\n"
            ">    - 子要点 C\n"
        )
        ok_nested, errs_nested, meta_nested = check_response(nested)
        self.assertTrue(ok_nested, msg=errs_nested)
        self.assertEqual(meta_nested["item_count"], 1)

        # Marker inside fenced code block must NOT count as real backfill
        fenced = (
            "这是一个完整的技术回答，说明如何排查内存泄漏问题。\n\n"
            "```markdown\n> **补充（你未提但影响结论）**：\n> 1. 示例维度\n```\n"
        )
        self.assertFalse(check_response(fenced)[0])


if __name__ == "__main__":
    unittest.main()
