# 初始基础设施（`tools/skill-gate` + CI/Pre-Commit + `prompt-backfill v2.0.0`）— 架构设计文档与专家评审指南

本文档系统梳理 `personalAI` 仓库**最初 3 个提交**（`def5507` + `eab3ffe` + `dab8a27`）所建立的底层基础设施——独立零依赖门禁引擎 **`tools/skill-gate`**、本地/远端自动化闸门（`.githooks/pre-commit` 与 `.github/workflows/skill-gate.yml`）以及核心认知 Skill **`prompt-backfill v2.0.0`**——供外部专家进行独立代码与架构评审。

---

## 1. 评审范围与基线提交

| 提交 SHA | 日期 | 变更范围 | 核心内容 |
| :--- | :--- | :--- | :--- |
| **`def5507`** | 2026-12-18 | 33 files, +3,599 | 初始化 `personalAI` 仓库：`tools/skill-gate` L1–L4 引擎与模板、`.githooks/pre-commit`、GitHub Actions CI、`.skill-gate.json`、`.claude-plugin/marketplace.json`、`scripts/sync_skills.sh`、`skills/prompt-backfill` v2.0.0 |
| **`eab3ffe`** | 2026-12-18 | 2 files, +22 / -4 | 修复 CI 中 `github/codeql-action/upload-sarif` 仅在公开仓库上传，并保留 SARIF artifact |
| **`dab8a27`** | 2026-12-18 | 2 files, +6 / -6 | 将 GitHub Actions `checkout` / `setup-python` / `upload-artifact` 升级至 Node 24 原生 `v7` |

- **合并净规模**：33 个文件，约 **3,617 行**（`tools/skill-gate` 引擎 ~2,260 行、CI/模板 ~415 行、`prompt-backfill` ~423 行、单测 ~248 行、根配置/文档 ~271 行）。
- **与后续提交的边界**：这 3 个提交构成了后续 4-Stage Meta-Skill（`24644d8`，见 [`docs/4-stage-meta-skill-design.md`](4-stage-meta-skill-design.md)）和 `cli-report`（`feat/cli-report`）共同依赖的**验证与分发底座**。

---

## 2. 总体架构（底座三支柱）

```mermaid
flowchart TD
    subgraph P1["支柱 1 · tools/skill-gate 独立零依赖验证引擎"]
        PAR["parser.py<br/>Frontmatter + 双语 Token 估算 + 链接解析"] --> SC["static_checks.py<br/>4 维加权评分 + 断链/孤儿/预算检查"]
        PAR --> SEC["security.py<br/>Prompt Injection / 隐藏 Unicode / 凭据 / AST / 隐私"]
        PAR --> RT["routing.py<br/>离线中英双语 TF-IDF 路由 & 跨库碰撞矩阵"]
        PAR --> BH["behavioral.py<br/>确定性断言 + With-Skill vs Baseline Lift & pass^k"]
        SC & SEC & RT & BH --> REP["reporters.py<br/>Terminal · JSON · GitHub Annotations · Markdown · SARIF"]
    end

    subgraph P2["支柱 2 · 本地 & CI 自动化闸门 + 分发骨架"]
        HOOK[".githooks/pre-commit<br/>提交前本地阻断"]
        GHA[".github/workflows/skill-gate.yml<br/>PR/Push 自动单测 + Tier 1-3 + SARIF"]
        CFG[".skill-gate.json<br/>阈值 · 权重 · privacy_denylist"]
        SYNC["scripts/sync_skills.sh + marketplace.json<br/>多端软链同步与插件清单"]
    end

    subgraph P3["支柱 3 · 核心认知 Skill (prompt-backfill v2.0.0)"]
        PB["SKILL.md (10 条盲区提示词 + 场景路由表)"]
        PBC["check_backfill_output.py<br/>主答案前置 + 1-3 条上限 + 诚实停止 + 非目标禁泄"]
        PBO["references/domain-overlay-guide.md<br/>$SKILL_OVERLAY_DIR 私有外挂协议"]
    end

    P2 --> P1
    P3 --> P1
```

