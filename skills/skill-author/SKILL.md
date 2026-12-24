---
name: skill-author
description: >-
  Use when authoring, drafting, scaffolding, packaging, or refactoring an approved
  Agent Skill (SKILL.md, references, scripts, evals), applying progressive disclosure,
  TDD bulletproofing, or private-overlay decoupling. 用于编写、脚手架生成、打包、重构
  Agent Skill 及渐进式披露与压力测试加固。Do NOT use for pre-build ROI triage
  (skill-triage), failure retro (skill-retro), repo zombie cleanup (skill-hygiene),
  or general coding Q&A (prompt-backfill). 不适用于建前评估、复盘、僵尸清理或常规问答。
version: 1.0.0
license: MIT
metadata:
  author: zhangkeming0
  category: meta-skill-workflow
  related_skills: [skill-triage, skill-retro, skill-hygiene]
---

# Skill Author — Agent Skill 编写、脚手架与门禁交付工作流

**核心指令**：仅在收到 `skill-triage` 批准或 `skill-retro` 修复单后，将已立项能力编写、脚手架生成或重构为符合 3 层渐进式披露、零依赖确定性校验、私有覆盖层解耦与 `skill-gate` Tier 1–3 门禁的完整 Agent Skill 包。

## 何时启用 / 何时不启用（硬边界）

- **启用**：编写全新已获批 Skill、运行脚手架生成标准目录、对超长/高噪音 `SKILL.md` 做渐进式披露重构、将文字规则代码化、补充 TDD 压力测试加固或剥离私有覆盖层。
- **不启用（立即转交，不生成脚手架）**：
  - 评估“要不要建 Skill / ROI 值不值” → 转交 `skill-triage`。
  - 复盘某次任务失败或工具报错的根因 → 转交 `skill-retro`。
  - 周期性盘点仓库中的僵尸、重复或过期 Skill → 转交 `skill-hygiene`。
  - 常规代码编写、架构选型或盲区补全问答 → 转交 `prompt-backfill`。

## 7 步核心工作流（标 ★ 项由确定性脚本或门禁验收）

1. **校验上游准入与历史决策（Triage / Retro / Decision Ledger）**：核对已有 `skill-triage` 的 GO 结论或 `skill-retro` 的修复工单；若为改造已有 Skill，先查阅其 `<target-skill>/evals/decisions.jsonl`（通过 `skill-retro/scripts/decision_log.py query --include-overlay`），严禁重新引入历史上已被 `reject` 的方案；若用户尚未评估立项价值，先暂停编写并提示运行 `skill-triage`。
2. **★ 初始化标准脚手架**：运行 `python3 scripts/scaffold_skill.py <skill-name> --output-dir <skills-dir> [--category meta-skill-workflow|engineering|reasoning]` 生成标准目录与最小可过检模板；禁止手工漏建 `evals/` 或 `scripts/`。
3. **触发优先设计（Tier 1 发现层）**：
   - 在 `SKILL.md` frontmatter 编写中英双语 `description`（`<=190` 估算 token），前半段写正向触发场景，后半段用 `Do NOT trigger for...` / `不适用于...` 写清负向边界。
   - 同步编写正负均衡的双语 [`evals/triggers.json`](evals/triggers.json)（建议各 12–16 条），覆盖同仓库兄弟 Skill 边界词。
4. **高海拔正文 + 单层参考（Tier 2 & Tier 3）**：
   - `SKILL.md` 控制在 `<=350` 行（元技能推荐 `<=160` 行），只保留决策流、硬边界、失效模式与验证契约；标 `★` 区分代码强制项与文本建议项。
   - 深度手册、核对表与示例下沉到 1 级深度的 `references/`，且每个文件必须在 `SKILL.md` 中显式链接（零孤儿文件）；细则见 [`references/progressive-disclosure.md`](references/progressive-disclosure.md)。
5. **★ 确定性规则代码化（Scripts + Tests）**：
   - 凡格式校验、结构断言、脚手架生成或契约检查，必须沉淀为零依赖 Python 3 标准库脚本与 `unittest` 套件。
   - 任何写文件脚本必须先检查 `Path.is_symlink()`，并通过 `tempfile.NamedTemporaryFile` + `os.replace()` 原子写入，避免 AST005 告警与符号链接覆盖漏洞。
6. **★ 私有/NDA 覆盖层解耦**：
   - 公开 Skill 严禁包含本机绝对路径、密钥、内部引擎代号或个人目录；所有私密领域规则通过 `$SKILL_OVERLAY_DIR/<skill-name>/overlay.md` 运行时挂载，不进入公开仓库。
