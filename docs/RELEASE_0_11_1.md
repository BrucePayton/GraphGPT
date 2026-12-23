# GraphGPT v0.11.1 发布审查稿

2026-12-22 · 产品化测试候选。此轮只面向 `release/productization-v1`，不执行正式发布。

## 变更范围

以 `5d79394aa726b42d23f01f07e450ab1f12bd5c15` 为基线。本轮修正版本信息、工程模板和手动发布标签，完善新线程状态及本地服务检查。CI 使用独立环境检查候选依赖，保留原生产锁和最低版本通道。

本版本支持在工作流中配置版本化动作，保留元数据注解，把探索轨迹按目标产物反向切片并生成确定性工作流。评估侧切换到 Langfuse，保留既有 LangSmith 环境变量兼容。请重点审查动作参数透传、血缘裁剪边界、插件兼容性与评估适配层迁移。图优化和动态工具治理单独交付。

## 提交及验收证据

| 提交 | 交付 | 重点证据 |
|---|---|---|
| ea4f4dd | 类型化决策与版本化动作 | tests/test_decisions_actions.py |
| 046d37d、e0894ed | Langfuse 评估与生态兼容性 | tests/test_langfuse_evaluation.py、docs/ECOSYSTEM_AUDIT.md |
| d2cac9c | 运行安全与多核执行 | tests/test_runtime_security.py、tests/test_runtime_recovery.py、tests/test_cpu_pool.py |
| 7cccf30 | 发布解释器 | .github/workflows/publish.yml |
| bb7dd70 | 轨迹、动作配置及元数据 | tests/test_crystallize_and_action_with.py |
| f04c3b6 | 协作与集成边界 | AGENTS.md |
| c9cc691 | 结晶 CLI、版本与 Schema 校验 | tests/test_crystallize_cli_and_schema_guard.py、scripts/check_schema_sync.py |
| 5d79394 | 示例工程锁文件 | examples/full-featured/uv.lock、tests/test_full_featured_example.py |
| 本地发布补丁 | README 版本、发布标签、生成项目与插件依赖、双锁检查 | tests/test_project.py |

## 审查结论与风险

- 发现 README 仍写待发 v0.11.0，手动发布入口也默认选择旧标签。补丁标明分支版本并取消默认发布标签。生成项目和插件以构建器版本为依赖下限，当前为 `>=0.11.1,<0.12`。用户项目自身初始版本保留 0.1.0。
- 公开安装前确认 v0.11.1 已在目标索引可用，否则生成的项目可能无法解析。候选验证使用本地 wheel。无 PyPI 发布或已上线声明。
- 下游应复核动作配置、注解和工作流结晶产物。合入前需按最终分支头重新跑 CI，核查轮子和源码包、审批及发布权限。若验证未通过，保留当前主线和发布标签，仅修订候选分支。

## 产品化候选验收

2026-12-22 以独立的发布补丁进行本地准出复核。根目录及示例锁文件保持原样。生产锁定组合为 LangGraph 1.2.22、LangChain 1.5.0、Core 1.8.0、Checkpoint 4.3.0、Prebuilt 1.1.0、CLI 0.4.37。

| Python | 全量通过 | 预期失败 | 覆盖率 | 本地 Agent Server | 从零安装黄金样例 |
|---|---:|---:|---:|---|---:|
| 3.11.13 | 219 | 1 | 93.99% | 通过 | 3/3 |
| 3.12.11 | 219 | 1 | 93.99% | 通过 | 3/3 |
| 3.13.5 | 219 | 1 | 93.99% | 通过 | 3/3 |
| 3.14.2 | 219 | 1 | 93.99% | 通过 | 3/3 |

- 四套 Python 环境均使用 `uv sync --locked --all-extras`，通过 `uv pip check`。测试含 CLI 配置、回环地址健康检查和 full-featured 示例。CLI 关闭使用统计和版本查询。Ruff、mypy、Schema 同步、Git 差异空白检查均通过。
- 独立构建的 wheel 在四个解释器上分别新建环境安装 Branch、Loop、Tool-use，验证生成、导入、校验及调用结果。共 12/12 通过。未从公开索引安装 GraphGPT 候选。
- #9344 仅在新线程直接传原生 Command(update) 且出现特定重复结果时记预期失败。新增公开 API 强制测试，验证传 StateInput 只追加一次，并拒绝直接传原生 Command。两项上游 Beta 警告保留。
- 交叉检查将本候选 wheel 安装到 Python 3.12 的 LangGraph 1.3.5、LangChain 1.7.1 环境，218 通过、1 项预期失败、1 项服务启动另列。CLI 0.5.2 的嵌入式 gRPC 在测试机上连接回环端口被拒绝。新版组合仍待准出，发布分支不升级锁文件。
- 独立的新版本 CI 在 Python 3.12 从构建后的 wheel 安装测试依赖，执行包含 Agent Server 的全量测试。若本地开发环境限制回环 gRPC，请检查远端 CI 的完整结果再决定是否升级。

## 复跑

在本工作树使用 uv 和 Python 3.11–3.14。每个版本单独运行，3.14 对应默认 GIL 构建。以下以 3.12 为例。

```bash
uv sync --locked --all-extras --python 3.12
uv run --no-sync ruff check .
uv run --no-sync mypy
uv run --no-sync python scripts/check_schema_sync.py
uv run --no-sync pytest --cov=graphgpt --cov-fail-under=90
uv build --wheel
uv run --no-sync python scripts/verify_generated_projects.py --wheel dist/graphgpt_builder-0.11.1-py3-none-any.whl --python 3.12
```

正式发布仍需审阅分支差异、远端 CI 以及明确发布授权。本地验证不改变远端分支、版本标签或 PyPI 状态。