---

## 3. 分模块设计详述

### 3.1 `tools/skill-gate` 验证引擎（`tools/skill-gate/skill_gate/`）

| 模块 | 行数 | 核心职责 |
| :--- | ---: | :--- |
| [`models.py`](../tools/skill-gate/skill_gate/models.py) | 124 | 定义 `Severity`（`BLOCKER`/`ERROR`/`WARN`/`INFO`）、四级 `ProofLevel`（`L1:allowed` / `L2:complete` / `L3:attested` / `L4:verified`）、`Finding`、`DimensionScore`、`SkillMetrics`、`SkillReport` 与分数等级映射 |
| [`parser.py`](../tools/skill-gate/skill_gate/parser.py) | 167 | 解析 `SKILL.md` YAML frontmatter（优先 `PyYAML`，缺失时退回内置 `_fallback_yaml_parse`）；双语 Token 估算（CJK `1.5 tok/字` + 非 CJK `0.25 tok/字`）；剥离围栏代码块提取相对路径与 Markdown 链接；计算内容 SHA-256 |
| [`static_checks.py`](../tools/skill-gate/skill_gate/static_checks.py) | 576 | 4 维加权评分（`correctness` 35%、`discoverability` 25%、`reliability` 25%、`efficiency` 15%）：校验 `agentskills.io` 命名与 frontmatter、中英双语描述与负向边界、行数/Token 预算（`<=500` 行 / `<=5000` tok）、链接与标题锚点存在性、孤儿参考文件检测，并显式写入 `proved[]` 与 `not_proved[]` 证明边界 |
| [`security.py`](../tools/skill-gate/skill_gate/security.py) | 367 | 扫描隐藏零宽/BiDi Unicode（`SEC006`）、Prompt Injection/XML 角色伪造/危险 shell 管道（`SEC001–SEC005`）、高置信度凭据密钥（Gitleaks 风格，任意可见度均 BLOCKER）、公开模式本机路径（`PRIV001`）与自定义 `privacy_denylist`（`PRIV002`），以及 Python `ast` 安全审计（`shell=True`、`eval`/`exec`、危险反序列化、未检查路径写入等） |
| [`routing.py`](../tools/skill-gate/skill_gate/routing.py) | 262 | 零依赖中英双语分词（英文词元 + 中文单字/双字 bigram）与 TF-IDF 余弦相似度；切分描述正/负向段落；提供 `detect_repo_collisions()`（`>=0.55` WARN / `>=0.75` ERROR）与 `evaluate_triggers()`（跨库竞争 Precision / Recall / F1 / Rank-1 / 误路由明细） |
| [`behavioral.py`](../tools/skill-gate/skill_gate/behavioral.py) | 299 | 确定性断言评估器（`contains` / `not_contains` / `regex` / `not_regex` / `match_count` / `max_chars` / `min_chars` / `script`）；无偏 `pass@k` 与自洽性 `pass^k = (c/n)^k` 计算；支持 `--replay` 确定性回放与 `--runner-cmd` 本地真机代理运行，度量 Skill Lift（$\Delta$、归一化增益 $g$）、负迁移与早退伪高效警告 |
| [`reporters.py`](../tools/skill-gate/skill_gate/reporters.py) | 161 | 多格式输出：人类可读终端报告、JSON、GitHub Actions 行级注解、Job Summary Markdown、SARIF 2.1.0 |
| [`cli.py`](../tools/skill-gate/skill_gate/cli.py) | 351 | 5 个子命令：`check`、`check-repo`、`route-eval`、`eval`、`init-ci`（脚手架输出预提交钩子、GitHub Actions、GitLab CI 与示例配置模板） |

