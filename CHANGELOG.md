# Changelog

## 0.11.2 - 2026-12-23

### Fixed

- Set the minimum GraphGPT dependency in newly generated projects and plugins to
  the builder version that generated them (`>=0.11.2,<0.12` for this release).
  Existing projects and runtime dependency ranges are unchanged.
- Keep the full-featured example on the selected Python interpreter and isolate
  the Agent Server integration test from provider credentials and tracing settings.
- Verify that the public `StateInput` API appends initial values only once on new
  threads. Test the LangGraph 1.3.5 stack separately from the locked dependencies.

## 0.11.1 - 2026-12-12

### Added

- Support `with` configuration (`action.with` / `NodeIR.config`) on `action` nodes and
  `metadata.annotations` across the v1alpha1 DSL, Graph IR, LangGraph compiler, and JSON Schema.
- Add lossless exploratory trajectory crystallization (`graphgpt.crystallize`,
  `crystallize_trajectory`, `crystallize_trajectory_file`, `load_trajectory_file`,
  `trajectory_step_from_dict`, and `CrystallizationResult.report()`).
- Add `graphgpt crystallize` CLI command with `-o/--output`, `--name`, repeatable
  `--target-artifact`, `--report`, `--report-output`, and `--keep-empty`.
- Add CI JSON Schema drift guard (`scripts/check_schema_sync.py`) and include
  `release/productization-v1` in CI push triggers.

## 0.11.0 - 2026-11-30

- Add context-managed CpuNodePool with spawn workers, sync/async node bindings, input snapshots and explicit shutdown.

- Support regular Python 3.14, pin the development interpreter, and test native multithreaded nodes.
- Add `--max-concurrency`, actual GIL diagnostics, and a free-threading requirement guard.
- Reject unsupported 3.14t templates while the mandatory orjson dependency blocks installation.

- Raise LangGraph/LangChain minimums to 1.2.22/1.5.0 and lock Core 1.8.0.
- Add tool replay policies, idempotency argument validation and stable tool-name metadata.
- Support opt-in native agent middleware bindings.
- Verify subgraph streaming, strict resume, refusal/cancellation and generated installs on Python 3.11/3.12.
- Add snapshot benchmark and document JavaScript SDK integration plan.

### Added

- Add isolated local Langfuse bootstrap and real trace/query/evaluation verification scripts.
- Audit five historical ecosystem reports against implementation and test evidence.

### Fixed

- Preserve RunnableConfig and native async model execution in `langchain:model` nodes.
- Flush Langfuse observations on CLI completion and runtime failure.

### Changed

- Add provider-independent typed decision IR with strict predicate/choice/score outputs,
  explicit refusal fallback/error/interrupt policies and synchronous/asynchronous adapters.
- Add exact-version Action Registry, typed state contracts and ordered observer hooks.
- Add native node error handlers and explicit DeltaChannel snapshot policy; require
  LangGraph >=1.2.18 and test parallel/subgraph recovery and long-thread replay.
- Add process-local AsyncTaskIR/runner with idempotency, exclusive resources,
  cancellation, timeout, interrupt resume and parent-associated results.
- Add evaluation manifests, read-only Langfuse Observations v2 evaluation and compiler trace identity.
- Use Langfuse SDK >=4.7,<5 for the optional tracing/evaluation extra, with bounded time
  filters, cursor pagination and trace/observation identifiers in evaluation records.
- Preserve new semantics in universal IR round trips; update schema, CI and examples.
- Record the still-reproducible upstream #9344 limitation through LangGraph 1.2.20.

## 0.10.1 - 2026-10-21

- 修复标准 CI 未安装 `mcp` extra，导致 MCP 契约测试无法收集的问题。

## 0.10.0 - 2026-10-21

- 增加 LangChain 官方 `MCPAdapter` 工具发现与 Registry 注册能力；
- MCP 工具保留输入 Schema、输出语义和来源 metadata，重复或未知能力明确失败；
- 增加确定性的 `graph_id`、`graph_version`、`node_id` 与 `generator_version` Trace Metadata；
- CLI 与公共 `invoke_workflow` 自动注入图身份，节点 metadata 同步携带可追踪版本。

## 0.9.0 - 2026-10-21

- 增加六类 Runtime Conformance 场景，对照生成图与手写原生 LangGraph 的执行语义；
- 增加严格的 `StateInput` / `RuntimeCommand` 边界，拒绝未声明状态字段与伪造控制输入；
- 增加节点级 `approval` DSL/IR，并映射至 LangChain HITL 的 `batched` / `per_call` 模式；
- 将兼容基线提升至 LangGraph 1.2.16、LangChain 1.4.6 与 LangGraph CLI 0.4.36；
- 增加可追溯实现状态、兼容矩阵和生成工程 CI smoke test 证据；

- 增加 `graphgpt.dev/ecosystem/v1alpha1` 框架无关调用契约；
- 增加 `graphgpt ecosystem list/export`、Dify OpenAPI Custom Tool 和 n8n callable
  sub-workflow 导出；
- 插件协议增加 `ecosystem` 能力，第三方框架适配器无需修改核心 IR；
- 导出默认使用 Bearer 认证、不写入密钥，并拒绝路径穿越和覆盖已有资产。
- 增加 `graphgpt.dev/universal/v1alpha1` 通用流程 IR，以及 `formats`、`detect`、`convert`
  命令；
- 首批支持 GraphGPT Workflow、MCP capability snapshot、Agent Skills、LangGraph graph JSON、
  Dify DSL/Custom Tool 与 n8n workflow JSON 转换；
- 每次转换生成机器可读 fidelity 报告，并支持 `--fail-on-lossy` CI 门禁；
- 插件协议增加 `converter` 能力，允许社区添加 Coze、Flowise、CrewAI 等格式适配器。

## 0.8.0 - 2026-08-22

- 增加已安装插件发现、协议验证及 human/JSON 健康检查；
- 增加 `graphgpt plugin init`，生成可独立测试、构建和发布的第三方插件包；
- 增加插件作者指南、生态目录、贡献/治理/安全/行为准则和结构化 Issue/PR 模板；
- 增加 Dependabot 与插件脚手架 CI smoke test，并完善 PyPI 项目元数据。

## 0.7.0 - 2026-08-22

- 语义与跨文件子图诊断增加 YAML SourceMap 文件、行和列；
- SourceMap 保持为非序列化上下文，规范化 IR 不泄露本机路径。

## 0.2.0–0.6.0

- 增加 Command/Send、RunnableConfig/resume、retry/cache 与子图；
- 增加版本化插件协议以及环境变量 Secret 引用和脱敏。

## 0.1.0 - 2026-08-05

- 项目正式命名为 GraphGPT，distribution 名为 `graphgpt-builder`；
- 发布 `graphgpt.dev/v1alpha1` DSL、版本化 IR 和稳定诊断模型；
- 支持原生 LangGraph 节点、边、条件路由、循环、Reducer、interrupt 与内存持久化；
- 增加 LangChain model/agent/ToolNode 适配及 LangSmith/Langfuse 观测入口；
- 增加 CLI、五个模板、`langgraph.json` 项目生成、架构 ADR 和兼容矩阵。
