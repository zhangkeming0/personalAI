# CLI Report — 架构设计文档与评审指南（Design Doc & ADR）

本文档记录 `cli-report` Skill 及其配套工具链的设计目标、架构分层、关键取舍（ADR）、安全防污染不变量与可复现验收口径，供外部评审快速审查本批次全部改动。

---

## 1. 背景、目标与严格作用范围

### 1.1 要解决的核心问题
在多步 Agent 任务（代码重构、排障、性能对比、自动化批跑）结束后，终端输出常见三类失效：
1. **读屏效率低**：执行过程与最终结论混杂，用户需回翻大量工具调用日志才能提取结果；
2. **状态失真（自动化偏见）**：长会话上下文衰减后，模型凭记忆手抄改动数/测试结果，甚至在存在未执行或失败项时仍宣称完成；
3. **跨端与上下文污染**：将专有语法、原始 ANSI 或动态环境状态注入全局规则，导致 Prompt Cache 击穿、其他 CLI 裸露源码垃圾或阻塞普通问答。

### 1.2 宿主范围、演进边界与物理隔离
- **目标宿主（仅 2 个）**：**`Hermes`** 与 **`AGY`（Antigravity CLI）**。
- **显式排除（零侵入）**：**`OMP`**（保留其自身原生的 `auto-graph` + `:::` + `colorfulMarkdown` 渲染体验）以及其他共享 `$HOME/.agents/skills/` 的 CLI。
- **分层按需演进**：L0/L1 保持零脚本开销（仅纯净 GFM 骨架），L2 渲染与本地预览中心（HTML/SVG/Mermaid/dot + `127.0.0.1` 预览 Hub + `Hermes`/`AGY` 适配器）均按需求逐步演进并完全解耦为可选工具，未触发 L2 时不会引入任何运行时负担。
- **隔离机制**：[sync_skills.sh](../scripts/sync_skills.sh) 对 `cli-report` 做物理分流，**绝不写入 `$HOME/.agents/skills/`**，仅安装至：
  - `AGY` 独占路径：`$HOME/.gemini/config/skills/cli-report`
  - `Hermes` 独占路径：`$HERMES_HOME/skills/software-development/cli-report`、`$HERMES_HOME/tui-widgets/cli-report.mjs`、`$HERMES_HOME/plugins/cli-report/`（插件需显式执行 `hermes plugins enable cli-report` 激活）

---

## 2. 总体架构（四层解耦）

```mermaid
flowchart TD
    S["客观事实源<br/>git diff / 数值 CSV / 检查项"] --> CF["Layer 2 · collect_facts.py<br/>自动抽取规范 GFM 表格"]
    CF --> MD["Layer 1 · 纯净 GFM 语义内核<br/>L0/L1/L2 分级 + 01/02/03 分节 + GFM Alerts"]
    MD --> VAL["validate_report.py<br/>防状态伪装 / 零 ANSI / 零专有指令泄漏"]
    MD --> RT["Layer 3a · render_term.py<br/>CJK 宽字符对齐 + 24-bit 圆角表/卡片 + 双向条图"]
    MD --> RH["Layer 3b · render_html.py<br/>GitHub Primer 网页 + 纯 SVG 图 + Mermaid/dot"]
    RH --> HUB["report_server.py (127.0.0.1)<br/>本地 Ctrl+Click 预览中心 + /vendor/mermaid.min.js"]
    HUB --> L4A["Layer 4 · AGY PostInvocation Hook<br/>metadata.user_markdown (0 Token 上下文污染)"]
    HUB --> L4B["Layer 4 · Hermes Widget & Plugin<br/>/cli-report 热加载看板 + transform_llm_output"]
```

### 各层职责与文件清单