### 3.2 本地与 CI 自动化闸门（`.githooks/pre-commit`、`.github/workflows/skill-gate.yml`、`.skill-gate.json`）
- **本地提交闸门**：仅对暂存区触及的 `skills/<name>` 增量执行 Tier 1 + Tier 2 + Tier 3；若触及 `tools/skill-gate/` 则自动执行闸门引擎单测。
- **GitHub Actions CI**：在 PR、Push `main` 或手动 `workflow_dispatch`（可选 `public` / `private`）触发，依次跑 `skill-gate` 单测 → 所有 `skills/*/tests` 单测 → 全库 `check-repo` + SARIF 产物上传（公开库同步传 Code Scanning）→ 全库 `route-eval` → 全库 `eval --replay`。

### 3.3 核心认知 Skill：`prompt-backfill v2.0.0`（`skills/prompt-backfill/`）
- **定位**：通用工程与决策认知外骨骼——在模型先给出主答案之后，从 10 条经典盲区提示词（第一性原理、澄清对齐、问题重定义、二三阶影响、跨领域类比、对抗审查、Git 历史包袱、新人认知债、性能基线、复发根因沉淀）中筛选 **1–3 条真正遗漏且影响结论的维度**追加在末尾；纯事实查询与机械小改动硬禁触发。
- **确定性契约（[`check_backfill_output.py`](../skills/prompt-backfill/scripts/check_backfill_output.py)）**：
  - 验证显式标记 `> **补充（你未提但影响结论）**` 或诚实停止声明 `这几点你都覆盖了`；
  - 强制主答案前置（补全区块前正文 `>= 15` 字符，防补全替代直接答案）；
  - 强制补全条数在 `[1, 3]` 区间（防止一次铺出全部 10 条）；
  - `--expect-no-backfill` 断言非目标事实查询零泄露。
- **渐进式披露与私有解耦**：对抗提问细节下沉至 [`references/bias-and-adversarial.md`](../skills/prompt-backfill/references/bias-and-adversarial.md)，私密领域查表通过 [`references/domain-overlay-guide.md`](../skills/prompt-backfill/references/domain-overlay-guide.md) 外挂至 `$SKILL_OVERLAY_DIR/prompt-backfill/`。

---

## 4. 关键架构取舍记录（ADR）

| 决策项 | 采用方案 | 被否决方案及原因 |
| :--- | :--- | :--- |
| **验证引擎依赖策略** | **100% Python 3 标准库**（仅可选 `PyYAML`）+ 仓库自包含 `tools/skill-gate/` | **强依赖外部 SaaS 评测平台或重型向量库**：无法在离线内网、本地 `pre-commit` 与轻量 CI 中秒级运行 |
| **证明强度声明** | **强制输出 `proved[]` 与 `not_proved[]`（L1–L4 Proof Boundary）** | **仅输出一个总分 100/100**：容易制造虚假安全感，让团队误以为静态满分等于真实 LLM 零失误 |
| **双语触发评估** | **离线中英字符 bigram + 英文词元 TF-IDF 竞争路由** | **英文空格分词或单一 Skill 阈值判定**：中文无空格会完全失效；无竞争对手库无法发现兄弟 Skill 抢触发 |
| **`prompt-backfill` 触发范围** | **仅在决策/设计/排障/复盘类补 1–3 维，硬禁纯事实查询** | **每轮全量套用 10 条追问**：造成严重模板疲劳、上下文噪音与非目标负迁移 |
| **私有与公开隔离** | **代码库零私有规则 + `$SKILL_OVERLAY_DIR` 运行时外挂 + 门禁正则阻断** | **维护公开/私有两套分叉仓库**：同步成本高且极易误合入私密内容 |

---

## 5. 外部专家评审整改记录（已闭环）