7. **★ TDD 加固、Holdout 脱敏验证与 Tier 1–3 全量验收**：
   - 按 Red-Green-Refactor 压力测试（见 [`references/bulletproofing-tdd.md`](references/bulletproofing-tdd.md)）编写 [`evals/evals.json`](evals/evals.json)（含 3 条目标用例 + 1 条 `non_target` 防负迁移用例）与 [`evals/replay.json`](evals/replay.json)；关键 Skill 建议在 `$SKILL_OVERLAY_DIR/<skill-name>/holdout.json` 维护保留评测集，并通过 `skill-gate eval --holdout ... --redacted` 做防过拟合校验。
   - 交付前必须全部通过 `unittest` 与 `skill-gate` Tier 1/2/3 检查，并在修改/否决重要方案后将决策四元组记录到 `<target-skill>/evals/decisions.jsonl`。

## 交付摘要契约（`--check-draft` 校验基准）

当向用户提交 Skill 编写/重构方案或交付报告时，摘要必须包含以下 5 项可核查要素：
1. **准入依据**：明确引用 `skill-triage` 批准或 `skill-retro` 修复单（或声明先补做立项评估）。
2. **包结构与预算**：列出 `SKILL.md`、`references/`、`scripts/`、`evals/` 的分层职责及行数/token 预算。
3. **双语触发与负边界**：给出正/负向触发边界及对应 `triggers.json` 覆盖策略。
4. **私有解耦策略**：说明公开包零本机路径/NDA，私有上下文挂载至 `$SKILL_OVERLAY_DIR`。
5. **验收命令**：给出 `unittest`、`--verify-bundle` 与 `skill-gate` Tier 1/2/3 验证步骤。

## 失效模式与反合理化表（Rationalization Table）

| 常见偷懒借口（Rationalization） | 真实失效风险 | 硬性反制动作 |
| :--- | :--- | :--- |
| “需求很明确，直接写 `SKILL.md` 就行，省掉脚手架” | 遗漏 `evals/`、孤儿文件、命名与目录不匹配 | 强制先跑 `scripts/scaffold_skill.py` 并通过 `--verify-bundle` |
| “时间紧，`evals/` 和 `scripts/` 以后再补” | 无法度量 Skill Lift 与负迁移，纯文字规则在压力下被绕过 | 拒绝无 `evals/` 与无验证脚本的交付；先落最小可运行闭环 |
| “把所有参考手册贴进 `SKILL.md` 更省事” | 突破 350 行 / 5000 token 预算，引发上下文膨胀与负迁移 | 严格按 3 层渐进式披露拆分至单层 `references/` |
| “这个本机路径只是示例注释，不算泄密” | 公开模式 `PRIV001`/`PRIV002` 直接 BLOCKER 阻断发布 | 统一改为相对路径或 `$SKILL_OVERLAY_DIR` 占位符 |
| “用户催着通过，迎合跳过压力测试吧” | RLHF 讨好式放行导致上线后高频误触发或走捷径 | 保留 Red-Green-Refactor 压力用例，用脚本退出码说话 |

## 深度参考（按需懒加载）

- **3 层 token 预算、规则海拔、单层 `references/` 与 `$SKILL_OVERLAY_DIR` 边界**：[`references/progressive-disclosure.md`](references/progressive-disclosure.md)。
- **Superpowers TDD（Red-Green-Refactor）压力场景、反合理化表与抗 RLHF 讨好**：[`references/bulletproofing-tdd.md`](references/bulletproofing-tdd.md)。

## 验证与验收（Verification）

交付任何新建或重构的 Skill 前，必须逐项执行并确认全部退出码为 `0`：

```bash
# 1. 结构完整性校验与单元测试
python3 scripts/scaffold_skill.py --verify-bundle <skill-dir>
python3 -m unittest discover -s <skill-dir>/tests -v

# 2. 交付摘要契约自检（stdin 输入编写/重构交付摘要；非目标分流场景加 --expect-redirect）
python3 scripts/scaffold_skill.py --check-draft < draft_summary.md

# 3. skill-gate Tier 1 / Tier 2 / Tier 3 门禁验收（离线代理基线；全库竞争必传 --repo）
./tools/skill-gate/skill-gate check <skill-dir> --config .skill-gate.json --visibility public --strict
./tools/skill-gate/skill-gate route-eval <skill-dir> --repo skills --min-f1 0.85
./tools/skill-gate/skill-gate eval <skill-dir> --replay <skill-dir>/evals/replay.json --model-id ci-replay-fixture --runs 3 --k 3 --min-lift 0.10
```

- **停止条件**：若 `skill-gate check --visibility public --strict` 未达 0 blockers / 0 findings，或 `route-eval` F1 `< 0.85`，或 `eval` 出现负迁移回归，严禁宣称交付完成。
