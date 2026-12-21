# 4-Stage Meta-Skill 生命周期系统 — 架构设计文档与专家评审指南（Design Doc & Audit Brief）

本文档系统梳理 `personalAI` 仓库中 **4-Stage Meta-Skill 生命周期系统**（核心提交 `24644d8`，及与之紧密耦合的 Stage 3 闸门引擎提交 `def5507` / `eab3ffe` / `dab8a27`）的设计动机、架构分层、模块契约、关键取舍（ADR）与**待外部专家重点审查的风险清单**，供独立评审者对已合入 `main` 的 4-stage 改动进行全面代码与设计审计。

---

## 1. 评审范围与基线提交

| 维度 | 基线事实 |
| :--- | :--- |
| **核心待审提交** | `24644d8` — `feat: add 4-stage Meta-Skill lifecycle workflow, lifecycle docs, and hermes/agy/omp sync`（**37 files changed, +4,646 / -58 lines**） |
| **关联上游闸门提交** | `def5507`（初始化 `tools/skill-gate`、`.githooks/pre-commit`、`.github/workflows/skill-gate.yml`、`.skill-gate.json` 与 `prompt-backfill`）、`eab3ffe`、`dab8a27` |
| **遵循规范** | [`agentskills.io`](https://agentskills.io/specification) 开放标准（1 层扁平 `skills/<name>/SKILL.md` + `references/` + `scripts/` + `evals/`） |
| **目标运行时** | `Hermes Agent`、`Antigravity (agy)`、`omp (oh-my-pi)`（另可选支持 `Codex` / `Claude Code` Marketplace） |
| **边界说明** | 本设计文档聚焦 `24644d8` 的 4-Stage Meta-Skill 生命周期及 `tools/skill-gate` 耦合面；新增的 `cli-report` 位于独立特性分支 `feat/cli-report`，另有专属设计文档 |

---

## 2. 背景、核心哲学与防过度元化红线

### 2.1 要解决的核心问题
在个人与团队长期沉淀 Agent Skill 的过程中，高频出现四类系统性退化：
1. **盲目建设（低 ROI 膨胀）**：把一次性提示词、通用常识或本应做 Tool/MCP/RAG 的需求封装成 Skill，持续占用所有会话的 Tier 1 发现层上下文。
2. **文案漂移与讨好绕过（RLHF Sycophancy）**：纯自然语言约束在时间压力或用户催促下容易被模型合理化绕过，且缺乏确定性验收手段。
3. **跨技能路由碰撞与负迁移**：多个 Skill 的 `description` 语义重叠，或在简单事实问答上误触发，导致整体准确率不升反降。
4. **只增不减（僵尸与过时债）**：基础模型升级吸收了旧 Skill 能力（$\Delta \text{Pass@k} \le 0$），或历史 Skill 长期无人调用，却永久停留在活跃目录消耗上下文预算。

### 2.2 核心设计哲学与 4 条防过度元化铁律
核心目标：**管理 AI 系统的「复杂度预算」**——让高复利、稳定、可验证的方法论沉淀为 Skill，用硬闸门拦截噪音并淘汰过时资产。

1. **元技能只做到一层**：绝不再建设「评估 `skill-triage` 的元技能」。
2. **认知类元技能极简收敛**：统一由 `prompt-backfill` 覆盖通用思考盲区，不拆分零碎的「第一性原理/复盘/反问」独立 Skill。
3. **零碰撞硬红线**：任何 Skill 合入前，与库内其他 Skill 的 Tier 2 描述余弦相似度必须 `< 0.55`（`>= 0.55` 告警，`>= 0.75` 阻断）。
4. **诚实退出与证明边界**：明确声明静态检查/词法路由/回放测试的证明边界（Proof Boundary），禁止冒充在线真实模型评测；当底模升级导致 $\Delta \text{Pass@k} \le 0$ 时果断归档。

---

## 3. 总体架构与正交分工

```mermaid
flowchart TD
    Need["痛点 / 新需求 / 会话反复纠正"] --> S1["Stage 1: skill-triage<br/>Compare-First · 5形态分类 · 5维25分 · 8项决策报告"]
    S1 -->|"<=12分 / 否决 / 非Skill形态"| Stop["Reject / Use Non-Skill<br/>给最低成本替代方案，终止"]
    S1 -->|"13-17分 Prototype"| Trial["3-5 真实案例对话对照试跑"]
    Trial -->|"增益不显著"| Stop
    Trial -->|"显著可复现"| S2
    S1 -->|">=18分 Build / Patch Existing"| S2["Stage 2: skill-author<br/>脚手架 · 3层渐进式披露 · TDD压测 · 隐私解耦"]

    S2 --> S3["Stage 3: tools/skill-gate<br/>pre-commit + GitHub Actions CI<br/>Tier 1 静态安全隐私 · Tier 2 双语路由碰撞 · Tier 3 回放增益"]
    S3 -->|"阻断打回"| S2
    S3 -->|"全绿 + sync_skills.sh"| Prod["多端运行<br/>Hermes · AGY · OMP (+ $SKILL_OVERLAY_DIR)"]

    Prod -->|"任务结束复盘 / 技能失败"| S4A["Stage 4a: skill-retro<br/>Mode A 经验挖掘 · Mode B 5类根因+回归先行"]
    Prod -->|"月度 / 每+5 Skill"| S4B["Stage 4b: skill-hygiene<br/>4象限体检：瘦身 · 消歧 · 僵尸淘汰 · 评测债"]

    S4A -->|"Mode A 候选提案"| S1
    S4A -->|"trigger/instruction/script/overlay"| S2
    S4A -->|"obsolete"| S4B
    S4B -->|"slim / merge / eval backfill"| S2
    S4B -->|"确认归档"| Archive["Deprecated / Archived"]
```

### 3.1 资产正交职责矩阵（禁止越权）

| 阶段 | 组件路径 | 唯一职责 | 硬性禁止越权项 | 确定性脚本与测试 |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 1** | [`skills/skill-triage/`](../skills/skill-triage/SKILL.md) | 复用查重、5 形态分类、5 维量化打分、8 项建设决策报告 | 严禁直接编写/生成 `SKILL.md` | [`triage_score.py`](../skills/skill-triage/scripts/triage_score.py)（433 行，9 单测） |
| **Stage 2** | [`skills/skill-author/`](../skills/skill-author/SKILL.md) | 脚手架初始化、双语触发边界、3 层渐进式披露、TDD 加固、隐私解耦 | 严禁绕过 `triage`/`retro` 准入擅自新建 | [`scaffold_skill.py`](../skills/skill-author/scripts/scaffold_skill.py)（646 行，6 单测） |
| **Stage 3** | [`tools/skill-gate/`](../tools/skill-gate/README.md) | 零依赖 L1–L4 静态/安全/隐私/路由碰撞/行为回放闸门引擎 | 强制输出 Proof Boundary，严禁虚报验证等级 | `skill-gate` CLI + `.githooks/pre-commit` + CI（5 单测） |
| **Stage 4a** | [`skills/skill-retro/`](../skills/skill-retro/SKILL.md) | Mode A 经验挖掘提候选；Mode B 5 类根因定性 + 回归先行 | 严禁跳过 `triage` 建 Skill；严禁不写失败回归测试直接改文案 | [`check_retro_output.py`](../skills/skill-retro/scripts/check_retro_output.py)（306 行，11 单测） |
| **Stage 4b** | [`skills/skill-hygiene/`](../skills/skill-hygiene/SKILL.md) | 结合 `skill-gate` JSON 与可选遥测输出 4 象限定量体检与路由 | 严禁凭主观删除目录；严禁直接代写 Skill | [`usage_audit.py`](../skills/skill-hygiene/scripts/usage_audit.py)（544 行，7 单测） |
| **流程与分发** | [`workflows/skill-lifecycle.md`](../workflows/skill-lifecycle.md)、[`scripts/sync_skills.sh`](../scripts/sync_skills.sh) | 端到端 SOP、状态机、多端软链同步与 `$SKILL_OVERLAY_DIR` 隔离规范 | 严禁向公开仓库写入本机路径或私有业务词表 | `sync_skills.sh`、[`docs/multi-agent-sync.md`](multi-agent-sync.md) |

---

## 4. 四阶段逐模块设计详述

### 4.1 Stage 1 — `skill-triage`（立项与 ROI 闸门）
- **六步工作流**：澄清需求（上限 3 问）→ Compare-First 复用查重 → 5 形态分类（`Prompt / Skill / Tool(MCP) / Workflow / Memory(RAG)`，见 [`classification-matrix.md`](../skills/skill-triage/references/classification-matrix.md)）→ 5 维量化打分 + 5 条一票否决 → `Prototype` 强制 3–5 真实案例对照试跑 → 输出 8 项决策报告（见 [`decision-report-template.md`](../skills/skill-triage/references/decision-report-template.md)）。
- **确定性算法（`scripts/triage_score.py`）**：
  - 5 维各 `1..5` 分（`freq`, `stability`, `gap`, `cost`, `audience`，总分 `5..25`）。
  - **反讨好硬封顶**：未提供非空 `--gap-evidence` 时，`gap` 硬上限封顶为 `2` 分（`gap_capped = True`）。
  - 基础档位：`>=18` → `Build`（高）；`13..17` → `Prototype`（中，`requires_trial=True`）；`<=12` → `Reject`（低）。
  - 5 条否决信号：`external_connector` / `fast_changing_info` / `two_sentence_prompt` 映射为 `Use Non-Skill` 并给出推荐替代形态；`generic_knowledge` / `high_variance` 触发降级（单条将 `Build` 降为 `Prototype`，多条或原非 `Build` 降为 `Reject`）。
  - `--existing-match <name>` 在无否决信号时路由至 `Patch Existing`。
  - `--check-report`：校验标准结论词、8 项必填节完整性，以及**拦截在评估阶段偷写 `SKILL.md` YAML frontmatter**。

### 4.2 Stage 2 — `skill-author`（工程化封装与脚手架）
- **3 层渐进式披露预算**（见 [`progressive-disclosure.md`](../skills/skill-author/references/progressive-disclosure.md)）：
  - Tier 1 发现层：`description` 中英双语、含显式负边界（`<=190` 估算 token）。
  - Tier 2 激活正文：`SKILL.md` 强制 `<=500` 行 / `<=5,000` token（推荐 `<=350` 行，元技能 `<=160` 行），标 `★` 区分代码强约束与文本建议。
  - Tier 3 懒加载资源：单层 `references/*.md`（禁止多层嵌套，且每文件必须在 `SKILL.md` 显式链接，零孤儿）、零依赖 Python 3 `scripts/` 与 `tests/`。
- **TDD 压测与反合理化**（见 [`bulletproofing-tdd.md`](../skills/skill-author/references/bulletproofing-tdd.md)）：采用 Red-Green-Refactor 压力场景对抗 RLHF 讨好，每个 Skill 配备 `evals/triggers.json`、`evals/evals.json`（含 `non_target` 防负迁移用例）与 `evals/replay.json`。
- **确定性工具（`scripts/scaffold_skill.py`）**：
  - `validate_skill_name()`：强制 1–64 字符小写 kebab-case，禁止连续 `--`。
  - `_ensure_safe_dir()` + `atomic_write_text()`：拒绝路径中任意符号链接，使用 `NamedTemporaryFile` + `fsync` + `os.replace` 原子写入。
  - 生成完整开箱即过 `skill-gate` 的目录骨架（含模板单测与三件套 eval）；提供 `--verify-bundle`（检查目录结构、单层 `references/`、JSON 合法性）与 `--check-draft`（校验交付摘要 5 要素、拦截硬编码本机路径、非目标分流检查）。

### 4.3 Stage 3 — `tools/skill-gate`（静态安全、路由与回放闸门）
- **配置与评分模型（`.skill-gate.json`）**：
  - 四维加权：`correctness` 35% + `discoverability` 25% + `reliability` 25% + `efficiency` 15%（默认及格线 `75.0`）。
  - **公开隐私防线**：`--visibility public` 激活 `PRIV001`（本机绝对路径扫描）与 `PRIV002`（`.skill-gate.json` 中 `privacy_denylist` 正则词表拦截内部引擎名、个人笔记路径、雇主敏感词）。
  - **Python AST 安全扫描**：检测危险 sink（`shell=True`、`eval`/`exec`、不安全文件写入等）。
- **三层验证与 Proof Boundary**：
  - **Tier 1 (`check` / `check-repo`)**：Schema、命名、Prompt Injection/隐藏 Unicode、断链/孤儿文件、Token 预算、AST 安全、跨库描述碰撞。
  - **Tier 2 (`route-eval`)**：跨全库竞争的离线中英双语 TF-IDF 词法路由（输出 Precision / Recall / F1 / Rank-1 / 误路由明细），显式声明 `NOT live LLM routing`。
  - **Tier 3 (`eval`)**：支持离线确定性 `--replay` 夹具与在线 `--runner-cmd` 真实模型两种模式，计算 `Target Skill Lift (ΔPass@k)`、`pass^k` 与 `Negative Transfer`。
- **自动化集成**：`.githooks/pre-commit`（本地提交拦停）+ `.github/workflows/skill-gate.yml`（Node 24 原生 `v7` Actions，跑单测、Tier 1–3 与 SARIF 归档）。

### 4.4 Stage 4a — `skill-retro`（复盘挖掘与回归驱动自迭代）
- **双模式隔离**：
  - **Mode A（Pattern Mining）**：依据 [`pattern-mining-checklist.md`](../skills/skill-retro/references/pattern-mining-checklist.md) 过滤单次偶发噪音，仅对 `>=2` 次复发或高代价模式输出 `Candidate Proposal`，**强制移交 `skill-triage`**，禁止直接写 `SKILL.md`。
  - **Mode B（Failure Diagnosis）**：依据 [`failure-taxonomy.md`](../skills/skill-retro/references/failure-taxonomy.md) 将失败归入单一根因：`trigger` / `instruction` / `script` / `overlay` → 强制移交 `skill-author`；`obsolete` → 强制移交 `skill-hygiene`。**强制回归先行（Regression-First）**：必须先写明会失败的回归夹具路径与断言，禁止直接口头改文案。
- **确定性校验（`scripts/check_retro_output.py`）**：
  - `_has_affirmative_match()` 结合 32 字符前导窗口与否定词正则（如“禁止跳过”“不要绕过”），区分“声明禁止绕过”与“实际绕过”。
  - 支持 `--mode candidate`、`--mode failure`、`--expect-no-retro` 三种确定性验收。

### 4.5 Stage 4b — `skill-hygiene`（全库体检与淘汰治理）
- **确定性四象限分桶（`scripts/usage_audit.py`）**：消费 `skill-gate check-repo --format json` 与可选遥测 JSON（Schema 见 [`telemetry-schema.md`](../skills/skill-hygiene/references/telemetry-schema.md)）：
  1. `slim_down`：`body_lines > 500` 或 `est_body_tokens > 5000` → 移交 `skill-author`。
  2. `merge_or_disambiguate`：命中 `collisions[]`（`>=0.75` 建议合并，`0.55–0.75` 建议消歧）→ 移交 `skill-author`。
  3. `zombie_or_deprecate`：有遥测时 `use_count == 0` 或 `last_used_at > stale_days`（默认 60 天）；`pinned: true` 严格豁免；`state in {"archived", "deprecated"}` 跳过计数；无遥测时优雅降级。
  4. `missing_eval_debt`：缺失 `triggers.json` 或 `evals.json` 的活跃/高频 Skill（跳过非 pinned 僵尸，避免为待下线 Skill 补评测）→ 移交 `skill-author`。
- **模型升级消融下线策略**（见 [`deprecation-policy.md`](../skills/skill-hygiene/references/deprecation-policy.md)）：底模升级后跑 `skill-gate eval --runs 5 --k 3`，满足 `baseline Pass@k >= 0.90` 且 `ΔPass@k < +0.05` 时标记归档，禁止静默删除目录。

### 4.6 分发同步与私有 Overlay 隔离
- [`scripts/sync_skills.sh`](../scripts/sync_skills.sh) 作为唯一同步入口，支持 `--dry-run`、`--copy`、`--with-omp-dir`、`--with-codex`，将公开仓库软链至多端运行时目录。
- 所有含本机路径、内部引擎代号或个人知识库的私有规则，均通过 `$SKILL_OVERLAY_DIR/<skill-name>/` 运行时外挂，缺失时优雅降级不报错。

---

## 5. 关键架构取舍记录（ADR）

| 决策项 | 采用方案 | 被否决方案及原因 |
| :--- | :--- | :--- |
| **Meta-Skill 粒度** | **4 个正交 Skill**（`triage` / `author` / `retro` / `hygiene`）+ 显式 Handoff 协议 | **合并为 1 个全能 `skill-manager`**：单个 `SKILL.md` 会突破 500 行/5000 token 预算，触发面过宽导致频繁误触发与职责越权（例如评估阶段顺手写出 `SKILL.md`） |
| **规则强制方式** | **正文标 `★` + 零依赖 Python 3 确定性校验脚本** | **纯提示词自律**：RLHF 讨好与长上下文衰减下，模型极易虚高打分、漏写 8 项节或跳过回归测试 |
| **CI 路由与行为门禁** | **离线双语 TF-IDF 路由 + 确定性 `replay.json` 夹具**（同时保留 `--runner-cmd` 接口） | **每次 PR/commit 直接调在线 LLM API**：密钥管理风险、非确定性抖动导致 CI 频繁误红、成本高且离线不可复现 |
| **第三方依赖策略** | **全套脚本与 `skill-gate` 100% Python 3 标准库**（仅可选 PyYAML） | **引入 `pydantic` / `sentence-transformers` / `pytest` 插件栈**：增加跨机与 CI 启动成本，与轻量本地 CLI 工具定位冲突 |
| **隐私隔离方案** | **公开仓库零私有信息 + `$SKILL_OVERLAY_DIR` 运行时外挂 + 门禁正则拦截** | **私有分支长期维护或 `.gitignore` 混放**：容易误推隐私至公开仓库，且私有分支与主干长期合并冲突 |

---

## 6. 外部专家评审整改记录（已闭环）

针对独立评审指出的 H1–H3、M1–M6 及关键低优项，已在合入 `main` 的 4-Stage 提交中完成全量闭环修复：
1. **验收命令防虚假通过（H1）**：所有 `SKILL.md` 与 `references/` 的 `route-eval` 统一补全 `--repo skills`；`skill-hygiene` 的 `check-repo` 补全 `--config .skill-gate.json --visibility public`；统一使用 `./tools/skill-gate/skill-gate`。
2. **门禁真正一致生效（H2）**：CI 与 `.githooks/pre-commit` 统一启用 `--strict --fail-on-collision --min-score 75`、`route-eval --repo skills --min-f1 0.85`、`eval --runs 3 --k 3 --min-lift 0.10` 与全量 `skills/*/tests/` 单测；同步对齐 `README.md` 与 `workflows/skill-lifecycle.md`。
3. **四套校验脚本防绕过（H3）**：
   - `triage_score.py`：交叉核验结论与总分/否决一致性，拒绝结论行冲突，支持任意键序/引号的 YAML frontmatter 检测，支持独立 `--expect-no-report` 与 `--file` 容错；且低分 Reject（`<=12`）不再被 `--existing-match` 覆盖为 `Patch Existing`（M1）。
   - `check_retro_output.py`：拒绝空洞证据（`证据：无`）与否定移交（`禁止联系 skill-author`），补齐后置否定窗口避免误杀 `跳过回归测试是被禁止的`，对多根因冲突报错。
   - `scaffold_skill.py`：`check_draft` 改用肯定子句校验（拒绝 `不写 SKILL.md` 等否定绕过），`LOCAL_PATH_RE` 覆盖 `$HOME/` 与 `C:/Users/`，`verify_bundle` 补齐 `replay.json`、`tests/` 与零孤儿引用校验，原子写入遵循 `umask`（M3）。
   - `usage_audit.py`：实现 `created_at`/`first_seen_at` 14 天新 Skill 宽限期 `exempt_grace`（M2），原子写入遵循 `umask` 并检查父目录符号链接（M3），`check_report_text` 强制 4 个桶逐行带数字并支持 `--gate-json` 交叉对账。
4. **同步脚本与文档一致性（M4/M5/M6）**：`sync_skills.sh` 仅解析 frontmatter `category`、`--copy` 拒绝无 `--force` 覆写已有真实目录、补回 `--with-claude`；文档明确离线 TF-IDF 与 replay 的代理证明边界，并对齐 `main` 5-Skill 基线数据。

---

## 7. 当前实测基线与评审复现命令（`main` 5-Skill 基线）

| 验证项目 | 实测结果 | 备注 |
| :--- | :---: | :--- |
| `skills/skill-triage/tests` | **9/9 PASS** | 含低分 Reject 防覆盖、结论冲突与乱序 frontmatter 回归 |
| `skills/skill-author/tests` | **7/7 PASS** | 含否定绕过、`umask 077` 权限与 bundle 完整性回归 |
| `skills/skill-retro/tests` | **12/12 PASS** | 含空洞证据、否定移交、后置否定与多根因冲突回归 |
| `skills/skill-hygiene/tests` | **8/8 PASS** | 含 14 天宽限期 `exempt_grace` 与 `umask` 回归 |
| `tools/skill-gate/tests` | **8/8 PASS** | 闸门引擎全量回归 |
| `skill-gate check-repo skills --config .skill-gate.json --visibility public --strict --fail-on-collision` | **5/5 PASS (100.0 Grade A)** | `main` 含 4 Meta-Skill + `prompt-backfill`（`feat/cli-report` 上为 6/6） |
| `skill-gate route-eval`（4 个 Meta-Skill，`--repo skills`） | **4/4 PASS (`F1=1.000`, `catalog=5`)** | 离线词法代理基线 |
| `skill-gate eval --replay --runs 3 --k 3`（4 个 Meta-Skill） | **4/4 PASS (`Lift +100%`)** | 固定回放夹具，Negative Transfer 0% |

### 一键复现命令

```bash
# 1. 运行全部 4-stage + skill-gate 单元测试（共 44 项）
python3 -m unittest discover -s tools/skill-gate/tests -v
for s in skill-triage skill-author skill-retro skill-hygiene; do
  python3 -m unittest discover -s "skills/$s/tests" -v
done

# 2. 运行 Tier 1 静态/安全/隐私/碰撞全库检查
./tools/skill-gate/skill-gate check-repo skills --config .skill-gate.json --visibility public --min-score 75 --strict --fail-on-collision

# 3. 运行 Tier 2 双语路由与 Tier 3 回放评测
for s in skill-triage skill-author skill-retro skill-hygiene; do
  ./tools/skill-gate/skill-gate route-eval "skills/$s" --repo skills --min-f1 0.85
  ./tools/skill-gate/skill-gate eval "skills/$s" --replay "skills/$s/evals/replay.json" --runs 3 --k 3 --min-lift 0.10
done
```
