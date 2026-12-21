# 会话经验挖掘清单与移交模板（Pattern Mining Checklist）

本参考文档用于 `skill-retro` Mode A（会话经验挖掘），帮助区分**可沉淀的耐久流程规则（Durable Procedural Rule）**与**一次性偶发噪音（One-Off Episode Noise）**，并规范向 `skill-triage` 的移交格式。

## 一、耐久规则 vs 一次性噪音判定表

满足下列 **全部 4 项准入条件** 时，才允许输出 Candidate Proposal；否则直接放弃提案并如实说明。

| 维度 | 耐久流程规则（保留并提案） | 一次性偶发噪音（丢弃 / 仅记会话备忘） |
| :--- | :--- | :--- |
| **重复度 / 代价** | 本会话或跨会话出现 `>= 2` 次同类用户纠正/返工，或单次即造成高代价故障（如数据损坏、静默回归） | 仅发生 1 次且低代价（拼写笔误、临时改变量名、偶发网络超时） |
| **可迁移性** | 脱离当前文件名、当前 PR 与具体业务数据后，仍适用于未来同类任务 | 强绑定某个具体文件路径、单次客户工单或一次性数据清洗脚本 |
| **可验证性** | 能清晰定义成功标准与确定性验收口径（脚本检查、单测或可观测不变量） | 纯主观偏好且无稳定评判标准（如“这次标题换个文艺点的说法”） |
| **层级归属** | 属于跨任务可复用的多步工作流或防御纪律，不适合仅靠单行 linter/formatter 解决 | 现有项目 `AGENTS.md`、linter 配置或已有 Skill 覆盖范围，只需小修现有规则 |

## 二、经验挖掘三步法

1. **收集纠正证据（Collect Corrections）**：定位会话中用户打断、否定、返工或反复强调“以后都要先做 X 再做 Y”的片段，摘录至少 2 处具体事实证据（或 1 处高代价故障链）。
2. **剥离上下文并提炼不变量（Generalize）**：去掉具体仓库路径、内部代号与个案数据，把经验提炼为：
   - **适用触发条件**（什么场景该触发）
   - **不可违背的核心步骤/不变量**（做什么、按什么顺序做）
   - **负边界**（什么场景严禁触发）
3. **封装候选提案并强制移交（Package & Handoff）**：按下方模板输出 `Candidate Proposal`，**严禁**跳过 `skill-triage` 直接生成 `SKILL.md` 文件或脚手架代码。

## 三、向 `skill-triage` 的标准移交模板

```markdown
### 候选提案 / Candidate Proposal

- **Proposed Scope**: <一句话说明候选 Skill 解决的重复问题域>
- **Repeated-Pattern Evidence**:
  1. <纠正/复发证据 1：发生了什么、用户如何纠偏>
  2. <纠正/复发证据 2：同类错误或重复 SOP 再次出现的具体场景>
- **Durable Procedural Rule**:
  - Trigger Condition: <可复用的适用场景>
  - Core Invariant: <关键步骤与防错纪律>
  - Non-Trigger Boundary: <明确不适用场景>
- **Suggested Verification Oracle**: <如何用脚本或回归测试验收执行效果>
- **Handoff**: `skill-triage`（仅提交候选提案做 ROI 与去重准入评审，严禁在 `skill-retro` 阶段直接创建 `SKILL.md`）
```

## 四、停止条件（防凑数）

若扫描完整会话后发现所有纠偏均属于单次 typo、特定业务字段修改或常规知识问答，**不要硬凑提案**，直接给出诚实结论：

> 本次会话未发现可跨任务复用的重复纠偏模式，不生成 Candidate Proposal，无需移交 `skill-triage`。
