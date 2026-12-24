# `personalAI` Skill 全生命周期工程工作流（SOP & 架构指南）

本文档定义了 `personalAI` 仓库中 **Agent Skill 从需求发现、立项评估、封装压测、门禁验证到复盘自愈与过时淘汰** 的完整闭环工作流。

核心目标：**管理 AI 系统的「复杂度预算」**——让真正有复利价值的方法论沉淀为高质量、可验证的 Skill，同时坚决拦截「一次性需求 / 通用常识 / 过时包袱」污染 Agent 上下文与路由精度。

---

## 1. 整体架构：4 元技能 + 1 确定性闸门 + 1 认知核心

```mermaid
flowchart TD
    Need["痛点 / 新需求 / 会话反复纠正"] --> Triage["Stage 1: skill-triage<br/>查重 + 5形态分类 + 5维25分 + 决策报告"]
    Triage -->|"Compare-First 命中已有"| Author["Stage 2: skill-author<br/>脚手架 + 渐进式披露 + TDD压测 + 隐私隔离"]
    Triage -->|"<=12分 / 命中不值得信号 / 形态为 Prompt·MCP·Memory"| Stop["Reject / Use Non-Skill<br/>给出替代方案，终止建设"]
    Triage -->|"13-17分 Prototype"| Trial["低成本对照试跑<br/>(3-5 真实案例有/无指令对比)"]
    Trial -->|"无明显增益"| Stop
    Trial -->|"差异明显"| Author
    Triage -->|">=18分 且 0 否决 Build"| Author

    Author --> Gate["Stage 3: tools/skill-gate<br/>Local pre-commit + GitHub Actions CI<br/>Tier 1 静态安全隐私 · Tier 2 双语路由碰撞 · Tier 3 行为增益"]
    Gate -->|"不通过（打回）"| Author
    Gate -->|"全绿合并 + sync_skills.sh"| Prod["生产运行<br/>Hermes · Antigravity (agy) · omp"]

    Prod -->|"复杂会话结束 / 输出出错被纠正"| Retro["Stage 4a: skill-retro<br/>经验挖掘(回流Triage) · 5类失败归因(先补回归测试再修)"]
    Prod -->|"月度 / 每新增5个Skill"| Hygiene["Stage 4b: skill-hygiene<br/>僵尸清理 · 碰撞消歧 · 膨胀瘦身 · 过时淘汰"]

    Retro -->|"新候选提案"| Triage
    Retro -->|"旧Skill根因修订单"| Author
    Hygiene -->|"瘦身 / 合并"| Author
    Hygiene -->|"归档淘汰"| Archive["移出活跃目录 / 标记废弃"]
```

### 资产职责矩阵（正交分工，禁止越权）

| 组件 | 类型 | 唯一职责 | 严禁越权做的事 | 确定性脚本 |
| :--- | :--- | :--- | :--- | :--- |
| **[`skill-triage`](../skills/skill-triage/SKILL.md)** | Meta Skill | 查重、能力形态分类、5 维打分、8 项建设决策报告 | 严禁在立项阶段直接起草 `SKILL.md` | `triage_score.py` |
| **[`skill-author`](../skills/skill-author/SKILL.md)** | Meta Skill | 脚手架生成、触发器先行、渐进式披露、反合理化表、隐私隔离 | 严禁未经 `triage`/`retro` 审批擅自新建 | `scaffold_skill.py` |
| **[`tools/skill-gate`](../tools/skill-gate/README.md)** | CLI + CI 闸门 | L1 规范/安全/隐私 + L2 链接/AST/双语路由/碰撞 + L4 行为 Skill Lift & `pass^k` | 强制自报 Proof Boundary，不冒充更高级别证明 | `skill-gate` |
| **[`skill-retro`](../skills/skill-retro/SKILL.md)** | Meta Skill | 模式 A：会话经验挖掘提候选；模式 B：5 类失败归因 + 回归驱动修复 | 严禁跳过 `skill-triage` 直接建新 Skill；严禁不写失败回归用例直接改规则 | `check_retro_output.py` |
| **[`skill-hygiene`](../skills/skill-hygiene/SKILL.md)** | Meta Skill | 全库体检：僵尸识别、碰撞消歧、上下文膨胀瘦身、模型升级后过时淘汰 | 严禁凭主观感觉删除，必须基于 `skill-gate` + 遥测数据 | `usage_audit.py` |
| **[`prompt-backfill`](../skills/prompt-backfill/SKILL.md)** | 核心认知 Skill | 决策/设计/排障/复盘类提问的 1–3 维盲区补全（覆盖第一性原理、重定义、对抗审查） | 严禁在纯事实查询上误触发 | `check_backfill_output.py` |

---

## 2. 四阶段标准操作流程（SOP）

### Stage 1：立项闸门（`skill-triage`）
1. **触发时机**：想到一个「要不要做成 Skill」的新点子，或收到 `skill-retro` 提交的候选提案。
2. **执行动作**：
   - 先做 **Compare-First 查重**：检查 `skills/` 与本机已安装 Skill 是否能直接复用或 `patch`。
   - 对 5 形态分类：**Prompt / Skill / Tool·MCP / Workflow / Memory·RAG**。
   - 运行确定性算分脚本防 AI 讨好式抬分：
     ```bash
     python3 skills/skill-triage/scripts/triage_score.py \
       --freq 4 --stability 4 --gap 4 --cost 4 --audience 3 \
       --gap-evidence "无 Skill 时模型会跳过基线采集直接拍脑袋改并发"
     ```
   - 产出标准 8 项《Skill 建设决策报告》；若为 `Prototype`（13–17 分），必须先用 3–5 个真实案例在对话里做有/无指令对照，差异不明显直接 `Reject`。

