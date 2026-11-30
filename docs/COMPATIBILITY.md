# 兼容矩阵

验证日期：2026-11-30。

| GraphGPT | Python | LangGraph | LangChain | LangSmith | DSL |
|---|---|---|---|---|---|
| 0.10.x | 3.11–3.13 | >=1.2.16,<2.0 | >=1.4.6,<2.0 | >=0.4,<1.0 | v1alpha1 |
| 0.11.x（本次修订） | 3.11–3.14 | >=1.2.22,<2.0 | >=1.5.0,<2.0 | >=0.4,<1.0 | v1alpha1 / IR 0.5 |

最低兼容组合为 `langgraph==1.2.22`、`langchain==1.5.0`、
`langchain-core==1.8.0` 与 `langgraph-cli==0.4.36`。`uv.lock` 当前记录的已验证组合为
`langgraph==1.2.22`、`langchain==1.5.0`、`langchain-core==1.8.0` 与
`langgraph-cli==0.4.37`。CI 配置覆盖 Python 3.11、3.12、3.13 和 3.14，并另跑最低兼容组合。

生成的 Branch 项目通过 `langgraph validate`、`langgraph dev` 启动和 `/ok` 健康检查。
Runtime Conformance Suite 对比手写原生图与生成图，覆盖首次执行、并行状态合并、中断恢复、
并行恢复、子图恢复和历史分支六类语义。

0.11 新增并行/子图异常恢复、三种流模式、105 次更新后的 DeltaChannel 回放与
历史 checkpoint 隔离测试。#9344 在 1.2.22 仍可复现：新线程的原生 Command(update)
可能重复应用 reducer 更新；保留明确的 xfail，首次输入应使用 StateInput。
Typed Decision、Action、异步任务与评估边界见 [Typed workflows](TYPED_WORKFLOWS.md)。

GraphGPT 仅从集中适配器使用 LangGraph 公共 API。LangChain HITL 的 `per_call` 模式需要
1.4.6 或更高版本；审批恢复必须启用 checkpointer。Langfuse SDK >=4.7,<5 是可选依赖，
评估使用 Observations v2（Cloud / 自托管 v4+）；插件协议独立
版本为 `graphgpt.dev/plugin/v1alpha1`。

首方 MCP 运行时适配通过 `graphgpt-builder[mcp]` 安装，使用
`langchain.mcp.MCPAdapter`。该命名空间当前仍是 LangChain beta API；远程 HTTP、stdio
和进程内服务由 FastMCP 传输层处理，GraphGPT 负责工具发现、名称冲突检查与 Registry 注册。

模型节点已验证原生 async 调用、RunnableConfig/callback 传递与 `astream_events(version="v2")`
文本增量事件，不将事件快照与 delta 自行混合归并。当前锁定 Core 为 1.8.0；JS 流式协议仍未实施。
本地 Python 3.11/3.12 验收、工具安全契约与延期边界见 [第 4–6 期验收](WEEKLY_4_6_ACCEPTANCE.md)。
Langfuse 本地接入已完成真实 Trace → Observations v2 → 节点评估闭环，见
[运行步骤与验收边界](LOCAL_LANGFUSE.md)。

普通 Python 3.14 完整验收及自由线程模式的依赖阻塞见 [Python 3.14 支持](PYTHON_314.md)。
