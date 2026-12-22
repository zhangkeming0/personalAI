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

    def test_bold_numbered_variants_rejected(self) -> None:
        resp_bold_num = (
            "这是给你的架构建议，建议先验证数据布局再引入并发。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> **1.** 维度一\n> **2.** 维度二\n> **3.** 维度三\n> **4.** 维度四\n"
        )
        ok1, errs1, meta1 = check_response(resp_bold_num)
        self.assertFalse(ok1)
        self.assertEqual(meta1["item_count"], 4)
        self.assertTrue(any("outside allowed range" in e for e in errs1))

        resp_bold_line = (
            "这是给你的架构建议，建议先验证数据布局再引入并发。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> **1. 维度一**\n> **2. 维度二**\n> **3. 维度三**\n> **4. 维度四**\n"
        )
        ok2, errs2, meta2 = check_response(resp_bold_line)
        self.assertFalse(ok2)
        self.assertEqual(meta2["item_count"], 4)
        self.assertTrue(any("outside allowed range" in e for e in errs2))

    def test_circled_digits_without_space_rejected(self) -> None:
        resp = (
            "建议先建立性能基线再做线程拆分，避免无依据重构。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> ①维度一\n> ②维度二\n> ③维度三\n> ④维度四\n"
        )
        ok, errs, meta = check_response(resp)
        self.assertFalse(ok)
        self.assertEqual(meta["item_count"], 4)
        self.assertTrue(any("outside allowed range" in e for e in errs))

    def test_hash_numbered_items_rejected(self) -> None:
        resp = (
            "建议先收敛配置契约，再补齐单元测试与回滚开关。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> **#1（第一性原理）**：查根本原因。\n"
            "> **#3（重定义）**：先核对底层目标。\n"
            "> **#4（二阶影响）**：评估维护成本。\n"
            "> **#6（对抗审查）**：补齐失效反例。\n"
        )
        ok, errs, meta = check_response(resp)
        self.assertFalse(ok)
        self.assertEqual(meta["item_count"], 4)
        self.assertTrue(any("outside allowed range" in e for e in errs))

    def test_prose_starting_with_number_not_counted_as_item(self) -> None:
        resp = (
            "建议先抓火焰图定位慢查询热点，再决定是否加索引。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. **基线（#9）**：请先补充实测分布数据。\n"
            "> 30% 的请求超时发生在连接池等待阶段。\n"
            "> 2026年上线前需完成容量压测。\n"
            "> 1.2 版本修复了该重试 bug。\n"
            "> 12:30 触发告警说明存在周期性任务争抢。\n"
        )
        ok, errs, meta = check_response(resp)
        self.assertTrue(ok, msg=errs)
        self.assertEqual(meta["item_count"], 1)

    def test_subheading_inside_blockquote_does_not_truncate(self) -> None:
        resp = (
            "建议先评估现有调用频次，再决定是否拆分成插件体系。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. 维度一\n"
            "> 2. 维度二\n"
            "> ### 额外提醒\n"
            "> 3. 维度三\n"
            "> 4. 维度四\n"
        )
        ok, errs, meta = check_response(resp)
        self.assertFalse(ok)
        self.assertEqual(meta["item_count"], 4)
        self.assertTrue(any("outside allowed range" in e for e in errs))

    def test_trailing_unquoted_list_excluded_and_min_indent_safe(self) -> None:
        resp_valid = (
            "建议先采用渐进式灰度切换，并保留快速回滚开关。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. **基线（#9）**：先补充压测 P99 数据。\n"
            "> 2. **二阶影响（#4）**：监控重试风暴风险。\n\n"
            "下一步：\n"
            "- a\n"
            "- b\n"
            "- c\n"
            "- d\n"
        )
        ok1, errs1, meta1 = check_response(resp_valid)
        self.assertTrue(ok1, msg=errs1)
        self.assertEqual(meta1["item_count"], 2)

        resp_four_plus_unquoted = (
            "建议先采用渐进式灰度切换，并保留快速回滚开关。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. 维度一\n"
            "> 2. 维度二\n"
            "> 3. 维度三\n"
            "> 4. 维度四\n\n"
            "下一步：\n"
            "- a\n"
        )
        ok2, _, meta2 = check_response(resp_four_plus_unquoted)
        self.assertFalse(ok2)
        self.assertEqual(meta2["item_count"], 4)

    def test_valid_partial_coverage_with_backfill_passes(self) -> None:
        resp = (
            "基线和回滚这几点你都覆盖了，但还缺权限边界。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. **权限边界（#4）**：异步任务需二次校验用户导出权限是否已变更。\n"
        )
        ok, errs, meta = check_response(resp)
        self.assertTrue(ok, msg=errs)
        self.assertEqual(meta["mode"], "backfill_present")
        self.assertEqual(meta["item_count"], 1)

    def test_contradictory_full_stop_with_bold_or_unbolded_header_rejected(self) -> None:
        resp_bold = (
            "按你的设计执行即可。这几点你都覆盖了，我没补充。\n\n"
            "> **补充（你未提但影响结论）**：\n"
            "> 1. 顺便再加一条维度。\n"
        )
        ok1, errs1, _ = check_response(resp_bold)
        self.assertFalse(ok1)
        self.assertTrue(any("Contradictory" in e for e in errs1))

        resp_unbolded = (
            "按你的设计执行即可。这几点你都覆盖了，我没补充。\n\n"
            "补充（你未提但影响结论）：\n"
            "1. 维度一\n2. 维度二\n3. 维度三\n4. 维度四\n"
        )
        ok2, errs2, _ = check_response(resp_unbolded)
        self.assertFalse(ok2)
        self.assertTrue(any("Contradictory" in e for e in errs2))


if __name__ == "__main__":
    unittest.main()
