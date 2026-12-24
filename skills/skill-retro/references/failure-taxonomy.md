# 技能失败五类根因矩阵（Failure Taxonomy）

本参考文档用于 `skill-retro` Mode B（技能失败归因），提供从故障现象到根因定性、目标修复文件、强制先写的失败回归夹具与验证命令的完整映射。

## 快速诊断决策树（先排路由，再排存续，最后排实现）

1. **该触发未触发，或不该触发却误触发 / 抢了兄弟 Skill 的单？** → 归类 **`trigger`**。
2. **已正确触发，但目标工具已退役、被新 Skill 替代，或模型原生已解决（`ΔPass@k <= 0`）？** → 归类 **`obsolete`**。
3. **仅在特定私有领域失效（缺本地专有上下文），或公开包混入了本地路径/内部代号？** → 归类 **`overlay`**。
4. **确定性脚本/校验器出现漏放行、误拦截、正则错误或运行崩溃？** → 归类 **`script`**。
5. **路由正常、脚本无误、Skill 仍有正增益，但 Agent 漏步骤、找借口绕过或输出结构漂移？** → 归类 **`instruction`**。

## 五类根因详细对照矩阵

| 类别 (`root_cause`) | 典型现象 (Symptom) | 深层根因 (Root Cause) | 修复目标文件 (Target File) | 强制先写的失败回归夹具 (Mandatory Failing Regression Fixture) | 验证命令 (Verification Command) | 移交目标 (Handoff) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`trigger`** | 中文/英文合理提问漏触发；不相关查询误触发；与同族 Skill 发生语义碰撞 | `description` 缺双语高频词、触发条件模糊、缺少 `Do NOT trigger` 负边界或与兄弟 Skill 余弦相似度过高 | `SKILL.md` frontmatter `description` | 在 `evals/triggers.json` 的 `should_trigger` 或 `should_not_trigger` 中新增本次失败的原话查询，先跑出 F1/命中失败 | `./tools/skill-gate/skill-gate route-eval <skill-dir> --repo skills --min-f1 0.85` | `skill-author` |
| **`instruction`** | Skill 已加载但跳过关键步骤、向用户压力妥协、漏掉停止条件或格式漂移 | 正文规则含糊、缺少反合理化条目（防绕过）、正文超长导致注意力衰减，或缺少 `★` 契约对齐 | `SKILL.md` 正文或 `references/*.md` | 在 `evals/evals.json` 新增压力/边界断言，并在 `evals/replay.json` 记录失败基线与目标行为 | `./tools/skill-gate/skill-gate eval <skill-dir> --replay <skill-dir>/evals/replay.json --runs 3 --k 3 --min-lift 0.10` | `skill-author` |
| **`script`** | 校验脚本把违规回复放过（假阴性）、把合法回复判错（假阳性）或抛异常 | `scripts/*.py` 正则边界漏洞、参数解析缺陷、退出码错误或存在不安全 AST/SyntaxWarning | `scripts/*.py` | 在 `tests/test_*.py` 中新增失败的 `unittest` 用例，直接传入触发误判的原始文本并断言预期结果 | `python3 -m unittest discover -s <skill-dir>/tests -v` | `skill-author` |
| **`overlay`** | 私有/内部场景缺领域规则；或公开包触发 `privacy_denylist` / 硬编码本机路径告警 | 私有规则未放入 `$SKILL_OVERLAY_DIR/<skill>/` 挂载层，或把内部代号/绝对路径写进了公开仓库 | `$SKILL_OVERLAY_DIR/<skill>/*.md` 与 `references/domain-overlay-guide.md` | 在 `evals/evals.json` 增加无 Overlay 时的优雅降级用例，并复现 `--visibility public` 扫描失败项 | `./tools/skill-gate/skill-gate check <skill-dir> --config .skill-gate.json --visibility public --strict` | `skill-author` |
| **`obsolete`** | 依赖 CLI/API 已废弃、功能被上游新 Skill 完全覆盖、或连续评估显示零增益/负迁移 | 外部工具链演进、基础模型能力吸收该工作流、或目录重复维护导致上下文净负担 | `SKILL.md` 废弃标记或整体归档移除 | 在 `evals/evals.json` 记录零增益/负迁移对照证据（`ΔPass@k <= 0`）或依赖失效复现用例 | `./tools/skill-gate/skill-gate eval <skill-dir> --replay <skill-dir>/evals/replay.json --runs 3 --k 3 --min-lift 0.10`（预期未达标并转归档） | `skill-hygiene` |

## 复合故障拆解原则

若一次故障同时暴露多个问题（例如既漏触发又存在脚本正则缺陷）：

1. **禁止混成一个模糊工单**：按“影响链最上游优先”原则拆分，每次归因声明 **单一主根因**（优先 `trigger` → `obsolete` → `overlay` → `script` → `instruction`）。
2. **先闭环主回归，再立下一条**：主根因对应的失败回归用例入库并移交修复通过后，再对次生问题执行下一轮 Mode B 归因。
3. **禁止用文本掩盖代码缺陷**：凡是 `script` 类问题，严禁在 `SKILL.md` 里追加提示词绕过，必须写 `tests/` 失败单测并交由 `skill-author` 修脚本。

## Mode B 标准输出模板

```markdown
### 失败归因报告 / Failure Diagnosis

- **Target Skill**: `<skill-name>`
- **root_cause**: `<trigger | instruction | script | overlay | obsolete>`
- **Observed Failure**: <复现现象与触发输入摘要>
- **Root Cause Analysis**: <为什么属于该类而非其他 4 类>
- **Failing Regression Fixture (Write First)**:
  - File: `<evals/triggers.json | evals/evals.json | tests/test_*.py>`
  - Repro Input & Expected Assertion: <具体失败用例与期望断言>
- **Verification Command**: `<对应 skill-gate 或 unittest 命令>`
- **Handoff**: `<skill-author | skill-hygiene>`
```

## 持久化决策历史规范（`evals/decisions.jsonl`）

为消除“只留最新文件、丢失修改理由与失败尝试”的跨会话失忆问题，每次 Mode B 结案或方案被否决后，使用 `scripts/decision_log.py record` 追加一条标准四元组（受 `skill-gate` 的 `DEC001` 与 `PRIV001` 门禁保护）：

| 字段 | 含义 | 约束 |
| :--- | :--- | :--- |
| `id` | 唯一决策编号（默认 `DEC-YYYY-MM-DD-NNN`） | 账本内唯一 |
| `root_cause` | 根因类别 | `trigger \| instruction \| script \| overlay \| obsolete \| design` |
| `diagnosis` | 故障诊断或变更动因（$q_t$） | 非空脱敏字符串 |
| `revision` | 采纳或尝试的修订方案（$r_t$） | 非空脱敏字符串 |
| `evidence` | 回归测试/评测/脱敏探针证据（$e_t$） | 严禁在公开账本写入本机路径或密钥 |
| `outcome` | 最终结论（$o_t$） | `accept \| revise \| reject \| defer` |
| `rejected_alternatives` | 明确被否决的备选思路（可选） | 字符串数组；`query` 时置顶提醒防重踩 |

> **公私分流**：通用脱敏决策记入 `<skill-dir>/evals/decisions.jsonl`；涉及公司内部路径、私密故障日志或 NDA 上下文的决策，统一记入 `$SKILL_OVERLAY_DIR/<skill-name>/decisions.jsonl`，由 `decision_log.py query --include-overlay` 运行时合并查看。
