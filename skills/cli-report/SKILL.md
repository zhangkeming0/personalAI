---
name: cli-report
description: >-
  Use in Hermes and AGY (Antigravity CLI) when delivering a structured final
  completion report, summary card, verification scorecard, before/after table, or
  offline HTML report with Mermaid/SVG charts. 用于 Hermes 与 AGY 终端任务收尾汇报、
  验收矩阵、前后对比表与离线 HTML 报告。Do NOT trigger in OMP (keep OMP native
  reporting), simple factual lookups, skill-triage/author/retro/hygiene, or
  prompt-backfill. 不适用于 OMP、简单查询、Skill 治理或盲区补全。
version: 1.0.0
license: MIT
metadata:
  author: zhangkeming0
  category: engineering
  related_skills: [prompt-backfill, skill-author]
---

# CLI Report — 面向 Hermes 与 AGY 的零污染最终汇报协议与渲染工具链

**核心指令**：专为 **`Hermes`** 与 **`AGY`（Antigravity CLI）** 设计（不侵入 `OMP` 原生汇报）。在多步工程任务结束时按 **L0 / L1 / L2 三级分级** 输出 10–20 秒可读懂的高信噪比汇报——模型只产出**纯净 CommonMark/GFM 语义内核**，重任务由确定性脚本采集客观事实并渲染终端真彩卡片或带 Mermaid/SVG 图表的离线 HTML 预览页。

## L0 / L1 / L2 分级边界（防模板疲劳与过度渲染）

| 级别 | 触发条件 | 交付形态 | 硬性约束 |
| :--- | :--- | :--- | :--- |
| **L0 免模板直答** | 纯事实查询、单行命令、概念解释、简单拼写修改（0–1 次工具调用） | 直接回答，**禁止套用任何汇报骨架** | 零额外开销；严禁凑指标或强出卡片 |
| **L1 终端汇报卡（默认）** | 常规代码修改、Bug 修复、排查分析、自动化执行（≥2 步工具调用） | **15–25 行纯净 GFM 汇报卡**（详见下方骨架） | 0 额外工具调用；兼容 `AGY` 与 `Hermes` |
| **L2 结构化交付包** | 改动 ≥5 文件、性能/仿真多组对比、批量回归、架构图交付或需转发他人 | 先跑 `collect_facts.py` 抽表 → 写 `report.md` → 跑 `render_term.py` 或 `render_html.py --serve` | 产物落盘不回流主上下文；Headless/Subagent 自动退化为纯净文本 |

## L1 纯净 GFM 核心骨架（标 ★ 项由确定性脚本验收）

在 `AGY` 与 `Hermes` 中：用 **`━━` 编号分节条作为章节标题栏**，用 **原生彩色 GFM Alerts（`> [!WARNING]` / `> [!IMPORTANT]`）** 突出风险与决策，**仅在真正需要多列对比时使用表格**（避开 `AGY` 强制将小表拉满 100% 屏宽；严禁用单列表格伪装卡片）：

