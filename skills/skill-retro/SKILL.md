---
name: skill-retro
description: >-
  Use when mining repeated user corrections or session patterns into candidate
  proposals, or diagnosing skill failures (trigger, instruction, script,
  overlay, obsolete) with regression-first refinement.
  用于经验挖掘、反复纠正提炼候选提案，及Skill失败归因与回归自迭代。
  Do NOT trigger for ROI scoring (skill-triage), authoring new skills
  (skill-author), catalog/zombie cleanup (skill-hygiene), or coding/architecture
  Q&A (prompt-backfill). 不适用于ROI打分、新建脚手架、目录清理或日常问答。
version: 1.0.0
license: MIT
metadata:
  author: zhangkeming0
  category: meta-skill-workflow
  related_skills: [skill-triage, skill-author, skill-hygiene]
---

# Skill 复盘与自迭代（Skill Retro）

**核心定位**：负责元技能闭环的两端——把会话中反复出现的纠偏/SOP 提炼为候选提案（Mode A），以及对现有 Skill 的触发/执行失败做五类根因归因并强制“先写失败回归测试再移交修复”（Mode B）。本 Skill **只做挖掘与诊断，不越权建 Skill 或做全库清理**。

## 何时启用 / 边界隔离（Boundary）

- **启用**：
  - **Mode A（会话经验挖掘 / Pattern Mining）**：会话结束后复盘反复纠偏、重复 SOP、多步避坑经验，判断能否抽象为候选 Skill 提案。
  - **Mode B（技能失败归因 / Failure Diagnosis）**：已有 Skill 漏触发、误触发、指令走样、校验脚本误判、私有 Overlay 缺失/泄露或已过时失效，需要根因定位与回归驱动自迭代。
- **不启用（硬边界）**：
  - ROI 价值打分与去重准入评审 → 转 `skill-triage`。
  - 新建/起草 `SKILL.md` 脚手架与实现修复 → 转 `skill-author`。
  - 周期性 Skill 目录审计、僵尸清理与合并归档 → 转 `skill-hygiene`。
  - 常规编码、架构设计复盘与纯事实查询 → 转 `prompt-backfill` 或直接回答。

## 双模式工作流（标 ★ 项由确定性脚本验收）

### Mode A：会话经验挖掘（Pattern Mining）

1. **筛选耐久信号**：扫描本轮或近期会话中的用户纠正、返工点与重复步骤，按 [`references/pattern-mining-checklist.md`](references/pattern-mining-checklist.md) 剔除一次性偶发噪音（单次 typo、特定单据业务逻辑、临时环境波动）。
2. **★ 输出结构化候选提案**：必须包含显式标题 `### 候选提案 / Candidate Proposal`、**重复模式证据**（明确列出 >=2 次纠正/复发场景或高代价复现过程）、可迁移规则草案与预期触发边界。
3. **★ 严禁绕过准入门禁**：Mode A 的唯一合法交付物是候选提案，**必须显式移交 `skill-triage`**（`Handoff: skill-triage`）做 ROI 与去重评审；**严禁**在本阶段直接创建或写入 `SKILL.md` 脚手架。

### Mode B：技能失败归因与回归先行自迭代（Failure Diagnosis）

0. **先查决策历史（防重复踩坑）**：动手诊断前，若目标 Skill 存在 `<target-skill>/evals/decisions.jsonl`（或 `$SKILL_OVERLAY_DIR/<skill>/decisions.jsonl`），先运行 `python3 scripts/decision_log.py query --skill-dir <target-skill-dir> --include-overlay`，优先审阅 **Rejected Alternatives**，严禁重复已被证伪的修复路径。
1. **★ 五类单一根因定性**：依据 [`references/failure-taxonomy.md`](references/failure-taxonomy.md) 将失败归入以下 **5 类之一**，并显式标注 `root_cause: <class>`：

| 根因类别 | 典型症状 | 修复目标文件 | 强制先写的失败回归用例 | 移交目标 |
| :--- | :--- | :--- | :--- | :--- |
| `trigger` | 漏触发、误触发、与兄弟 Skill 路由冲突 | `SKILL.md` frontmatter `description` | `evals/triggers.json` 新增失败查询 | `skill-author` |
| `instruction` | 已触发但步骤漏做、找借口绕过、输出漂移 | `SKILL.md` 正文或 `references/*.md` | `evals/evals.json` + `replay.json` 压力用例 | `skill-author` |
| `script` | 校验脚本漏拦截、误杀合法输出或异常崩溃 | `scripts/*.py` | `tests/test_*.py` 失败单测 | `skill-author` |
| `overlay` | 缺少私有领域规则，或公开包泄露本地路径/密级词 | `$SKILL_OVERLAY_DIR/<skill>/` 或脱敏层 | 缺失降级用例 + `--visibility public` 门禁 | `skill-author` |
| `obsolete` | 依赖工具退役、模型原生已解决（`ΔPass@k <= 0`）或被替代 | 废弃声明 / 归档迁移 | `evals/evals.json` 零增益/失效复现记录 | `skill-hygiene` |

