# personalAI

个人 AI Agent Skill 全生命周期工程仓库（遵循 [`agentskills.io`](https://agentskills.io/specification) 开放标准），集成 **4 个正交 Meta Skills 工作流 + 独立本地/CI 验证闸门引擎（`tools/skill-gate`）+ 核心认知 Skill**，原生面向 **Hermes / Antigravity (`agy`) / `omp`** 多端加载。

---

## 仓库目录结构

```text
personalAI/
├── skills/                             # 1层扁平 Skill 资产（全员通过 skill-gate Grade A）
│   ├── skill-triage/                   # Stage 1: Compare-First 查重 + 5形态分类 + 5维打分 + 8项决策报告
│   ├── skill-author/                   # Stage 2: 脚手架 + 渐进式披露 + TDD压测 + 隐私隔离封装
│   ├── skill-retro/                    # Stage 4a: 会话经验挖掘 + 5类失败归因 + 回归驱动自愈
│   ├── skill-hygiene/                  # Stage 4b: 遥测僵尸检测 + 碰撞消歧 + 膨胀瘦身 + 过时淘汰
│   ├── prompt-backfill/                # 核心认知 Skill: 10条盲区补全（第一性原理/重定义/对抗审查）
│   └── cli-report/                     # Hermes & AGY 零污染最终汇报协议 + 终端/离线 HTML 渲染链
├── workflows/
│   └── skill-lifecycle.md              # 完整生命周期 SOP、状态机与防过度元化铁律
├── docs/
│   ├── multi-agent-sync.md             # Hermes / agy / omp 加载映射与私有 Overlay 隔离规范
│   ├── initial-skill-gate-prompt-backfill-design.md  # 初始底座与 prompt-backfill 架构设计文档
│   ├── 4-stage-meta-skill-design.md    # 4-Stage Meta-Skill 生命周期架构设计文档
│   ├── cli-report-design.md            # cli-report 零污染最终汇报架构设计文档
│   └── review-2026-12-21.md            # 全提交审查报告 + cli-report A/B 实测
├── tools/
│   └── skill-gate/                     # 独立零依赖 L1-L4 本地闸门与 CI 评估引擎
├── scripts/
│   └── sync_skills.sh                  # 一键软链同步至 Hermes / agy / omp
├── .claude-plugin/
│   └── marketplace.json                # 插件包分组（personal-meta-workflow + personal-core-skills）
├── .githooks/
│   └── pre-commit                      # 本地提交硬闸门（单测 + Tier 1/2/3）
├── .github/workflows/
│   └── skill-gate.yml                  # GitHub Actions CI（Node 24 原生 v7，全绿 0 警告）
└── .skill-gate.json                    # 评分权重、阈值与私有/NDA 防泄密词表
```

---

## 快速上手

### 1. 启用本地 Git 提交闸门
```bash
git config core.hooksPath .githooks
```
每次提交触及 `skills/**` 或 `tools/skill-gate/**` 时，钩子会导出**暂存区快照**并自动执行：对应单测（`tools/skill-gate/tests` 与改动 Skill 的 `tests/`）→ Tier 1 静态/安全/隐私与全库碰撞阻断（`check-repo --strict --fail-on-collision`）→ Tier 2 双语触发路由（`--repo skills --min-f1 0.85`）→ Tier 3 行为回放 Skill Lift 验证（`--runs 3 --k 3 --min-lift 0.10`）。私有词表可放在本地 `.gitignore` 的 `skill-gate.local.json` 中自动合并生效。

### 2. 同步到本机 Hermes / Antigravity (`agy`) / `omp`
```bash
./scripts/sync_skills.sh              # 默认软链到 ~/.agents/skills/ 与 ~/.hermes/skills/
./scripts/sync_skills.sh --dry-run    # 先预览，不改动文件
```
详细路径映射与 `$SKILL_OVERLAY_DIR` 私有 Overlay 隔离方法见 [`docs/multi-agent-sync.md`](docs/multi-agent-sync.md)。

### 3. 日常使用生命周期工作流
详见完整 SOP：[`workflows/skill-lifecycle.md`](workflows/skill-lifecycle.md)

| 场景 | 使用哪个入口 | 关键确定性工具 |
| :--- | :--- | :--- |
| 想到一个新点子，判断值不值得做 Skill | `skill-triage` | `skills/skill-triage/scripts/triage_score.py` |
| 立项通过后正式起草/重构 Skill | `skill-author` | `skills/skill-author/scripts/scaffold_skill.py` |
| 提交前体检、跨库碰撞检测、路由/行为评测 | `tools/skill-gate` | `tools/skill-gate/skill-gate check-repo / route-eval / eval` |
| 会话结束沉淀经验，或 Skill 失败后归因修复 | `skill-retro` | `skills/skill-retro/scripts/check_retro_output.py` + `decision_log.py` |
| 定期体检清理僵尸/膨胀/重叠/过时 Skill | `skill-hygiene` | `skills/skill-hygiene/scripts/usage_audit.py` |

---

## 质量现状与实测

最近一次全提交审查与 cli-report 的 A/B 实测见 [`docs/review-2026-12-21.md`](docs/review-2026-12-21.md)。

| 指标 | 结果 |
| :--- | :--- |
| 审查范围 | 5 个提交（`a292cfa` / `c9b4602` / `a1a58c8` / `25ffdf3` / `648dece`） |
| 单测总量 | `skill-gate` 10 + `prompt-backfill` 6 + triage 10 + author 8 + retro 12 + hygiene 9 + cli-report 29（合计 84） |
| cli-report A/B | baseline 51.0% → with-skill 96.7%（8 用例 × 3 次，7 维客观评分） |
| A/B 延迟代价 | system 前缀 +15.7×，中位耗时 11.84s → 62.02s |
| 已闭环缺陷 | `sync_skills.sh` 语法、`--strict` 退出码不一致、`--force` 残留、`--now` 未透传、五维未重算、KPI 绕过、窄终端溢出、Tier 2 误路由 |
| Tier 2 路由 | 6 个技能全部 F1 1.000（修复前 `cli-report` 0.938、`prompt-backfill` 0.933） |
| 待处理缺陷 | 双语注入规则、原始 C1 字节、Windows 路径校验、marketplace 分组隔离 |

> A/B 测的是**提示词契约一致性**：baseline 臂被限制为不能运行工具，其分数不代表真实在线收益，实际差距应小于表中数值。

---

## 多端远程安装
- **多端 CLI (`skills.sh`)**：`npx skills add zhangkeming0/personalAI`
- **Hermes Tap**：`hermes skills tap add zhangkeming0/personalAI`
- **Claude Code Marketplace**：`/plugin marketplace add zhangkeming0/personalAI`
