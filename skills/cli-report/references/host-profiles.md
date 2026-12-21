# Hermes 与 AGY 宿主适配指南（Host Profiles & Anti-Pollution）

本 Skill **仅适配 `Hermes` 与 `AGY`（Antigravity CLI）**，通过安装路径物理隔离，确保完全不触碰、不干扰 `OMP` 的原生汇报能力（不写入所有 CLI 共享的 `$HOME/.agents/skills/` 目录）。

---

## 1. 宿主能力与路径隔离矩阵

| 宿主 CLI | 安装路径（严格隔离） | 原生视觉与增强机制 | 严禁触碰的污染红线 |
| :--- | :--- | :--- | :--- |
| **`AGY`** (`Antigravity CLI`) | `$HOME/.gemini/config/skills/cli-report`（`AGY` 独占发现路径） | 原生 Mermaid v11 + 彩色 GFM Alerts + `/artifact` 持久化 + `PostInvocation` **`metadata.user_markdown`**（`systemMessage: ""` 实现 **0 Token 模型污染**） | 禁止强设 Sixel（仅支持 Kitty/iTerm2）；避免 2 列短表被强制 100% 铺满屏宽；禁止用单列表格伪装卡片 |
| **`Hermes`** (`hermes-agent`) | `$HERMES_HOME/skills/software-development/cli-report` | `$HERMES_HOME/tui-widgets/cli-report.mjs` 热加载看板（`/cli-report`，内置 `hbars` 纯 Unicode 条图，严格 0 Token 历史）+ 可选 `transform_llm_output` 链接插件 + `/cli-report-url` | 禁止输出 `\033[K`（`prompt_toolkit` 下泄漏为 `?[K`）；严格限定 `platform in {"cli", "tui"}`，跳过 Gateway/无 platform/L0 短答 |
| **`OMP`**（显式排除） | **不安装、不软链** | 保持 `OMP` 自身的 `auto-graph` + `:::` + `colorfulMarkdown` 原生体验，零干预 | 严禁将 `cli-report` 放入 `$HOME/.agents/skills/` |

---

## 2. `AGY` 零上下文污染 `PostInvocation` 钩子配置

`AGY` 的 `PostInvocation` 钩子通过 `metadata.user_markdown` 向终端用户内联展示 Markdown 摘要卡，同时把 `systemMessage` 置为空字符串 `""`，确保**模型后续上下文增加 0 Token**、不击穿 Prompt Cache。

按需在工作区 `.agents/hooks.json` 或全局配置中挂载（指向随 Skill 分发的 `scripts/agy_post_invocation_card.py`）：

```json
{
  "cli-report-card": {
    "enabled": true,
    "PostInvocation": [
      {
        "type": "command",
        "command": "python3 ./scripts/agy_post_invocation_card.py",
        "timeout": 5
      }
    ]
  }
}
```

**防污染与防抖机制（已内置于 `scripts/agy_post_invocation_card.py`）**：
- **L0 与非交互静默**：仅当 `invocationNum >= 2` 且存在 300 秒内新鲜报告时才注入；当 `CI` 为真值（`1`/`true`/`yes`/`on`）、设置 `AGY_SUBAGENT`、事件含 `isSubagent: true` 或 `rootConversationId != conversationId` 时自动静默返回 `{}`；
- **优先可点击链接**：匹配 `$CLI_REPORT_DIR/latest.json` 时优先输出 `http://127.0.0.1:<port>/<slug>.html`（WSL2 + Windows Terminal 支持直接 `Ctrl+Click`）；
- **按会话有界去重**：状态记录在 `artifactDirectoryPath/scratch/.cli_report_state.json`，按 `conversationId` + 报告 mtime 幂等去重，并将状态条目上限控制在 100 条以内防无限增长。

---

## 3. `Hermes` 适配器挂载

- **Skill**：软链至 `$HERMES_HOME/skills/software-development/cli-report`。
- **热加载 TUI 看板（`/cli-report`）**：将 `assets/hermes-cli-report-widget.mjs` 软链至 `$HERMES_HOME/tui-widgets/cli-report.mjs`（~300ms 自动热加载，内置 `hbars` 纯 Unicode 条图与可点击本地预览链接，**严格 0 Token 对话历史污染**）。
- **轻量插件（`transform_llm_output` + `/cli-report-url`）**：将 `assets/hermes-plugin.yaml` 链接至 `$HERMES_HOME/plugins/cli-report/plugin.yaml`，`assets/hermes-cli-report-plugin.py` 链接至 `$HERMES_HOME/plugins/cli-report/__init__.py`。非内置插件安装后需显式执行 **`hermes plugins enable cli-report`** 才会加载。
  - **上下文与持久化说明**：`transform_llm_output` 在 `Hermes` `turn_finalizer` 持久化当前助手消息之前执行——它不会修改系统提示词或破坏 Prompt Cache 前缀，但追加的那 1 行本地链接（约 12 tokens）会随本轮回复一起写入会话历史。若要求绝对 0 Token 历史零改动，请仅使用 `/cli-report` TUI 看板或 `/cli-report-url` 命令，不启用该插件。
  - **平台门控**：回调严格要求 `platform in {"cli", "tui"}` 且仅对 120 秒内的新鲜报告追加一次，自动跳过 `platform` 缺失、Gateway 通道与短答。

---

## 4. 终端渲染与本地 `Ctrl+Click` 预览中心

- **终端真彩预览**：在任意 shell 或分屏执行 `python3 scripts/render_term.py report.md`，直接输出 24-bit 真彩圆角卡片、严格内容自适应宽度圆角表格与双向 `Before/After` Unicode 对比条图。
- **网页 `Ctrl+Click` 离线预览**：执行 `python3 scripts/render_html.py --input report.md --output report.html --serve` 自动发布至 `$CLI_REPORT_DIR` 并拉起仅绑定 `127.0.0.1`（默认端口 `18765`，可通过 `CLI_REPORT_PORT` 覆盖）的静态预览中心；将 `mermaid.min.js` 缓存至 `$CLI_REPORT_DIR/vendor/mermaid.min.js` 后，网页端所有 Mermaid 架构/时序/状态机图均可 **100% 离线**矢量渲染并支持缩放与亮/暗主题切换。默认严格零外部请求；仅当显式传入 `--allow-cdn` 时才允许在本地脚本缺失时回退 CDN。
- **Headless / Subagent 自动静默**：在 CI、子 Agent（`AGY_SUBAGENT` / `isSubagent` / `rootConversationId != conversationId`）及非交互平台下自动静默，仅保留纯净文本或 JSON。
