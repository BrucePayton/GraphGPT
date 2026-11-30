# GraphGPT

[![PyPI](https://img.shields.io/pypi/v/graphgpt-builder)](https://pypi.org/project/graphgpt-builder/)
[![Python](https://img.shields.io/pypi/pyversions/graphgpt-builder)](https://pypi.org/project/graphgpt-builder/)
[![CI](https://github.com/BrucePayton/GraphGPT/actions/workflows/ci.yml/badge.svg)](https://github.com/BrucePayton/GraphGPT/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

GraphGPT 是一个 Python 优先、面向 LangGraph 1.x / LangChain 1.x 的声明式状态图编译器。
它把版本化 YAML 编译为原生 `StateGraph` / `CompiledStateGraph`，不引入第二套运行时。

> 已发布版本：v0.10.1；本分支为待发布的 v0.11.0。GraphGPT 支持循环、条件路由和持久化，因此它并不把图限制为 DAG。

## 核心能力

- 严格的 `graphgpt.dev/v1alpha1` YAML DSL 与 JSON Schema；
- YAML → 纯领域 IR → 语义诊断 → 原生 LangGraph 编译；
- 普通边、条件边、循环、messages state、Reducer、interrupt 和内存持久化；
- Command 动态跳转、Send fan-out、retry/cache、可映射子图与跨文件诊断；
- 显式注册、受 allowlist 保护的 Python callable、LangChain Runnable、model/agent 和 ToolNode；
- 版本化第三方插件协议、插件发现/健康检查及独立插件项目生成；
- 框架无关的远程调用契约，以及 Dify Custom Tool、n8n Agent 子工作流导出；
- 环境变量 Secret 引用、诊断脱敏，以及精确到 YAML 文件/行/列的 SourceMap；
- `validate`、`inspect`、`run`、`init`、`export`、`schema`、`doctor`、`dev` CLI；
- 标准 `langgraph.json` 生成，适配 LangGraph CLI、Agent Server 与 LangSmith Studio；
- Langfuse callback、版本化节点追踪和 Observations v2 评估；保留 LangSmith 环境变量兼容；
- Chat、Branch、Loop、Tool-use、RAG 五个离线可运行模板。

## 快速开始

```bash
pip install graphgpt-builder
graphgpt init ./my-agent --template branch
cd my-agent
uv sync
uv run graphgpt validate workflow.yaml
uv run graphgpt run workflow.yaml --input '{"approved": true}'
```

若要使用 `graphgpt dev` 的官方 CLI 委托，可在生成的项目中执行
`uv add "graphgpt-builder[cli]>=0.10,<0.11"`（0.11 发布后可升级）。Langfuse 追踪同理使用 `langfuse` extra，
LangSmith SDK 已随核心 LangGraph 生态安装并通过标准环境变量启用。

在 Python 中也可以只采用编译器核心：

```python
from graphgpt import BindingRegistry, StateInput, invoke_workflow

registry = BindingRegistry({"step": lambda state: {"result": "ok"}})
print(invoke_workflow("workflow.yaml", StateInput({}), registry=registry))
```

`StateInput` 与 `RuntimeCommand` 是显式的信任边界：普通 JSON 只能作为已声明状态字段，不能
伪装成 resume / goto / update 等控制指令。需要原生高级 API 时仍可使用 `compile_workflow`。

通过 LangChain 官方 MCP Adapter 发现并注册远程或进程内工具：

```python
from graphgpt import BindingRegistry

registry = BindingRegistry()
references = await registry.add_mcp_tools("https://example.com/mcp", namespace="remote")
# references 可直接用于 langchain:agent / langgraph:tool-node 的 with.tools
```

安装时使用 `pip install "graphgpt-builder[mcp]"`。MCP 输入 Schema、输出内容块和服务器来源
metadata 均由官方适配器保留；空工具集、重复名称和 Registry 覆盖会明确失败。

## 插件生态

创建一个可独立测试、构建和发布到 PyPI 的社区插件：

```bash
graphgpt plugin init ./graphgpt-acme --name acme
cd graphgpt-acme
uv sync --extra dev
uv run pytest
uv build
```

安装插件后可检查 entry point、协议版本和能力声明：

```bash
graphgpt plugin list
graphgpt plugin list --output json
```

插件作者指南见 [`docs/PLUGINS.md`](docs/PLUGINS.md)，已验证集成和社区插件目录见
[`ECOSYSTEM.md`](ECOSYSTEM.md)。第三方插件在独立包中维护，不会把 provider SDK 引入核心。

## 智能体框架生态

GraphGPT 不复制 Dify 或 n8n 的执行引擎，而是把图暴露为稳定的工具契约，再生成框架原生、
可审查的薄适配资产：

```bash
graphgpt ecosystem list

# 导入 Dify 的 Custom Tool（OpenAPI）
graphgpt ecosystem export workflow.yaml \
  --target dify \
  --base-url https://graphgpt.example.com \
  --output dist/dify

# 导入 n8n 并作为 sub-workflow / AI workflow tool 调用
graphgpt ecosystem export workflow.yaml \
  --target n8n \
  --base-url https://graphgpt.example.com \
  --output dist/n8n
```

两种导出都包含 `graphgpt.contract.json`。默认契约采用 Bearer 认证，不会把密钥写入文件；
n8n 工作流默认保持未激活，导入后需显式选择凭据。`base-url` 指向部署方提供的 GraphGPT
执行端点，核心包不会另起一套应用服务器。详细契约和第三方适配器扩展方式见
[`docs/ECOSYSTEM_ADAPTERS.md`](docs/ECOSYSTEM_ADAPTERS.md)。

## 通用流程转换器

GraphGPT 使用 `graphgpt.dev/universal/v1alpha1` 统一 IR 在 MCP、Agent Skills、GraphGPT
Workflow、LangGraph 图结构、Dify 与 n8n 之间转换。每次转换都会生成 `conversion-report.json`，
明确标注 `exact`、`adapted`、`lossy` 或 `unsupported`：

```bash
graphgpt formats
graphgpt detect ./some-asset

graphgpt convert ./some-asset \
  --from auto \
  --to mcp \
  --base-url https://graphgpt.example.com \
  --output ./converted

# CI 中拒绝有损转换
graphgpt convert ./workflow.yaml --to skill --output ./skill --fail-on-lossy
```

转换器不执行输入代码。MCP 输出是能力快照、LangGraph 输出是结构 JSON；需要运行时的目标
通过安全的 HTTP/MCP 工具边界连接原执行引擎，避免把任意 Python 或厂商节点静默改写为
错误语义。完整矩阵和扩展协议见
[`docs/UNIVERSAL_CONVERTER.md`](docs/UNIVERSAL_CONVERTER.md)。

## 最小 DSL

```yaml
apiVersion: graphgpt.dev/v1alpha1
kind: Workflow
metadata:
  name: hello
spec:
  state:
    fields:
      result: {type: string}
  security:
    allowedModules: [my_agent]
  nodes:
    hello:
      use: python:my_agent.nodes.hello
  edges:
    - {from: $start, to: hello}
    - {from: hello, to: $end}
```

`graphgpt validate` 不导入节点代码或访问网络。只有 `compile` / `run` 阶段才解析绑定，
且 `python:` 引用必须位于 `security.allowedModules` 中。

`langchain:agent` 节点可声明逐工具审批，审批直接映射至官方 HITL middleware：

```yaml
approval:
  mode: per_call
  tools:
    write_file:
      allowedDecisions: [approve, reject]
```

审批工作流必须配置 checkpointer；每个 `per_call` 中断按 interrupt ID 独立恢复。

## 架构

核心依赖方向固定为：`domain <- application <- adapters/CLI`。DSL 模型不会直接泄漏到
LangGraph 编译器，LangSmith 和 Langfuse 也只是外层观测适配器。详见
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 和
[`docs/RESEARCH.md`](docs/RESEARCH.md)。长期路线见
[`docs/PROJECT_PLAN.md`](docs/PROJECT_PLAN.md)。

每个节点和标准调用都会携带 `graph_id`、内容寻址的 `graph_version`、`node_id` 与
`generator_version`、`compiler_version`；Langfuse 可按这些字段查询节点观测与评估。
本地真实服务验证、凭据配置和重跑步骤见 [本地 Langfuse](docs/LOCAL_LANGFUSE.md)。
历史周报逐项适配结论及未支持边界见 [生态适配审计](docs/ECOSYSTEM_AUDIT.md)。

## 开发

```bash
uv run ruff check .
uv run mypy
uv run pytest --cov=graphgpt
uv build
```

欢迎提交 bug、RFC、集成和社区插件。参与前请阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)、
[`GOVERNANCE.md`](GOVERNANCE.md)、[`SECURITY.md`](SECURITY.md) 与
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)。

许可证：Apache-2.0。

## 0.11 编译器能力更新

新增类型化 Decision、精确版本 Action Registry、节点异常恢复和 DeltaChannel 快照策略。
同时提供进程内异步任务生命周期及 Langfuse 评估清单/Observation 查询适配器。
使用方法和验证边界见 [Typed workflows](docs/TYPED_WORKFLOWS.md)，
可运行示例位于 [examples/typed-decision](examples/typed-decision)。

本次生态升级、工具重试安全和 JavaScript 后续方案见 [第 4–6 期验收报告](docs/WEEKLY_4_6_ACCEPTANCE.md)。

Python 3.14 多线程运行：`uv run graphgpt run workflow.yaml --max-concurrency 4`。
项目默认解释器已选择普通 3.14；无 GIL 模式仍受上游依赖阻塞，见 [Python 3.14 支持与实测边界](docs/PYTHON_314.md)。

CPU 密集型节点可使用 `CpuNodePool` 获得多进程并行：
`uv run python examples/multicore/run.py --workers 2`。使用方式与取消边界见 [多核执行说明](docs/PYTHON_314.md#cpu-多核执行cpunodepool)。