| 层级 | 模块文件 | 核心职责 |
| :--- | :--- | :--- |
| **L1 协议与参考** | `skills/cli-report/SKILL.md`、`references/host-profiles.md`、`references/task-recipes.md`、`docs/cli-report-design.md` | L0/L1/L2 触发边界、7 条防污染硬契约、6 类任务视觉配方、私有 `$SKILL_OVERLAY_DIR` 挂载点与架构设计文档 |
| **L2 采集与门禁** | `scripts/collect_facts.py`、`scripts/validate_report.py` | 消除模型手抄幻觉（`git diff --numstat`、CSV 自动计算 `Before/After` `Delta%`、验收表）；确定性拦截 `DONE` 伪装、ANSI、XML 泄漏与 KPI 超限 |
| **L3 终端与网页渲染** | `scripts/render_term.py`、`scripts/render_html.py`、`scripts/report_server.py` | 零第三方依赖双端渲染：终端侧内容自适应圆角表 + 彩色边框卡片 + 双向 Unicode 条图；网页侧 GitHub Primer 浅/深主题 + 自适应表 + 卡片 Alert + 纯 SVG Auto-Graph + Mermaid v11 本地离线渲染（缩放/源码切换/主题联动）+ Graphviz `dot` 内联 SVG + `127.0.0.1` 预览 Hub |
| **L4 宿主适配** | `scripts/agy_post_invocation_card.py`、`assets/hermes-cli-report-widget.mjs`、`assets/hermes-plugin.yaml`、`assets/hermes-cli-report-plugin.py` | 通过 `$CLI_REPORT_DIR/latest.json` 与 `index.json` 解耦通信；`AGY` 利用 `metadata.user_markdown`（`systemMessage: ""`，0 Token 上下文注入）；`Hermes` 提供 0-Token 热加载 `/cli-report` 看板与可选 CLI-only 链接追加插件 |
| **评测与分发** | `evals/{triggers,evals,replay}.json`、`tests/test_cli_report.py`、`scripts/sync_skills.sh`、`.claude-plugin/marketplace.json` | 完整单元测试套件 + `skill-gate` Tier 1/2/3 全自动门禁 + 物理隔离同步脚本 |

---

## 3. 关键架构取舍记录（ADR）

| 决策项 | 采用方案 | 被否决方案及原因 |
| :--- | :--- | :--- |
| **模型输出契约** | **纯净 GFM 语义内核**（L0 豁免、L1 默认 15–25 行、L2 按需升级） | **强制每轮输出 `report.json` + Stop Hook 拦停**：对普通问答造成明显延迟与 Token 税，且易引发 Stop 循环阻塞日常交互 |
| **`AGY` 聊天流卡片形态** | **`━━ 01/02/03` 分节标题栏 + 原生彩色 GFM Alerts**；避免 2 列短表 | **用 1 列表格在 `AGY` 对话流中伪装矩形卡片**：实测 `AGY` TUI 会将所有 Markdown 表格强制拉满 100% 屏宽，1 列表格视觉远差于原生彩色 Alert，已明确否决 |
| **终端真彩卡片与自适应表** | 独立 `scripts/render_term.py`（CJK 感知宽度、圆角矩形框、双向对比条） | **在模型正文直接输出原始 ANSI 转义码**：会被宿主 TUI 转义或破坏复制粘贴、Headless JSON 与子 Agent 交接 |
| **WSL2 / 终端点击打开 HTML** | **回环 `127.0.0.1:<port>` 本地静态预览 Hub**（`--serve` 自动发布并打印 `http://127.0.0.1:...`） | **仅输出 `file:///...` 路径**：Windows Terminal 会拦截 `file://` 且 Windows 浏览器不识别 WSL Linux 根路径 |
| **网页端 Mermaid 渲染** | **默认 100% 离线（仅加载本地 `/vendor/mermaid.min.js`，可选 `--allow-cdn` 开启回退），断网优雅保留源码**；源码用 OWASP 安全 JSON 序列化存 `<script type="application/json">` 并以 `JSON.parse` 还原 | **默认外链 CDN 或直接将 3.5 MB JS 内联 / 原始 `<div class="mermaid">`**：默认外链违反离线隐私承诺；内联使每份 HTML 膨胀数 MB；原始 `<div>` 或弱 `<script>` 转义易被 `</SCRIPT>` 逃逸或破坏源码 |
| **第三方依赖策略** | **全套脚本 100% Python 3 标准库**（外部渲染仅可选探测已装 `dot` / `plantuml`） | **强依赖 `rich` / `jinja2` / `playwright`**：抬高多机环境部署与 CI 维护成本 |

---

## 4. 安全、隐私与防污染不变量（评审检查清单）