2. **★ 回归测试先行（Regression-First）**：在提出或实施任何修复之前，**必须**先写出具体的失败回归夹具规格（指明夹具路径 `evals/triggers.json` / `evals/evals.json` / `tests/`、复现输入与预期断言），严禁“先改文案再补测试”。
3. **★ 确定性路由移交与决策留痕**：
   - `trigger` / `instruction` / `script` / `overlay` → 显式移交 **`skill-author`**（`Handoff: skill-author`）。
   - `obsolete` → 显式移交 **`skill-hygiene`**（`Handoff: skill-hygiene`）执行下线或归档，严禁继续修修补补。
   - **持久化决策四元组**：修复结案或方案被否决后，用 [`scripts/decision_log.py`](scripts/decision_log.py) 落盘 `(diagnosis, revision, evidence, outcome)` 到 `<target-skill>/evals/decisions.jsonl`（含脱敏证据；私密/内部现场记入 `$SKILL_OVERLAY_DIR/<skill>/decisions.jsonl`）。

## 失效模式与反合理化表（Failure Modes & Anti-Rationalization）

| 常见借口 / 误区 | 为什么会失效 | 强制纠偏动作 |
| :--- | :--- | :--- |
| “这个经验太明显有用了，直接帮用户把 `SKILL.md` 写出来省一步” | 绕过 `skill-triage` 导致低 ROI/重复 Skill 膨胀、污染全局路由 | 停下！只输出 Candidate Proposal 并移交 `skill-triage` |
| “用户这次纠正了 1 个拼写/单次需求，先记成候选 Skill 吧” | 把一次性偶发噪音当成耐久规则，造成负迁移 | 按 `pattern-mining-checklist.md` 判为噪音并拒绝提案 |
| “模型这次没听话，改两句 `SKILL.md` 描述试试看” | 不做五类归因且无失败回归用例，改完无法证明修复有效 | 先定性 5 类之一，再落盘失败回归夹具，最后移交 |
| “这个 `obsolete` 老 Skill 改改提示词还能抢救一下” | 对 `ΔPass@k <= 0` 的过时 Skill 打补丁只会持续浪费上下文 | 定性 `root_cause: obsolete` 并移交 `skill-hygiene` 下线 |
| “把确定性脚本解析 Bug 靠加一句提醒文案解决” | 文本规则无法替代确定性代码校验，换模型即复发 | 归类 `root_cause: script`，先补 `tests/` 失败单测 |
| “修完 Skill 就算结束了，不用记历史决策和被否决方案” | 跨会话失忆导致几个月后重走死胡同或误回滚有效修复 | 用 `scripts/decision_log.py record` 持久化记录四元组与被否决方案 |

## 停止条件与按需参考（Progressive Disclosure）

- **诚实停止**：会话中若无重复纠偏或仅属偶发一次性问题，直接声明“无高价值可沉淀模式，无需生成候选提案”；纯事实查询不输出任何复盘区块。
- **按需懒加载**：
  - 模式 A 筛选准则与 `skill-triage` 移交模板：[`references/pattern-mining-checklist.md`](references/pattern-mining-checklist.md)
  - 模式 B 五类根因决策树与回归命令矩阵：[`references/failure-taxonomy.md`](references/failure-taxonomy.md)

## 验证（Verification）

运行确定性契约脚本 [`scripts/check_retro_output.py`](scripts/check_retro_output.py) 与决策账本工具 [`scripts/decision_log.py`](scripts/decision_log.py) 验收：

- Mode A 候选提案校验：`python3 scripts/check_retro_output.py --mode candidate`（校验重复模式证据、显式 `skill-triage` 移交，并拦截偷写 `SKILL.md` 绕过准入）。
- Mode B 失败归因校验：`python3 scripts/check_retro_output.py --mode failure`（校验五类根因标签、具体失败回归夹具规格及 `skill-author` / `skill-hygiene` 路由一致性）。
- 非目标事实查询校验：`python3 scripts/check_retro_output.py --expect-no-retro`（确保不泄露复盘模板）。
- 决策账本校验与查询：`python3 scripts/decision_log.py verify --skill-dir <target-skill-dir> --allow-missing` 与 `python3 scripts/decision_log.py query --skill-dir <target-skill-dir> --include-overlay`。