针对独立评审发现的 H1–H4、M1–M10 与关键低优项，已在本初始提交压缩合入前完成闭环加固：
1. **`behavioral.py` 安全边界**：封堵 `type: "script"` 路径穿越/绝对路径/符号链接逃逸，捕获 `TimeoutExpired`/`OSError`，修正顶层 list `evals.json`、`runs/k <= 0`、空用例与缺失 replay 静默补空问题。
2. **`security.py` 与 `parser.py` 加固**：修复 `SEC004` 正则尾部 `\b` 导致 `rm -rf /`、`~`、`*` 漏检；拓宽 `~/` 本机路径检查与全文件隐藏 Unicode 扫描；修复 AST 方法调用（`p.write_text`、`p.open`、`p.is_symlink`）并避免 `platform.system()` 误报；增强 `_fallback_yaml_parse`（行内注释、`|` 换行、1 级嵌套、语法报错）与命令行脚本引用 `REF001` 提取。
3. **公开仓库零隐私泄露**：清理 `tools/skill-gate/README.md` 与 `templates/pre-commit` 中的本机路径；公开 `.skill-gate.json` 移除明文内部词表，改为自动合并 `.gitignore` 的本地 `skill-gate.local.json` 或 `SKILL_GATE_PRIVATE_CONFIG`。
4. **门禁真正生效**：`check-repo` 新增 `--strict` 与 `--sarif-out`（含碰撞结果与相对 URI，失败亦生成 SARIF），CI 与 `.githooks/pre-commit` 统一阈值（`min_score=75`、`--strict`、`--fail-on-collision`、`--min-f1 0.85`、`--runs 3 --k 3 --min-lift 0.10`），且 `pre-commit` 导出**暂存区快照**执行校验与技能单测；同步校准 `templates/`。
5. **`check_backfill_output.py` 加固**：剥离围栏代码块，要求 `这几点你都覆盖了` 为肯定语境且主答案前置，支持仅统计顶层维度（不误计缩进子要点），`--expect-no-backfill` 同时拦截无粗体变体。

---

## 6. 当前实测基线与评审复现命令（初始提交单 Skill 基线）

> 注：本提交仅包含 `prompt-backfill` 1 个 Skill（`catalog=1`）；合入 4-Stage Meta-Skill 后的 5/6-Skill 跨库竞争路由数据见 [`docs/4-stage-meta-skill-design.md`](4-stage-meta-skill-design.md)。

| 验证项目 | 实测结果 | 备注 |
| :--- | :---: | :--- |
| `tools/skill-gate/tests` | **8/8 PASS** | 覆盖路径穿越、`SEC004`、AST 方法调用、fallback YAML、CLI 退出码、SARIF 碰撞 |
| `skills/prompt-backfill/tests` | **6/6 PASS** | 覆盖否定语境、子列表计数、围栏代码块与无粗体非目标检测 |
| `skill-gate check-repo skills --config .skill-gate.json --visibility public --strict --fail-on-collision` | **1/1 PASS (100.0 Grade A)** | 0 blockers, 0 findings |
| `skill-gate route-eval skills/prompt-backfill --repo skills --min-f1 0.85` | **PASS (`F1=0.857`, `catalog=1`)** | Precision 1.000 / Recall 0.750（离线 TF-IDF 代理指标；6-Skill 目录下为 `F1=0.933`） |
| `skill-gate eval skills/prompt-backfill --replay ... --runs 3 --k 3 --min-lift 0.10` | **PASS (`Lift +100%`)** | 固定回放夹具，Negative Transfer 0% |

### 一键复现命令

```bash
# 1. 运行 skill-gate 引擎与 prompt-backfill 单元测试
python3 -m unittest discover -s tools/skill-gate/tests -v
python3 -m unittest discover -s skills/prompt-backfill/tests -v

# 2. 运行 Tier 1 / Tier 2 / Tier 3 门禁
./tools/skill-gate/skill-gate check-repo skills --config .skill-gate.json --visibility public --min-score 75 --strict --fail-on-collision
./tools/skill-gate/skill-gate route-eval skills/prompt-backfill --repo skills --min-f1 0.85
./tools/skill-gate/skill-gate eval skills/prompt-backfill --replay skills/prompt-backfill/evals/replay.json --runs 3 --k 3 --min-lift 0.10
```
