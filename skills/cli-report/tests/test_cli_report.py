#!/usr/bin/env python3
"""Unit tests for cli-report scripts (validate_report, collect_facts, render_html, agy_post_invocation_card)."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import agy_post_invocation_card  # noqa: E402
import collect_facts  # noqa: E402
import importlib.util  # noqa: E402
import render_html  # noqa: E402
import render_term  # noqa: E402
import report_server  # noqa: E402
import threading  # noqa: E402
import urllib.request  # noqa: E402
import validate_report  # noqa: E402


VALID_GENERIC_REPORT = """### [DONE] Fixed auth token refresh race condition
> 指标：耗时 3m10s | 改动 3 文件 | 测试 42/42 PASS | 风险 低

**已完成（Verified）**
- `src/auth/refresh.py` — Added mutex lock and bounded retry.
- 验证：`pytest tests/test_auth.py` → `PASS` (42/42)

**关键发现与对比（Findings）**
| Metric | Before | After | Delta | Status |
| :--- | ---: | ---: | ---: | :---: |
| Refresh latency (ms) | 180 | 95 | -47.2% | good |
| Timeout rate (%) | 4.5 | 0.0 | -100.0% | good |

> [!WARNING]
> Legacy tokens issued before migration require one re-login.

**需你拍板（Decisions）**
1. **旧会话处理**：A（推荐：强制重新登录，安全且无状态负担） vs B（保留 7 天兼容分支，增加清理成本）

