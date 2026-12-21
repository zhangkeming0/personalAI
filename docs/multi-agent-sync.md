# 多端加载与私有 Overlay 指南（Hermes / Antigravity `agy` / `omp`）

`personalAI` 作为唯一的 Git 事实来源（Source of Truth），通过轻量软链脚本 `./scripts/sync_skills.sh` 向你本机的三大主力 Agent 同步全部脱敏通用 Skill，同时将高度敏感的个人/公司上下文彻底隔离在本地私有 Overlay 目录中。

---

## 1. 三大 Agent 的本地 Skill 加载路径映射

| Agent 运行时 | 本地 Skill 目录 | 组织形式 | 同步方式 |
| :--- | :--- | :--- | :--- |
| **Hermes Agent** | `~/.hermes/skills/<category>/<skill-name>` | 按类别子目录自动递归发现 `SKILL.md` | 仅解析 frontmatter 中的 `category`：`meta-skill-workflow` 软链至 `~/.hermes/skills/meta-workflow/<name>`，其余软链至 `~/.hermes/skills/software-development/<name>` |
| **Antigravity (`agy`)** | `~/.agents/skills/<skill-name>`（通用）与 `~/.gemini/config/skills/<name>`（`AGY` 独占） | 1 层扁平目录 | 通用 Skill 软链至 `~/.agents/skills/`；仅限 `AGY`/`Hermes` 的专用 Skill（如 `cli-report`）分流至 `~/.gemini/config/skills/`，不污染 `omp` |
| **`omp` (oh-my-pi)** | `~/.agents/skills/<skill-name>`（默认共享标准目录，亦支持 `~/.omp/agent/skills/`） | 1 层扁平目录 | 默认通过 `~/.agents/skills/` 自动共享通用 Skill；如需独立挂载 `~/.omp/agent/skills/` 可传 `--with-omp-dir` |
| **Codex / Claude Code（可选）** | `~/.codex/skills/`、`~/.claude/skills/` | 1 层扁平目录 / Marketplace | 分别通过 `--with-codex`、`--with-claude` 显式开启，或直接使用 `.claude-plugin/marketplace.json` |

---

## 2. 一键同步命令

```bash
# 默认软链模式（推荐：修改 personalAI/skills 立即对 Hermes / agy / omp 生效）
./scripts/sync_skills.sh

# 先预览将创建哪些软链，不改动磁盘
./scripts/sync_skills.sh --dry-run

# 同时显式软链到 ~/.omp/agent/skills、~/.codex/skills 与 ~/.claude/skills
./scripts/sync_skills.sh --with-omp-dir --with-codex --with-claude

# 拷贝模式（默认拒绝覆盖已有非软链目录；确认覆盖需显式追加 --force）
./scripts/sync_skills.sh --copy --force
```

---

## 3. 私有领域 Overlay 隔离规范（严禁提交 GitHub）

任何包含公司内部代码库标识、本机绝对路径、个人知识库目录或私密决策记录的扩展文件，**一律不进入 `personalAI` Git 仓库**，统一存放在本地目录并通过环境变量 `$SKILL_OVERLAY_DIR` 挂载：

```bash
# 建议写入 ~/.bashrc 或 ~/.zshrc
export SKILL_OVERLAY_DIR="$HOME/.hermes/private-overlays"
```

目录布局示例：
```text
$SKILL_OVERLAY_DIR/
└── prompt-backfill/
    ├── eda-instantiation.md     # 特定工程/仿真器领域实例化查表
    ├── vault-audit-order.md     # 个人知识库全库审计步骤与误报陷阱
    └── personal-heuristics.md   # 个人回答准则与王牌指令排序
```

- 在公开/私有 Git 提交与 CI 阶段，公开 `.skill-gate.json` 仅保留通用阈值与权重，个人/企业私密词表放入已 `.gitignore` 的本地 `skill-gate.local.json`（或通过环境变量 `SKILL_GATE_PRIVATE_CONFIG` 指定），配合 `PRIV001` 路径扫描自动拦截意外混入仓库的本机路径与私有词表。
- 若在全新机器上不存在 `$SKILL_OVERLAY_DIR`，通用 Skill 会自动优雅降级，仅运行核心规则，不报错、不捏造私有上下文。
