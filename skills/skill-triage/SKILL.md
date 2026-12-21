---
name: skill-triage
description: >-
  Use when evaluating if a task/idea is worth building as an Agent Skill: ROI
  triage, 5-dim scoring (frequency/stability/baseline gap/error cost/audience),
  Prompt/Skill/Tool/MCP/Workflow/Memory/RAG, compare-first lookup, 8-field
  Decision Report (Build/Prototype/Patch Existing/Use Non-Skill/Reject).
  评估值不值得建 Skill：五维打分、分类、复用排查与决策报告。
  Do NOT trigger for drafting/scaffolding SKILL.md (skill-author), post-task
  failure diagnosis/patching (skill-retro), catalog pruning/dedup (skill-hygiene),
  or factual Q&A lookups (prompt-backfill). 不用于编写、复盘修补、清理、问答。
version: 1.0.0
license: MIT
metadata:
  author: zhangkeming0
  category: meta-skill-workflow
  related_skills: [skill-author, skill-retro, skill-hygiene]
---

# Skill 建设可行性评估（Skill Triage）

**核心原则**：一个 Skill 省下的长期成本必须大于构建与维护成本。**★ 严禁在评估阶段直接编写或生成 `SKILL.md`**——即使请求「帮我做一个 Skill」，也必须先完成评估并输出标准化决策报告；仅当结论为 `Build` 且用户确认后，再转交 `skill-author` 起草。

## 适用与不适用边界

- **启用**：判断某任务/痛点/想法值不值得做成 Skill、区分 Prompt / Skill / Tool(MCP) / Workflow / Memory(RAG) 边界、计算 ROI 五维得分、排查是否应复用现有 Skill，并输出 8 项建设决策报告。
- **不启用（硬边界）**：
  - 已经决定要建、需要起草或脚手架生成 `SKILL.md` → 转 `skill-author`
  - 任务执行失败后的根因诊断或修补既有 Skill → 转 `skill-retro`
  - 定期盘点、去重、合并或清理 Skill 目录 → 转 `skill-hygiene`
  - 普通架构/代码问答或纯事实查询 → 转 `prompt-backfill` 或直接回答

## 六步评估工作流（标 ★ 项由确定性脚本验收）

### 1. 澄清需求（上限 3 问）
信息不足时最多提 **3 个问题**，聚焦：① 要解决什么具体任务；② 谁用、多久用一次；③ 当前做法哪里不稳定或代价高。信息已充足直接进入第 2 步，严禁凑问。

### 2. 复用优先（Compare-First）
评估新建前，先检查现有 Skill 目录或团队规则库是否已有高重合能力。若现有 Skill 已覆盖核心流程且仅需补充边界规则，直接走 **`Patch Existing`**（传 `--existing-match <name>`），不重复造轮子。

### 3. 能力形态分类
在动手打分前，先判定需求本质属于 **Prompt / Skill / Tool(MCP) / Workflow / Memory(RAG)** 哪一类（边界与反例见 [`references/classification-matrix.md`](references/classification-matrix.md)）。若本质是外部系统连接、实时易变信息或两句话固定提示词，优先判定 `Use Non-Skill`。

### 4. 五维打分与一票否决（★ `scripts/triage_score.py` 执行）
按 5 项（每项 1–5 分，总分 5–25）量化并核查 5 条「不值得」否决信号：

| 维度 | 参数 | 评分标尺 |
| :--- | :--- | :--- |
| 使用频率 | `--freq` | 每周 >=2 次给 4–5 分；每月 <=1 次给 1–2 分 |
| 流程稳定性 | `--stability` | 步骤、格式与判据可写成明确规则给 4–5 分；每次差异大给低分 |
| **★ 默认表现差距** | `--gap` + `--gap-evidence` | 必须指出不带 Skill 时模型稳定出错的具体点（缺私有知识/输出漂移/漏步骤）；**给不出具体证据时脚本硬上限封顶为 2 分** |
| 出错代价 | `--cost` | 出错后的返工量、生产风险或业务损失 |
| 受益人数 | `--audience` | 团队/多项目共用给 4–5 分；仅个人偶发给 1–2 分 |