**交付物与下一步（Deliverables & Next）**
- `report.html` — 离线对比报告
- 下一步：确认旧会话策略后合并分支。
"""


class TestValidateReport(unittest.TestCase):
    def test_valid_generic_report_passes(self) -> None:
        ok, errors = validate_report.validate_report(VALID_GENERIC_REPORT, host="generic")
        self.assertTrue(ok, errors)

    def test_rejects_done_with_failed_or_unverified_check(self) -> None:
        bad = VALID_GENERIC_REPORT.replace("→ `PASS` (42/42)", "→ `FAIL` (40/42)")
        ok, errors = validate_report.validate_report(bad, host="generic")
        self.assertFalse(ok)
        self.assertIn("ERR_DONE_WITH_FAILURE", [e["code"] for e in errors])

        unverified = VALID_GENERIC_REPORT.replace("→ `PASS` (42/42)", "→ 未验证")
        ok2, errors2 = validate_report.validate_report(unverified, host="generic")
        self.assertFalse(ok2)
        self.assertIn("ERR_DONE_WITH_FAILURE", [e["code"] for e in errors2])

    def test_rejects_done_bypass_in_tables_bullets_and_alerts(self) -> None:
        cases = [
            VALID_GENERIC_REPORT + "\n| Latency | 1 | 2 | +100% | FAIL |\n",
            VALID_GENERIC_REPORT + "\n- Tests failed: 2/10\n",
            VALID_GENERIC_REPORT + "\n- 集成测试失败：3 项\n",
            VALID_GENERIC_REPORT + "\n> [!WARNING]\n> 迁移失败，存在 FAIL 项\n",
        ]
        for idx, sample in enumerate(cases):
            with self.subTest(case=idx):
                ok, errors = validate_report.validate_report(sample, host="generic")
                self.assertFalse(ok, f"Case {idx} should fail")
                self.assertIn("ERR_DONE_WITH_FAILURE", [e["code"] for e in errors])

    def test_allows_benign_negations_and_code_fences_in_done_report(self) -> None:
        benign = (
            VALID_GENERIC_REPORT
            + "\n- Checks: 0 warnings, 0 failed, 无失败项\n"
            + "| Error Rate (%) | 1.2 | 0.0 | -100.0% | good |\n"
            + "\n```text\nFAIL example inside fenced block should be ignored\n```\n"
        )
        ok, errors = validate_report.validate_report(benign, host="generic")
        self.assertTrue(ok, errors)

    def test_done_prose_warning_vs_hard_failure_regressions(self) -> None:
        # 1. Prose mentioning retry policy ("失败重试策略") -> PASS with warning only
        retry_md = VALID_GENERIC_REPORT + "\n- 优化了失败重试策略，降低上游瞬时抖动影响。\n"
        ok1, errs1, warns1 = validate_report.validate_report_detailed(retry_md, host="generic")
        self.assertTrue(ok1, errs1)
        self.assertTrue(any(w["code"] == "WARN_DONE_PROSE_FAILURE" for w in warns1))

        # 2. Prose mentioning "FAIL 返回码" -> PASS with warning only
        code_md = VALID_GENERIC_REPORT + "\n- 补齐上游返回 FAIL 返回码时的熔断降级分支。\n"
        ok2, errs2, warns2 = validate_report.validate_report_detailed(code_md, host="generic")
        self.assertTrue(ok2, errs2)
        self.assertTrue(any(w["code"] == "WARN_DONE_PROSE_FAILURE" for w in warns2))

        # 3. Resolved before/after ("修复前 FAIL，修复后 PASS") -> PASS
        resolved_md = VALID_GENERIC_REPORT + "\n- 验证：修复前 FAIL，修复后 PASS (42/42)。\n"
        ok3, errs3, _ = validate_report.validate_report_detailed(resolved_md, host="generic")
        self.assertTrue(ok3, errs3)

        # 4. Whole-line exemption removed: "禁止…FAIL；本轮 FAIL 3 项" -> MUST HARD FAIL
        mixed_md = VALID_GENERIC_REPORT + "\n- 禁止合入 FAIL 代码；本轮 FAIL 3 项。\n"
        ok4, errs4, _ = validate_report.validate_report_detailed(mixed_md, host="generic")
        self.assertFalse(ok4)
        self.assertIn("ERR_DONE_WITH_FAILURE", [e["code"] for e in errs4])

    def test_done_flags_unprefixed_unverified_items(self) -> None:
        cases = ["- E2E 未验证", "- 其余项未验证", "- 冒烟用例被 SKIPPED"]
        for bad in cases:
            with self.subTest(case=bad):
                ok, errors = validate_report.validate_report(VALID_GENERIC_REPORT + f"\n{bad}\n")
                self.assertFalse(ok)
                self.assertIn("ERR_DONE_WITH_FAILURE", [e["code"] for e in errors])

        benign = [
            "- 不存在未验证项。",
            "- 说明：本轮未使用 SKIPPED 路径。",
            "- 说明：已处理 FAIL 返回码分支。",
            "- `src/retry.py` — 重写失败重试策略。",
            "> 指标：Latency 120→74 ms（-38.3%） · 单测 PASS（0 失败）",
            "> 指标：失败率 0%",
        ]
        for good in benign:
            with self.subTest(case=good):
                ok, errors = validate_report.validate_report(VALID_GENERIC_REPORT + f"\n{good}\n")
                self.assertTrue(ok, f"{good} -> {errors}")

    def test_kpi_cap_counts_every_renderer_separator(self) -> None:
        for sep in (" · ", "｜", ", ", "，", "、"):
            with self.subTest(sep=sep):
                line = VALID_GENERIC_REPORT.replace(
                    "耗时 3m10s | 改动 3 文件 | 测试 42/42 PASS | 风险 低",
                    sep.join(("A", "B", "C", "D", "E")),
                )
                ok, errors = validate_report.validate_report(line)
                self.assertFalse(ok)
                self.assertIn("ERR_TOO_MANY_METRICS", [e["code"] for e in errors])

        overflow = "耗时 3m | 改动 3 文件 | 测试 PASS | 风险 低 | 备注 x"
        report = VALID_GENERIC_REPORT.replace(
            "耗时 3m10s | 改动 3 文件 | 测试 42/42 PASS | 风险 低", overflow
        )
        html_out, meta_out = render_html.render_markdown_with_meta(report)
        self.assertEqual(len(meta_out["metrics"]), 4)
        self.assertIn("备注 x", meta_out["metrics"][-1])
        self.assertIn("备注 x", render_term.render_markdown_to_terminal(report, width=100, use_color=False))

    def test_renders_fit_narrow_widths_without_overflow(self) -> None:
        md = (
            "### [DONE] Narrow Terminal\n\n"
            "| c1 | c2 | c3 | c4 | c5 | c6 | c7 | c8 |\n"
            "| :- | :- | :- | :- | :- | :- | :- | :- |\n"
            "| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |\n\n"
            f"| ⚠ WARNING · {'A' * 80} 尾部 |\n| :--- |\n| body |\n"
        )
        for width in (20, 30, 40):
            with self.subTest(width=width):
                out = render_term.render_markdown_to_terminal(md, width=width, use_color=False)
                self.assertLessEqual(max(render_term.display_width(l) for l in out.splitlines()), width)

        wide = render_term.render_markdown_to_terminal(md, width=100, use_color=False)
        title = next(l for l in wide.splitlines() if l.startswith("╭─ ⚠ WARNING"))
        self.assertIn("…", title)
        self.assertLessEqual(render_term.display_width(title), 100)

    def test_allows_partial_with_unverified_check(self) -> None:
        partial = VALID_GENERIC_REPORT.replace("[DONE]", "[PARTIAL]").replace("→ `PASS` (42/42)", "→ 未验证")
        ok, errors = validate_report.validate_report(partial, host="generic")
        self.assertTrue(ok, errors)

    def test_rejects_raw_ansi_and_leaked_xml(self) -> None:
        for seq in (
            "\x1b[32m",
            "\x1b]8;;https://example.com\x07link\x1b]8;;\x07",
            "\x1b]0;title\x1b\\",
            "\x9b31m",
        ):
            with self.subTest(seq=repr(seq)):
                ok, errors = validate_report.validate_report(seq + VALID_GENERIC_REPORT)
                self.assertFalse(ok)
                self.assertIn("ERR_RAW_ANSI", [e["code"] for e in errors])

        xml_text = "<think>internal</think>\n" + VALID_GENERIC_REPORT
        ok2, errors2 = validate_report.validate_report(xml_text)
        self.assertFalse(ok2)
        self.assertIn("ERR_LEAKED_XML", [e["code"] for e in errors2])

    def test_directive_isolation_generic_vs_omp(self) -> None:
        omp_report = VALID_GENERIC_REPORT + "\n:::warning\nCheck legacy sessions.\n:::\n"
        ok_generic, errs_generic = validate_report.validate_report(omp_report, host="generic")
        self.assertFalse(ok_generic)
        self.assertIn("ERR_DIRECTIVE_LEAK", [e["code"] for e in errs_generic])

        ok_omp, errs_omp = validate_report.validate_report(omp_report, host="omp")
        self.assertTrue(ok_omp, errs_omp)

    def test_rejects_too_many_metrics(self) -> None:
        too_many = VALID_GENERIC_REPORT.replace(
            "耗时 3m10s | 改动 3 文件 | 测试 42/42 PASS | 风险 低",
            "A | B | C | D | E",
        )
        ok, errors = validate_report.validate_report(too_many)
        self.assertFalse(ok)
        self.assertIn("ERR_TOO_MANY_METRICS", [e["code"] for e in errors])

        # Pipe inside inline code or escaped pipe must NOT inflate KPI count across validator/renderers
        code_pipe_md = VALID_GENERIC_REPORT.replace(
            "耗时 3m10s | 改动 3 文件 | 测试 42/42 PASS | 风险 低",
            "耗时 3m | 过滤 `a | b` | 测试 PASS | 风险 低",
        )
        ok_cp, errs_cp = validate_report.validate_report(code_pipe_md)
        self.assertTrue(ok_cp, errs_cp)
        html_out, meta_out = render_html.render_markdown_with_meta(code_pipe_md)
        self.assertEqual(len(meta_out["metrics"]), 4)
        self.assertIn("过滤 `a | b`", meta_out["metrics"])
        term_out = render_term.render_markdown_to_terminal(code_pipe_md, width=100, use_color=False)
        self.assertIn("a | b", term_out)

    def test_l0_expect_no_report(self) -> None:
        ok, errors = validate_report.validate_report("Python 3.12.3", expect_no_report=True)
        self.assertTrue(ok, errors)

        ok2, errors2 = validate_report.validate_report(VALID_GENERIC_REPORT, expect_no_report=True)
        self.assertFalse(ok2)
        self.assertIn("ERR_UNEXPECTED_REPORT_HEADER", [e["code"] for e in errors2])

    def test_check_paths_detects_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "auth").mkdir(parents=True)
            (root / "src" / "auth" / "refresh.py").write_text("# ok\n", encoding="utf-8")
            ok, errors = validate_report.validate_report(
                "### [DONE] Patched\n- `src/auth/refresh.py` — updated\n",
                check_paths=True,
                base_dir=root,
            )
            self.assertTrue(ok, errors)

            ok2, errors2 = validate_report.validate_report(
                "### [DONE] Patched\n- `src/auth/missing.py` — phantom\n",
                check_paths=True,
                base_dir=root,
            )
            self.assertFalse(ok2)
            self.assertIn("ERR_MISSING_PATH", [e["code"] for e in errors2])

            # Normalized ./ path passes, while parent traversal outside root errors explicitly
            ok3, errors3 = validate_report.validate_report(
                "### [DONE] Patched\n- `./src/auth/refresh.py` — normalized\n",
                check_paths=True,
                base_dir=root,
            )
            self.assertTrue(ok3, errors3)

            ok4, errors4 = validate_report.validate_report(
                "### [DONE] Patched\n- `../../etc/passwd.txt` — traversal\n",
                check_paths=True,
                base_dir=root,
            )
            self.assertFalse(ok4)
            self.assertIn("ERR_PATH_OUTSIDE_ROOT", [e["code"] for e in errors4])


class TestCollectFacts(unittest.TestCase):
    def test_csv_and_checks_generation_and_atomic_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            csv_file = root / "bench.csv"
            csv_file.write_text(
                "Metric,Before,After,Status\nLatency,120,75,good\nMemory,256,210,good\n",
                encoding="utf-8",
            )
            md = collect_facts.collect_csv_table(csv_file)
            self.assertIn("| Metric | Before | After | Delta | Status |", md)
            self.assertIn("-37.5%", md)

            checks_md, status = collect_facts.collect_checks_table([
                {"check": "Build", "status": "PASS", "detail": "rc=0"},
                {"check": "Lint", "status": "SKIPPED", "detail": "offline"},
            ])
            self.assertEqual(status, "PARTIAL")
            self.assertIn("| Lint | SKIPPED | offline |", checks_md)

            parsed = collect_facts.parse_check_spec("route-eval (catalog=6)=PASS:F1=0.938")
            self.assertEqual(parsed["check"], "route-eval (catalog=6)")
            self.assertEqual(parsed["status"], "PASS")
            self.assertEqual(parsed["detail"], "F1=0.938")

            out_file = root / "facts.md"
            collect_facts.atomic_write_text(out_file, md)
            self.assertEqual(out_file.read_text(encoding="utf-8"), md)

            # Verify CSV with whitespace around headers/values still computes Delta
            spaced_csv = root / "spaced.csv"
            spaced_csv.write_text(
                "Metric, Before, After, Status\nLatency, 120, 75, good\n",
                encoding="utf-8",
            )
            spaced_md = collect_facts.collect_csv_table(spaced_csv)
            self.assertIn("| Latency | 120 | 75 | -37.5% | good |", spaced_md)

            # Verify unknown/pending check status never recommends DONE
            _, pending_status = collect_facts.collect_checks_table([
                {"check": "Build", "status": "PASS", "detail": "ok"},
                {"check": "Deploy", "status": "PENDING", "detail": "queued"},
            ])
            self.assertEqual(pending_status, "PARTIAL")

            _, fail_status = collect_facts.collect_checks_table([
                {"check": "Build", "status": "FAIL", "detail": "rc=1"},
            ])
            self.assertEqual(fail_status, "BLOCKED")

            # Verify atomic_write_text respects umask (not forced 0o600)
            old_umask = os.umask(0o022)
            try:
                umask_file = root / "umask_check.md"
                collect_facts.atomic_write_text(umask_file, "ok\n")
                mode = stat.S_IMODE(umask_file.stat().st_mode)
                self.assertEqual(mode, 0o644)
            finally:
                os.umask(old_umask)

            link_target = root / "link.md"
            os.symlink(out_file, link_target)
            with self.assertRaises(ValueError):
                collect_facts.atomic_write_text(link_target, "overwrite")

    def test_git_diff_in_temp_repo(self) -> None:
        # Isolate from parent Git hook env vars (GIT_DIR/GIT_INDEX_FILE) when run inside pre-commit
        saved_git_env = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("GIT_")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
                subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
                subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
                f = repo / "app.py"
                f.write_text("a = 1\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
                f.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")

                md, stats = collect_facts.collect_git_diff(repo, "HEAD")
                self.assertEqual(stats, {"files": 1, "added": 2, "deleted": 0})
                self.assertIn("`app.py`", md)
        finally:
            os.environ.update(saved_git_env)


class TestRenderHtml(unittest.TestCase):
    def test_renders_status_kpi_autograph_svg_and_escapes_xss(self) -> None:
        md = (
            VALID_GENERIC_REPORT
            + "\n━━ `02 · 详细日志` ━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            + "\n<script>alert(1)</script>\n\n:::details Build Log\nline 1\n:::\n"
        )
        out = render_html.render_markdown_to_html(md)
        self.assertIn("status-done", out)
        self.assertIn("kpi-card", out)
        self.assertIn('<svg class="auto-chart"', out)
        self.assertIn("callout-card callout-warning", out)
        self.assertIn("width: fit-content;", out)
        self.assertIn("table { width: auto;", out)
        self.assertIn('class="sec-divider"', out)
        self.assertIn('<span class="sec-num">02</span>', out)
        self.assertNotIn("━━ `02", out)
        self.assertIn('<details class="fold-block">', out)
        self.assertNotIn("<script>alert(1)</script>", out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out)

    def test_renders_mermaid_card_and_graphviz_dot_svg(self) -> None:
        md = (
            "# System Architecture\n\n"
            "Line one of paragraph\nline two merged cleanly.\n\n"
            "```mermaid\nflowchart LR\n  A --> B\n```\n\n"
            "```dot\ndigraph G { A -> B; }\n```\n"
        )
        out, meta = render_html.render_markdown_with_meta(md)
        self.assertEqual(meta["title"], "System Architecture")
        self.assertIn("<p>Line one of paragraph line two merged cleanly.</p>", out)
        self.assertIn('class="diagram-card"', out)
        self.assertIn("/vendor/mermaid.min.js", out)
        self.assertIn("zoomDiagram", out)
        if os.path.exists("/usr/bin/dot"):
            self.assertIn("<svg", out)

    def test_mermaid_xss_breakout_safe_json_and_offline_default(self) -> None:
        payload = "flowchart LR\n  A[\"</SCRIPT><img src=x onerror=alert(1)>\"] --> B"
        md = f"# Security Check\n\n```mermaid\n{payload}\n```\n"
        out = render_html.render_markdown_to_html(md)
        # Must NOT contain raw closing script tag in any case inside payload
        self.assertNotIn("</SCRIPT>", out)
        self.assertNotIn("<img src=x", out)
        # Must default to strictly offline (allowCdn = false, zero CDN URL embedded)
        self.assertIn("const allowCdn = false;", out)
        self.assertNotIn("cdn.jsdelivr.net", out)
        # Must render Mermaid errors via textContent (never innerHTML interpolation)
        self.assertIn('box.textContent = "Mermaid render error: " + String(err);', out)
        # JSON payload inside <script type="application/json"> round-trips exact original source
        m = re.search(r'<script type="application/json" class="mermaid-src">(.*?)</script>', out, re.S)
        self.assertIsNotNone(m)
        assert m is not None
        self.assertEqual(json.loads(m.group(1)), payload)

        # Opt-in CDN flag enables fallback
        out_cdn = render_html.render_markdown_to_html(md, allow_cdn=True)
        self.assertIn("const allowCdn = true;", out_cdn)
        self.assertIn("cdn.jsdelivr.net", out_cdn)

    def test_compiled_svg_sanitizes_scripts_event_handlers_and_javascript_urls(self) -> None:
        from unittest.mock import patch

        evil_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" onload="alert(1)">'
            "<script>alert(1)</script>"
            '<foreignObject><div>xss</div></foreignObject>'
            '<a xlink:href="javascript:alert(1)" href="&#106;avascript:alert(2)" onclick="alert(3)">'
            '<text x="0" y="15" style="background:url(javascript:alert(4))">SafeNode</text>'
            "</a></svg>"
        )
        fake_proc = subprocess.CompletedProcess(args=["dot", "-Tsvg"], returncode=0, stdout=evil_svg, stderr="")
        md = "# SVG Sanitize\n\n```dot\ndigraph G { A -> B; }\n```\n"
        with patch.object(render_html.shutil, "which", return_value="/usr/bin/dot"), patch.object(
            render_html.subprocess, "run", return_value=fake_proc
        ):
            out = render_html.render_markdown_to_html(md)

        self.assertIn("SafeNode", out)
        self.assertNotIn("javascript:", out.lower())
        self.assertNotIn("onload=", out.lower())
        self.assertNotIn("alert(", out.lower())
        self.assertNotIn("<script>alert(1)</script>", out)
        self.assertNotIn("foreignobject", out.lower())
        svg_match = re.search(r'<div class="diagram-svg-host">(.*?)</div>', out, re.S)
        self.assertIsNotNone(svg_match)
        assert svg_match is not None
        self.assertNotIn("onclick=", svg_match.group(1).lower())

    def test_inline_formatting_escaped_pipes_and_zero_chart_bar(self) -> None:
        md = (
            "# Format Test\n\n"
            "Check `**not_bold** and [not_link](https://example.com)` plus "
            "[bad](//evil.example/p) and [ok](https://example.com).\n\n"
            "| Metric | Before | After | Status |\n"
            "| :--- | ---: | ---: | :---: |\n"
            "| `a | b` | 10 | 0 | good |\n"
            "| p50 \\| slow | 20 | 10 | warn |\n"
        )
        out = render_html.render_markdown_to_html(md)
        self.assertIn("<code>**not_bold** and [not_link](https://example.com)</code>", out)
        self.assertNotIn('href="//evil.example/p"', out)
        self.assertIn('href="https://example.com"', out)
        self.assertIn("<td><code>a | b</code></td>", out)
        self.assertIn("<td>p50 | slow</td>", out)
        self.assertIn('width="0.0"', out)

    def test_refuses_symlink_output_and_respects_umask(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_umask = os.umask(0o022)
            try:
                real = root / "real.html"
                render_html.atomic_write_text(real, "<html></html>")
                self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o644)
            finally:
                os.umask(old_umask)
            sym = root / "sym.html"
            os.symlink(real, sym)
            with self.assertRaises(ValueError):
                render_html.atomic_write_text(sym, "<html></html>")


class TestAgyPostInvocationCard(unittest.TestCase):
    def test_zero_context_pollution_and_idempotent_debounce(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            art = Path(tmp) / "artifacts"
            art.mkdir()
            (art / "report.md").write_text("### [DONE] All checks green\n", encoding="utf-8")
            (art / "report.html").write_text("<html></html>", encoding="utf-8")

            # L0 turn (invocationNum=0) should do nothing
            resp_l0 = agy_post_invocation_card.build_hook_response(
                {"conversationId": "c1", "invocationNum": 0, "artifactDirectoryPath": str(art)},
                min_invocations=2,
            )
            self.assertEqual(resp_l0, {})

            # Multi-step turn injects user_markdown with empty systemMessage (0 model tokens)
            event = {"conversationId": "c1", "invocationNum": 3, "artifactDirectoryPath": str(art)}
            resp1 = agy_post_invocation_card.build_hook_response(event, min_invocations=2, force=True)
            steps = resp1.get("injectSteps", [])
            self.assertEqual(len(steps), 1)
            sys_msg = steps[0]["systemMessage"]
            self.assertEqual(sys_msg["systemMessage"], "")
            self.assertIn("report.html", sys_msg["metadata"]["user_markdown"])
            self.assertIn("[DONE]", sys_msg["metadata"]["user_markdown"])

            # Second invocation with unchanged mtime is debounced to {}
            resp2 = agy_post_invocation_card.build_hook_response(event, min_invocations=2, force=True)
            self.assertEqual(resp2, {})

    def test_prefers_localhost_http_preview_url_when_published(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art = root / "artifacts"
            hub = root / "hub"
            art.mkdir()
            (art / "report.md").write_text("### [DONE] Ready\n", encoding="utf-8")
            html_file = art / "report.html"
            html_file.write_text("<html><body>ok</body></html>", encoding="utf-8")
            report_server.publish_report(
                html_file, report_dir=hub, port=18765, slug="demo-run", title="Ready", status="DONE"
            )
            event = {"conversationId": "c2", "invocationNum": 3, "artifactDirectoryPath": str(art)}
            resp = agy_post_invocation_card.build_hook_response(event, min_invocations=2, force=True, report_dir=hub)
            md = resp["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
            self.assertIn("http://127.0.0.1:18765/demo-run.html", md)

    def test_skips_ci_subagent_and_stale_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            art = Path(tmp) / "artifacts"
            art.mkdir()
            rep = art / "report.md"
            rep.write_text("### [DONE] Ready\n", encoding="utf-8")
            base_event = {"conversationId": "c3", "invocationNum": 3, "artifactDirectoryPath": str(art)}

            # Subagent, nested conversation, and stale report gates run under normal (non-CI, non-force) mode
            old_ci = os.environ.get("CI")
            old_sub = os.environ.get("AGY_SUBAGENT")
            try:
                os.environ["CI"] = "true"
                self.assertEqual(
                    agy_post_invocation_card.build_hook_response(base_event, min_invocations=2),
                    {},
                )

                os.environ.pop("CI", None)
                os.environ.pop("AGY_SUBAGENT", None)

                # Subagent flag suppresses hook
                sub_event = dict(base_event, isSubagent=True)
                self.assertEqual(
                    agy_post_invocation_card.build_hook_response(sub_event, min_invocations=2),
                    {},
                )

                # Mismatched rootConversationId suppresses hook
                nested_event = dict(base_event, rootConversationId="parent-conv")
                self.assertEqual(
                    agy_post_invocation_card.build_hook_response(nested_event, min_invocations=2),
                    {},
                )

                # Stale report (> max_age_seconds) suppresses hook
                old_ts = time.time() - 600
                os.utime(rep, (old_ts, old_ts))
                self.assertEqual(
                    agy_post_invocation_card.build_hook_response(
                        base_event, min_invocations=2, max_age_seconds=300.0
                    ),
                    {},
                )
            finally:
                if old_ci is None:
                    os.environ.pop("CI", None)
                else:
                    os.environ["CI"] = old_ci
                if old_sub is None:
                    os.environ.pop("AGY_SUBAGENT", None)
                else:
                    os.environ["AGY_SUBAGENT"] = old_sub


class TestReportServerAndHermesPlugin(unittest.TestCase):
    def test_publish_and_loopback_http_serving(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hub = root / "hub"
            html_file = root / "sample.html"
            rendered, meta = render_html.render_markdown_with_meta(VALID_GENERIC_REPORT)
            self.assertIn("data-theme=\"auto\"", rendered)
            self.assertIn("toggleTheme()", rendered)
            self.assertIn("alert-ico", rendered)
            html_file.write_text(rendered, encoding="utf-8")

            entry = report_server.publish_report(
                html_file,
                report_dir=hub,
                port=18765,
                slug="auth-fix",
                title=meta["title"],
                status=meta["status"],
                metrics=meta["metrics"],
                bars=meta["bars"],
            )
            self.assertEqual(entry["slug"], "auth-fix")
            self.assertTrue((hub / "auth-fix.html").is_file())
            self.assertTrue((hub / "latest.json").is_file())
            self.assertTrue((hub / "index.json").is_file())

            # Place a symlink inside hub pointing outside to verify 403 rejection
            outside = root / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            os.symlink(outside, hub / "evil.html")

            # Verify port validation rejects out-of-range ports
            with self.assertRaises(ValueError):
                report_server.get_port(0)
            with self.assertRaises(ValueError):
                report_server.get_port(70000)

            # Test HTTP handler directly on ephemeral loopback port 0
            srv = report_server.ReusableTCPServer(("127.0.0.1", 0), report_server.make_handler(hub, 0))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
                    self.assertEqual(r.status, 200)
                    health = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(health.get("ok"))
                    self.assertEqual(health.get("service"), "cli-report-hub")
                    self.assertEqual(health.get("dir"), str(hub.resolve()))
                self.assertTrue(report_server.is_server_healthy(port, expected_dir=hub))
                self.assertFalse(report_server.is_server_healthy(port, expected_dir=root / "other_hub"))
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/auth-fix.html", timeout=2) as r:
                    body = r.read().decode("utf-8")
                    self.assertIn("Fixed auth token refresh race condition", body)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as r:
                    hub_html = r.read().decode("utf-8")
                    self.assertIn("auth-fix.html", hub_html)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/evil.html", timeout=2)
                self.assertEqual(ctx.exception.code, 403)
                ctx.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()

            # Concurrent publish_report calls under flock preserve all distinct slugs in index.json
            def _pub(idx: int) -> None:
                p = root / f"c_{idx}.html"
                p.write_text(f"<html><body>{idx}</body></html>", encoding="utf-8")
                report_server.publish_report(p, report_dir=hub, port=18765, slug=f"conc-{idx}", title=f"T{idx}")

            threads = [threading.Thread(target=_pub, args=(i,)) for i in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            idx_entries = json.loads((hub / "index.json").read_text(encoding="utf-8"))
            slugs = {e["slug"] for e in idx_entries}
            for i in range(8):
                self.assertIn(f"conc-{i}", slugs)

    def test_hermes_plugin_appends_url_once_without_mutating_short_or_gateway(self) -> None:
        plugin_path = Path(__file__).resolve().parent.parent / "assets" / "hermes-cli-report-plugin.py"
        spec = importlib.util.spec_from_file_location("hermes_cli_report_plugin", plugin_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            hub = Path(tmp) / "hub"
            html_file = Path(tmp) / "r.html"
            html_file.write_text("<html></html>", encoding="utf-8")
            report_server.publish_report(
                html_file, report_dir=hub, port=18765, slug="hermes-demo", title="Demo", status="DONE"
            )
            old_env = os.environ.get("CLI_REPORT_DIR")
            os.environ["CLI_REPORT_DIR"] = str(hub)
            mod._LAST_ANNOUNCED_KEY = ""
            try:
                long_reply = "### [DONE] Completed multi-step verification with 100% pass rate across suites."
                # Gateway, missing, or empty platform must not be mutated (real Hermes kwargs)
                self.assertIsNone(
                    mod.on_transform_llm_output(
                        response_text=long_reply, platform="telegram", session_id="s1", turn_id="t1"
                    )
                )
                self.assertIsNone(
                    mod.on_transform_llm_output(
                        response_text=long_reply, platform=None, session_id="s1", turn_id="t1"
                    )
                )
                self.assertIsNone(
                    mod.on_transform_llm_output(
                        response_text=long_reply, platform="", session_id="s1", turn_id="t1"
                    )
                )
                # Short L0 reply must not be mutated
                self.assertIsNone(
                    mod.on_transform_llm_output(
                        response_text="Python 3.12", platform="cli", session_id="s1", turn_id="t1"
                    )
                )
                # First interactive CLI reply (using Hermes turn_finalizer kwargs) appends clickable URL
                transformed = mod.on_transform_llm_output(
                    response_text=long_reply, platform="cli", session_id="s1", turn_id="t1"
                )
                self.assertIsNotNone(transformed)
                self.assertIn("http://127.0.0.1:18765/hermes-demo.html", transformed)
                # Debounced on second call
                self.assertIsNone(
                    mod.on_transform_llm_output(
                        response_text=long_reply, platform="cli", session_id="s1", turn_id="t2"
                    )
                )
                # Slash command always prints latest URL
                cmd_out = mod.on_cli_report_url()
                self.assertIn("http://127.0.0.1:18765/hermes-demo.html", cmd_out)
            finally:
                if old_env is None:
                    os.environ.pop("CLI_REPORT_DIR", None)
                else:
                    os.environ["CLI_REPORT_DIR"] = old_env

    def test_render_term_auto_width_table_and_bordered_cards(self) -> None:
        md = (
            "### [DONE] Terminal Card Demo\n"
            "> 指标：单测 16/16 PASS | 分数 100.0\n\n"
            "━━ `01 · 对比` ━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "| Metric | Before | After |\n"
            "| :--- | ---: | ---: |\n"
            "| Latency | 120 | 74 |\n"
            "| Memory | 256 | 210 |\n\n"
            "| ⚠ WARNING · 边界风险 |\n"
            "| :--- |\n"
            "| Check boundary condition. |\n\n"
            "```diff\n"
            "- old_call()\n"
            "+ new_call()\n"
            "```\n\n"
            ":::details Build Info\n"
            "rc=0\n"
            ":::\n"
        )
        plain = render_term.render_markdown_to_terminal(md, width=90, use_color=False)
        self.assertIn("╭─ ⚠ WARNING", plain)
        self.assertIn("╭─ diff", plain)
        self.assertIn("- old_call()", plain)
        self.assertIn("╭─ ▸ Build Info", plain)
        self.assertIn("▓ Before", plain)
        self.assertIn("█ After", plain)
        self.assertIn("╰─", plain)
        self.assertIn("█", plain)  # inline Unicode hbars chart
        html_out = render_html.render_markdown_to_html(md)
        self.assertIn("callout-card callout-warning", html_out)
        # Verify the compact table does NOT pad out to full 90-col width
        table_top = [l for l in plain.splitlines() if l.startswith("╭") and "┬" in l][0]
        self.assertLess(render_term.display_width(table_top), 50)

    def test_render_term_wraps_long_diff_escaped_pipes_and_zero_bar(self) -> None:
        long_line = "+ " + ("x" * 160) + "TAILMARKER"
        md = (
            "### [DONE] Wrap & Escape Check\n\n"
            "| Metric | Before | After | Status |\n"
            "| :--- | ---: | ---: | :---: |\n"
            "| `a | b` | 100 | 0 | good |\n"
            "| p50 \\| slow | 50 | 25 | good |\n\n"
            "```diff\n"
            f"{long_line}\n"
            "```\n"
        )
        plain = render_term.render_markdown_to_terminal(md, width=80, use_color=False)
        self.assertIn("TAILMARKER", plain)
        self.assertIn("│ a | b", plain)
        self.assertIn("│ p50 | slow", plain)
        # Zero-value After bar must not draw filled block for 0
        after_line = [l for l in plain.splitlines() if "0" in l and "After" not in l and "█" not in l]
        self.assertTrue(len(after_line) > 0)


if __name__ == "__main__":
    unittest.main()