1. **Prompt Cache 保护**：`SKILL.md` 与参考文档 100% 静态；绝不向系统提示注入终端宽度、主题色、图形能力或时间戳；HTML/图片产物不回流主会话上下文。
2. **低/零上下文污染宿主适配**：
   - `AGY` `agy_post_invocation_card.py` 严格输出 `systemMessage: ""` + `metadata.user_markdown`（模型收到 0 Token），具备 L0（`invocationNum < 2`）/CI/Subagent 自动静默、300s 报告新鲜度校验与 100 条有界状态去重；
   - `Hermes` `hermes-cli-report-widget.mjs` 通过 `/cli-report` 提供严格 0 Token 历史看板；可选插件 `hermes-cli-report-plugin.py` 严格校验 `platform in {"cli", "tui"}`（匹配 `turn_finalizer.py` `response_text` 参数契约），在 120s 新鲜窗口内追加 1 行 URL（不破坏 Prompt Cache 前缀，但追加文本会随当前助手消息持久化，追求严格 0 Token 历史可仅用 Widget）。
3. **文件系统安全**：所有写文件操作均先检查 `Path.is_symlink()` 拒绝覆盖符号链接，并通过同目录 `tempfile.mkstemp` + `os.chmod`（遵循进程 umask，`.server.pid` 保持 `0o600`）+ `os.replace` 原子落盘。
4. **本地 HTTP 安全与并发安全**：`report_server.py` 硬编码绑定 `127.0.0.1`（校验端口 `1..65535`），`/healthz` 返回 `{"ok": true, "service": "cli-report-hub", "port": ..., "dir": ...}` 供 `is_server_healthy(port, expected_dir=...)` 检测目录漂移并在目录不匹配时安全重启；`publish_report()` 通过 `fcntl.flock`（`.index.lock`）保护 `index.json`/`latest.json` 并发更新；所有读取路径在 `resolve()` **之前**显式拒绝 `is_symlink()` 并校验 `relative_to(root)`，仅放行白名单路由，附加 `X-Content-Type-Options: nosniff` 与 `Cache-Control: no-store`。
5. **命令执行与 XSS 安全**：全程零 `shell=True`；`collect_facts.py` 拒绝以 `-` 开头的 `git` ref 防参数注入；`render_html.py` 对所有正文、标题、表格单元格与代码块做 `html.escape` 并先保护行内 `` `code` `` 片段，仅放行安全协议链接（拒绝 `//` 协议相对 URL），对 `dot`/`PlantUML` 生成的 `compiled_svg` 执行 XML 清洗（剥离 `<script>`/`<foreignObject>`/`on*` 事件与 `javascript:`/`vbscript:`/`data:` URI），Mermaid 使用 `securityLevel: "strict"`、OWASP 安全 `<script type="application/json">` 序列化与纯 `textContent` 错误展示。
6. **公开仓库隐私合规**：零本机绝对路径、零内部引擎代号、零凭据；私有领域规则通过 `$SKILL_OVERLAY_DIR/cli-report/overlay.md` 运行时解耦。

---

## 5. 评审复现验收命令

评审者可在仓库根目录直接执行以下命令，2 秒内复现全部确定性验收：

```bash
# 1. 包结构与孤儿文件检查
python3 skills/skill-author/scripts/scaffold_skill.py --verify-bundle skills/cli-report

# 2. 全量单元测试（涵盖校验、采集、终端渲染、HTML/Mermaid/dot、HTTP 回环、AGY/Hermes 适配器）
python3 -m unittest discover -s skills/cli-report/tests -v

# 3. JS 语法检查（Hermes TUI Widget）
node --check skills/cli-report/assets/hermes-cli-report-widget.mjs

# 4. skill-gate Tier 1 / Tier 2 / Tier 3 门禁
./tools/skill-gate/skill-gate check skills/cli-report --config .skill-gate.json --visibility public --strict
./tools/skill-gate/skill-gate route-eval skills/cli-report --repo skills --min-f1 0.85
./tools/skill-gate/skill-gate eval skills/cli-report --replay skills/cli-report/evals/replay.json --runs 3 --k 3 --min-lift 0.10
./tools/skill-gate/skill-gate check-repo skills --config .skill-gate.json --visibility public --min-score 75 --strict --fail-on-collision
```
