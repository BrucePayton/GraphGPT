# GraphGPT (`dag-graph-builder`) 开发协作规范

本仓库维护 `graphgpt-builder`：面向版本化 YAML 工作流（`graphgpt.dev/v1alpha1`）的声明式、可扩展编译器，负责将工作流定义编译为确定性 `GraphIR` 与原生 LangGraph 运行图，并提供轨迹反向血缘切片与 DAG 结晶能力。本仓库在产品化平台中作为 AskData（`free-style-report`）与 DSC（`dsc-productization-v1`）的上游工作流编译与校验引擎。

## 工作区与分支管理

1. **产品化默认集成分支**：当前仓库的产品化默认开发、集成与交付基线分支为 `release/productization-v1`（与主控仓 `free-style-report` 的 `release/productization-v1` 对齐）。未经用户明确授权，严禁直接向 `main` 或历史 `codex/*` 特性分支合入产品化集成改动。
2. **独立 worktree 开发**：只读分析直接查看现有工作区；任何代码或契约修改任务必须从更新后的 `release/productization-v1` 新建独立 worktree：

   ```bash
   git status --short --branch
   git fetch origin release/productization-v1 2>/dev/null || true
   task_name=action-with-validation
   task_dir=$(mktemp -d "${TMPDIR:-/tmp}/dag-graph-builder.XXXXXX")
   git worktree add -b "wt/$task_name" "$task_dir/worktree" release/productization-v1
   ```

   每个任务使用简短、唯一的英文短横线任务名，在各自的 worktree 中完成编辑、静态检查、单测与 Schema 同步。
3. **任务收口清理**：任务一旦完成合入且工作区干净，**必须立即清理已完成的工作树目录与本地任务分支**，严禁遗留已完结的 `wt/*` 分支或悬空 worktree：依次执行 `git worktree remove "$task_dir/worktree"`、`git worktree prune`，并在确认分支已合入 `release/productization-v1` 后执行 `git branch -d "wt/$task_name"`。

## 多智能体分工与跨仓联动规范

本项目与 `free-style-report` 共同由 **Gemini（Neon / Carbon）** 与 **DeepSeek（`deepseek-v4.1-flash`）** 按职责分工协同推进，严禁角色越界与无契约并行改码：

1. **角色职责边界**
   - **Gemini · Neon（架构分析与契约设计）**：负责 DSL / IR / 编译器与插件协议审查、跨仓契约对齐（如与 AskData 链路沉淀桥接层核对字段）、缺陷根因定位及改造方案设计。默认只读分析，不直接修改生产代码。
   - **Gemini · Carbon（功能开发与工程落地）**：负责依据 Neon 方案或用户指令，在独立 `wt/*` worktree 中完成源码改造、JSON Schema 同步、静态门禁与单测自验；获得授权后合入 `release/productization-v1`、清理临时 worktree，并向 DeepSeek 输出精确的提交号、测试范围与验收判据。
   - **DeepSeek（`deepseek-v4.1-flash`，独立测试与准出签核）**：负责独立回归测试（含全量 `pytest`、覆盖率门禁及与 `free-style-report` 的跨仓联调验收）与上线准出签核。发现缺陷时提供最小复现用例、实际报错与代码定位回传 Gemini 闭环；未经授权不直接合入业务改动。
2. **跨仓联动总控与串行门禁（AskData × GraphGPT）**
   - 主仓 `free-style-report`（`release/productization-v1`）为跨仓联动的**唯一发起方与总控方**，本仓库为**上游契约与引擎生产方**。
   - 联动任务严格遵循 **“契约先行 → 本仓库（`dag-graph-builder`）先合入 `release/productization-v1` 并锁定 SHA → 下游 `free-style-report` 完成适配与跨仓联调 → DeepSeek 联合验收签核”** 的先后顺序。
   - 当前轮次未完成双仓合入、worktree 清零与联合验收签核前，严禁开启下一轮跨仓并发改造。
   - 跨仓交接报告必须同时给出双仓的目标分支名、精确提交 SHA、验证命令、实际通过/跳过状态及 `git worktree list` 清零确认。

## 架构边界与工程红线

1. **分层架构约束**
   - `src/graphgpt/dsl/`：声明式 YAML Schema 与严格 Pydantic 模型（保持 `extra="forbid"`，禁止静默吞掉未知字段）。
   - `src/graphgpt/domain/` 与 `src/graphgpt/crystallize.py`：纯领域 IR、诊断模型、轨迹反向血缘切片与 DAG 结晶逻辑，保持零运行时副作用与确定性输出。
   - `src/graphgpt/application/`：`to_ir`、`validate_ir`、Ports 与用例编排。
   - `src/graphgpt/adapters/` 与 `src/graphgpt/registry.py`：LangGraph 编译适配、动作绑定与生态转换器。
2. **Schema 同步铁律**
   - 凡修改 `src/graphgpt/dsl/models.py`（包括 `WorkflowDocument`、`MetadataModel`、`NodeModel` 等公开 DSL 字段），**必须同步重新生成 `schemas/workflow-v1alpha1.schema.json`** 并随同一提交纳入版本控制，严禁代码模型与 JSON Schema 漂移。
3. **安全与确定性红线**
   - `validate` 阶段严禁导入或执行用户业务代码。
   - 严禁削弱安全 YAML 加载器、模块白名单、`secret://` 密钥引用策略（含 `action.with` 中的密钥引用校验）以及插件隔离边界。
   - 保持确定性 IR 输出与稳定诊断码（Diagnostic codes）；核心包不内置（vendor）第三方 LLM/云厂商 Provider SDK。
4. **上游产品化契约兼容性（AskData / DSC 消费方）**
   - 保持 `action` 节点的 `with` 静态/参数化配置与运行时 `state` 覆盖语义向后兼容。
   - 保持 `metadata.annotations`（承载业务假设、资源指纹、入口参数契约等结构化元信息）向后兼容。
   - 保持 `graphgpt.crystallize` 导出的轨迹切片与并行 DAG 结晶契约向后兼容；公开 DSL、IR、CLI 或插件协议的破坏性变更必须先形成契约评审并同步下游消费方。

## 验证门禁与交付规范

- **环境与依赖**：依赖以 `pyproject.toml` 与 `uv.lock` 为准（Python `>=3.11`，CI 覆盖 3.11 与 3.13）。本地优先使用 `.venv` 或 `uv run`。
- **必跑质量门禁**：每次改动交付前在当前 worktree 内依次执行并汇报真实结果：

  ```bash
  uv run ruff check .
  uv run mypy
  uv run pytest --cov=graphgpt --cov-fail-under=90
  git diff --check
  ```

  > 若在受限沙箱（如 macOS 禁止 `_multiprocessing.SemLock`）中运行，允许显式标明 `--ignore=tests/test_cpu_pool.py` 的跳过原因，并要求在非沙箱宿主机或 CI 环境中补跑完整 `pytest`。
- **跨仓联调验证**：涉及 `action.with`、`metadata.annotations`、`validate_ir` 或 `crystallize` 变更时，需配合下游 `free-style-report` 验证 `tests/chain_snapshot/test_trajectory_distillation_and_context_sync.py` 通过。
- **交付汇报**：明确说明改动原因、受影响的下游消费方（AskData / DSC / 插件）、验证命令与实际结果（含任何失败、跳过或未执行项）、目标分支与精确提交 SHA；提交、合入与推送严格遵循本轮任务已获得的明确授权，对外发版需同步更新 `CHANGELOG.md`。