### Stage 2：工程化封装（`skill-author`）
1. **触发时机**：拿到 `skill-triage` 的 `Build` / `Patch Existing` 结论，或 `skill-retro` 的根因修订单。
2. **执行动作**：
   - 使用脚手架初始化目录，确保天然符合 `agentskills.io` 与 `skill-gate` 规范：
     ```bash
     python3 skills/skill-author/scripts/scaffold_skill.py my-new-skill --output-dir skills/
     ```
   - **触发器先行**：写清中英双语正触发词 + 显式负触发边界（≤ 180 tokens），同步写 `evals/triggers.json`。
   - **规则代码化**：正文压在 < 350 行 / < 5,000 tokens，所有确定性计数/格式/校验规则落进 `scripts/` 并在正文标 `★`；私密/NDA/本机路径隔离到 `$SKILL_OVERLAY_DIR`。
   - **TDD 压测与反合理化表**：为易偷懒/讨好的纪律条款补齐压测用例与反合理化表。

### Stage 3：本地闸门与 CI 验收（`tools/skill-gate`）
1. **本地一键验证**（`git commit` 时 `.githooks/pre-commit` 对**暂存区快照**自动触发完全一致的阈值，含全库碰撞阻断、对应单测与 Tier 1–3）：
   ```bash
   # 1. 全库静态/安全/隐私 + 跨技能碰撞检测（公开模式硬拦截私密路径与可选本地 denylist）
   ./tools/skill-gate/skill-gate check-repo skills --config .skill-gate.json --visibility public --min-score 75 --strict --fail-on-collision

   # 2. 跨库竞争双语触发路由精度（离线 TF-IDF 代理指标，必传 --repo skills）
   ./tools/skill-gate/skill-gate route-eval skills/<name> --repo skills --min-f1 0.85

   # 3. 确定性行为增益与负迁移评测（离线回放回归夹具，或接本地真实模型 --runner-cmd）
   ./tools/skill-gate/skill-gate eval skills/<name> --replay skills/<name>/evals/replay.json --runs 3 --k 3 --min-lift 0.10
   ```
   > **证明边界**：离线 `route-eval` 与 `--replay` 属于确定性回归代理指标，验证规则退化与评分器自洽，不等同于在线真实大模型的端到端合规率；重大变更建议附加 `--runner-cmd` 实机抽测。
2. **GitHub Actions CI**：Push / PR 自动运行全部单测 + Tier 1/2/3 门禁 + SARIF 归档（Node.js 24 原生 `v7` Actions，零警告通过）。
3. **同步到本地多 Agent**：执行 `./scripts/sync_skills.sh` 一键软链到 Hermes、Antigravity (`agy`) 与 `omp`。

### Stage 4：复盘自愈（`skill-retro`）与定期治理（`skill-hygiene`）
- **日常触发（`skill-retro`）**：
  - 成功完成复杂任务后，若对话里反复纠正了同一类偏好/步骤 → 产出候选提案交给 `skill-triage`；
  - 某个 Skill 触发不准或输出不合格 → 先用 `python3 skills/skill-retro/scripts/decision_log.py query --skill-dir skills/<name> --include-overlay` 查阅历史被否决方案避免重踩坑，再按 `trigger / instruction / script / overlay / obsolete` 5 类归因，**先补会失败的 eval/test 用例，再转 `skill-author` 修复**；结案或否决备选方案后用 `decision_log.py record` 持久化记录四元组 `(diagnosis, revision, evidence, outcome)` 到 `evals/decisions.jsonl`（私密现场记入 `$SKILL_OVERLAY_DIR/<name>/decisions.jsonl`）。
  - **防过拟合保留评测（Opt/Eval 角色隔离）**：高价值 Skill 可将未公开的保留探针放在 `$SKILL_OVERLAY_DIR/<name>/holdout.json`，运行 `./tools/skill-gate/skill-gate eval skills/<name> --holdout "$SKILL_OVERLAY_DIR/<name>/holdout.json" --redacted ...`，只向修改侧返回脱敏故障类型与 `generalization_gap`，防止对着可见断言“背题”。
- **周期触发（`skill-hygiene`，建议每月一次或每新增 5 个 Skill）**：
  ```bash
  # 生成全库体检 JSON + 联合本机使用遥测输出四象限清理报告
  ./tools/skill-gate/skill-gate check-repo ~/.hermes/skills --config .skill-gate.json --visibility private --format json > /tmp/gate.json
  python3 skills/skill-hygiene/scripts/usage_audit.py \
    --gate-json /tmp/gate.json \
    --usage-file ~/.hermes/skills/.usage.json \
    --stale-days 60 --format markdown
  ```

---

## 3. 防过度元化红线（Iron Rules）

1. **元技能只做到一层**：绝不再写「评估 `skill-triage` 的元技能」。
2. **认知类元技能保持极简**：已由 `prompt-backfill` 覆盖第一性原理、重定义问题、对抗审查、系统复盘，不再拆分零碎的「通用思考法」Skill。
3. **零碰撞铁律**：任何新 Skill 合入 `skills/` 前，与库内已有全部 Skill 的 Tier 2 描述相似度必须 `< 0.55`；若超标，必须调整负触发边界或直接合并。
4. **诚实退出机制**：当底层大模型升级使某个 Skill 的 With-Skill vs Baseline 增益 $\Delta \le 0$ 时，果断归档淘汰，释放上下文预算。