```markdown
### [DONE | PARTIAL | BLOCKED | NEEDS_DECISION] <一句话结论>
> 指标：<耗时 | 改动规模 | 验证结果 | 核心数值，最多 4 项；无则省略>

━━ `01 · 已完成与验证` ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- `<path/to/file>` — <已落盘改动或已执行动作>
- 验证：`<实际命令>` → `PASS/FAIL`（未执行必须显式写 `未验证`）

━━ `02 · 关键发现与对比` ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

| Metric | Before | After | Delta | Status |
| :--- | ---: | ---: | ---: | :---: |
| Latency (ms) | 120 | 74 | -38.3% | good |

> [!WARNING]
> **关键风险**：<具体风险/异常 + 为什么值得关注 + 证据路径:行号>

━━ `03 · 需你拍板与交付物` ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

> [!IMPORTANT]
> 1. **<议题>**：A（推荐：<理由>） vs B（<代价>）（无决策项写「无需人工决策」）

- 离线预览（Ctrl+Click）：`http://127.0.0.1:18765/<slug>.html`
- 下一步：<可直接执行的命令或动作>
```

## 7 条防污染与反幻觉硬契约

1. **★ 禁止状态伪装与事实分层**：存在 `FAIL`、`SKIPPED` 或 `未验证` 项时，标题严禁标 `[DONE]`，必须标 `[PARTIAL]` 或 `[BLOCKED]`；正文必须显式区分**已验证事实**、**推断/归因**、**建议**与**不确定性**，未实测结论不得写成事实。
2. **★ 零原始 ANSI 与零标签泄漏**：模型输出严禁包含原始 ANSI 转义序列（`\x1b[`）或未清洗的推理/工具调用 XML 边界标签。
3. **★ 专有语法零泄漏**：`Hermes` 与 `AGY` 输出统一遵守纯净 GFM，禁止裸写 `:::stats` / `:::cards` 等非通用专有指令。
4. **★ 规范列名数值表桥梁**：对比数据优先采用 `Before / After / Delta`、`Baseline / Patched`、`Check / Status / Detail` 列名，在 `render_term.py` 中自动生成双向 Unicode 条图，在 `render_html.py` 中自动生成纯 SVG 对比图。
5. **★ 指标上限与客观采集**：顶部 KPI 不超过 **4 项**；高频数据/多文件改动优先运行 `scripts/collect_facts.py` 从 `git diff` / CSV / 检查清单抽取客观表格，杜绝手抄失真。
6. **静态前缀保缓存**：汇报规则保持 100% 静态，绝不向系统提示注入终端宽度、主题、图形能力或时间戳；渲染产物 PNG/HTML 严禁自动回读进主会话上下文。
7. **Skill 优先级让位**：当专项领域报告 Skill 主导当前任务时自动让位不套娃；与 `prompt-backfill` 共存时，盲区补全紧贴汇报卡末尾且职责不重叠。

## 按需懒加载参考、适配器资产与私有覆盖层

- **架构设计文档与评审 ADR（四层架构、关键取舍、安全防污染不变量与复现命令）**：见 [`docs/cli-report-design.md`](../../docs/cli-report-design.md)。
- **`Hermes` 与 `AGY` 宿主适配及防污染指南（含安装路径隔离，不侵入 `OMP`）**：见 [`references/host-profiles.md`](references/host-profiles.md)。
- **6 类任务视觉配方与反合理化表（代码、Bug、性能对比、架构设计、自动化批跑、调研）**：见 [`references/task-recipes.md`](references/task-recipes.md)。
- **即用型 `Hermes` 适配器资产**：`assets/hermes-cli-report-widget.mjs`、`assets/hermes-plugin.yaml`、`assets/hermes-cli-report-plugin.py`。
- **私有领域扩展**：若存在 `$SKILL_OVERLAY_DIR/cli-report/overlay.md`，按需加载领域专属指标列名与验收约定；缺失时优雅降级，不报错。

## 确定性工具链与验收（Verification）

全部脚本仅依赖 Python 3 标准库，写入操作均带符号链接拒绝与原子替换保护：

```bash
# 1. 客观事实自动采集（git diff / 数值 CSV / 验收检查 -> 规范 GFM 表）
python3 scripts/collect_facts.py --git-diff HEAD --csv results.csv --check "Unit Tests=PASS:42/42"

# 2. 确定性格式与防污染验收（stdin 输入汇报文本；L0 非目标加 --expect-no-report）
python3 scripts/validate_report.py --host generic < report.md

# 3. 终端真彩卡片渲染（自适应宽度圆角表 + 彩色边框 Card + 双向 Unicode 条图）
python3 scripts/render_term.py report.md

# 4. GitHub Primer 风格离线 HTML 渲染（默认 100% 离线，仅用本地 /vendor/mermaid.min.js；可选 --allow-cdn）
python3 scripts/render_html.py --input report.md --output report.html --serve --slug task-summary

# 5. 本地回环预览中心管理（仅绑定 127.0.0.1，支持 /vendor/mermaid.min.js 离线路由）
python3 scripts/report_server.py ensure

# 6. AGY 零上下文污染 PostInvocation 钩子（优先输出 http://127.0.0.1 可点击链接）
python3 scripts/agy_post_invocation_card.py < hook_event.json

# 7. 单元测试与门禁验收
python3 -m unittest discover -s tests -v
```

- **停止条件**：`validate_report.py` 返回非 0 退出码（如 `DONE` 伪装、ANSI/指令泄漏、KPI 超限）时，必须先修正汇报正文再交付。