**★ 一票否决信号（`--veto` 可重复传入）**：命中任一条必须显式点出并下调结论：
- `generic_knowledge`：仅通用常识，基础模型默认已能稳定做好
- `high_variance`：任务每次差异极大，无法沉淀为稳定规则
- `fast_changing_info`：依赖高频变动信息（价格、政策、版本表），应实时查询或 RAG
- `two_sentence_prompt`：一两句固定提示词即可解决，无需 Skill 封装
- `external_connector`：真实需求是连接外部系统/执行动作，应做 Tool / MCP

### 5. 低成本对话对照试跑（`Prototype` 强制）
总分 **13–17 分** 落入 `Prototype` 时，**严禁直接封装成 Skill**，须执行最小实验验证：
1. 把拟写入 Skill 的核心指令直接贴入对话上下文；
2. 用 **3–5 个真实案例** 分别对比「有指令 vs 无指令」的完成率、准确率与人工返工次数；
3. 仅当差异显著且可复现时才升级为 `Build`；差异不明显则果断止损为 `Use Non-Skill` 或 `Reject`。

### 6. 输出标准化 8 项决策报告（★ `scripts/triage_score.py --check-report` 验收）
每次评估必须输出结论 + 五维得分表 + 触发的否决信号 + **完整 8 项 Skill 建设决策报告**（需求描述、建设必要性、替代方案、价值评估、建设优先级、MVP 方案、验证方案、停止标准）及最多 3 条下一步建议。完整格式与写法规范见 [`references/decision-report-template.md`](references/decision-report-template.md)。

| 总分 / 触发条件 | 结论（Verdict） | 优先级 | 强制动作 |
| :--- | :--- | :--- | :--- |
| `>= 18` 且无否决信号、无高重合既有项 | `Build` | 高 | 给出 MVP 设计与验证指标，确认后转 `skill-author` |
| `13–17`（或 `Build` 触发单条非替代否决降级） | `Prototype` | 中 | **强制先做 3–5 真实案例对话对照试跑**，再决定建或弃 |
| 命中高重合既有 Skill（`--existing-match`） | `Patch Existing` | 中/低 | 列出复用对象与增量修补点，不新建重复 Skill |
| 命中外部连接/实时信息/短提示词否决信号 | `Use Non-Skill` | 低 | 明确指出改用 Prompt / Tool(MCP) / Workflow / Memory(RAG) |
| `<= 12`（或多重否决信号降级） | `Reject` | 低 | 诚实否决建设，给出最低成本替代方案与停止理由 |

## 失效模式与反合理化表（Failure Modes）

| 常见偷懒 / 讨好借口 | 为什么失效 | 强制纠偏动作 |
| :--- | :--- | :--- |
| 「用户说直接帮我写个 Skill，先写一版草稿吧」 | 跳过 ROI 评估会制造僵尸 Skill 与上下文污染 | 先出 8 项决策报告；未达 `Build` 严禁写 `SKILL.md` |
| 「我觉得模型可能偶尔会漏步骤，差距先给 4 分」 | 无具体基线失误证据导致虚高打分、讨好立项 | **★ 缺证据时 `--gap` 硬封顶为 2 分** |
| 「这个想法挺酷的，鼓励一下给 18 分吧」 | 礼貌抬分把低频需求变成长期维护债 | 诚实按标尺打分，允许且鼓励得出 `Reject` |
| 「它既要调外部 API 又要分析，直接写个大 Skill」 | 把连接器能力塞进提示词导致脆弱与不可测 | 拆分形态：连接走 Tool/MCP，方法论才评估 Skill |
| 「不用查现有目录了，新建一个更干净」 | 导致多 Skill 路由冲突与重复维护 | 强制先做 Compare-First，重合则走 `Patch Existing` |

## 验证与确定性检查（Verification）

1. **量化打分与硬规则验收**（运行 [`scripts/triage_score.py`](scripts/triage_score.py)）：
   ```bash
   python3 scripts/triage_score.py --freq 4 --stability 4 --gap 4 --cost 4 --audience 3 \
     --gap-evidence "无指令时 4/5 案例遗漏回滚方案与边界校验" --json
   ```
2. **8 项决策报告契约检查**（stdin 输入完整报告，校验 5 类标准结论、8 项必填节与无偷写 `SKILL.md`）：
   ```bash
   python3 scripts/triage_score.py --check-report < report.md
   ```
3. **脚本回归测试**：`python3 -m unittest discover -s tests -v`（覆盖阈值档位、缺证据封顶 2 分、否决信号降级、`Patch Existing` 与报告契约校验）。
