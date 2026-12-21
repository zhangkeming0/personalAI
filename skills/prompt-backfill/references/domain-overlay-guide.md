# 私有领域 Overlay 挂载协议（Domain Overlay Guide）

为了保证通用 Skill 可以安全版本化、跨设备复用且不泄露 NDA/公司代码/个人隐私，**领域特化规则与私有上下文严禁写入通用 Skill 仓库**，统一通过本地私有 Overlay 挂载。

## 推荐本地目录约定

将本机私密扩展文件放在独立于公开 Git 仓库的路径（通过环境变量 `$SKILL_OVERLAY_DIR` 指定，默认放在本机 Agent 配置目录的 `private-overlays/` 下），例如：

```text
$SKILL_OVERLAY_DIR/prompt-backfill/
├── eda-instantiation.md      # 特定工程领域实例化查表（如仿真器/硬件/内部工具链）
├── vault-audit-order.md      # 个人知识库/笔记系统的特定审计步骤
└── personal-heuristics.md    # 个人偏好排序、回答准则与历史决策索引
```

## 加载与脱敏规则

1. **按需读取**：当用户提问命中某特定领域（如 EDA 仿真、全库知识审计或个人重大决策），且本地 Overlay 目录存在对应文件时，Agent 按需读取该文件作为领域实例化补充。
2. **缺失优雅降级**：若在新机器或 CI 环境中不存在私有 Overlay，仅执行通用 `SKILL.md` 规则，不报错、不捏造私有上下文。
3. **发布门禁隔离**：任何提交至 `skills/prompt-backfill/` 的改动必须通过 `skill-gate check --visibility public` 检验，确保 0 本地绝对路径、0 内部项目代号、0 个人敏感信息泄露。
