# 第 4–6 期周报实施与验收

核验日期：2026-11-22。基于本地真实源码实施；第 6 期为版本基线，第 4、5 期作为增量验收范围。

## 已落实

- 最低 LangGraph 升为 1.2.22，可选 LangChain/MCP 升为 1.5.0；主锁文件固定 Core 1.8.0。示例锁文件同步更新。
- CI 增加 Python 3.12，保留 3.11/3.13；最低版本组合纳入专项测试。尚未提交或触发远程 CI，下面是本地结果。
- 生成工程新增明确的构建配置，避免多个顶层模块导致安装失败；`graphgpt init --python-version 3.10` 在创建目录前拒绝。默认最低版本仍为 3.11。
- 嵌套子图精确命名空间匹配、共享前缀隔离、事件顺序、子图事件开关，以及独立 checkpoint 线程中的同步/异步消息流，与手写原生图对照。
- Strict Resume 覆盖错误 ID、连续中断的过期 ID、已消费 ID 和并行审批的歧义输入，失败后 checkpoint 不变且受保护操作只执行一次。
- 标准拒绝内容块不触发工具，普通工具调用正常执行，取消异步工具后不运行后继节点。
- 工具重试契约、服务提交后响应丢失的同步/异步测试、缺失幂等键拒绝、多工具名称与 node_id/graph_id 回调映射。
- 原生 Middleware 绑定入口及 ModelRouter/AutoMode 最小原型测试，默认不启用 Beta 能力。
- DeltaChannel 增加频率 1000 的回归与可重复性能脚本。

## 验收证据

本地最终结果：Python 3.11.13 与 3.12.11 各 **193 passed / 1 xfailed**，无跳过；
Python 3.11 行覆盖率 **94.12%**。Ruff、mypy、构建及 Agent Server 启动/健康检查均通过。
预期失败为已确认的上游 #9344，Beta 警告不作为通过能力的额外保证。

`tests/test_weekly_conformance.py`、`tests/test_tool_retry_safety.py`、
`tests/test_decision_middleware.py` 和既有完整套件覆盖上述场景。
Python 3.11.13 / 3.12.11 的独立环境中，Branch、Loop、Tool-use 三个工程均通过：
**安装构建出的 wheel 和生成工程 → 导入 graph → Validate IR → Compile → Invoke**。
复验入口：

```bash
uv sync --locked --extra dev --extra langchain --extra mcp --extra cli --extra langfuse
uv run pytest --cov=graphgpt --cov-fail-under=90
uv run ruff check .
uv run mypy
uv build
uv run python scripts/verify_generated_projects.py --wheel dist/graphgpt_builder-0.11.0-py3-none-any.whl --python 3.11
uv run python scripts/verify_generated_projects.py --wheel dist/graphgpt_builder-0.11.0-py3-none-any.whl --python 3.12
uv run python scripts/benchmark_delta.py
```

生成工程在工程目录运行，`workflow.yaml` 与 `nodes.py` 保持共同部署；这里未承诺把 YAML 打包为独立可迁移的 Python 库资源。

### 快照基准

本机 InMemorySaver，1005 次更新，每组读取 10 次取中位数。结果仅是微型基准，不能推断生产数据库性能。

| snapshot_frequency | 写入秒数 | 读取中位数（毫秒） | 内存结构序列化字节 | 恢复 |
|---|---:|---:|---:|---|
| 100 | 0.667 | 0.172 | 2,474,522 | 通过 |
| 1000 | 1.602 | 0.156 | 2,466,271 | 通过 |

两组最终状态 SHA-256 相同：`0075ba7f2ba123ff3c5e6a07e99adcf16c1bb64a37f6b4c2535a3c1292a62336`。
字节数是 saver 的 storage/blobs/writes 序列化体积，不是数据库持久化字节数；时延随机器与负载变化。
本次没有依据此微型基准改变默认频率 100。

## 工具重试契约

```yaml
nodes:
  orders:
    use: langgraph:tool-node
    with:
      tools: [registry:create_order]
      toolPolicies:
        registry:create_order:
          side_effect: write
          idempotency_key: request_id
    retry:
      maxAttempts: 2
```

`toolPolicies` 按工具绑定引用索引；`side_effect` 仅接受 `read` / `write`。
节点重试会重放整批工具，所有工具都必须声明安全策略。写工具需要非空字符串幂等参数，
由外部服务持久化去重；Builder 不生成随机键、不缓存业务结果，也不保证 exactly-once。
首次请求提交后响应丢失，测试服务按相同 `request_id` 返回同一订单：两次尝试、一次业务写入。
未声明策略或不带幂等键的写工具启用节点重试时在编译前报 `GRAPHGPT-TOOL-001`。
没有节点重试时维持一次尝试；没有新增自动重试。
带工具的 Agent 禁止整体节点重试，因为重新运行模型可能生成不同参数；请在工具层建立受控重试。
工具实现、远程 SDK 自带重试，以及任意自定义 `python:` 节点的内部行为不在此检查范围内。
`toolPolicies` 的调用时参数守卫仅作用于 `langgraph:tool-node`，不对 Agent 内部工具作相同保证。

## 可选决策 Middleware

由应用先创建 LangChain 原生 `ModelRouterMiddleware` / `AutoModeMiddleware` 实例，再通过
`BindingRegistry({"router": router, "risk": risk})` 注册：

```yaml
use: langchain:agent
with:
  model: openai:gpt-5-mini
  middleware: [registry:router, registry:risk]
```

入口验证实例为原生 AgentMiddleware，顺序保持配置顺序，既有 HITL Middleware 追加在其后。
固定 classifier 测试证明模型路由答案保留、选中模型正确、风险分类拦截副作用、分类失败传播，
关闭配置时原先 Agent 构造不变。Router 每次 before_agent 调用一次分类器，AutoMode 每次受管工具
调用前分类；实际金额、供应商效果、异步 Beta 全链路尚未实测。风险分类不能替代幂等性或审批。

## 已知限制和延期项

- 上游 #9344 在 1.2.22 仍复现：新线程 `Command(update=...)` 重复应用 reducer 更新。
  仅已知受影响版本标记 xfail；首次输入继续使用普通状态或 `StateInput`。
- 本地 Strict Resume 开关目前位于保留的 `configurable.__pregel_strict_resume`；兼容测试隔离使用它，
  没有将私有开关加入 DSL 或宣称所有恢复请求自动启用严格模式。调用方仍须持有正确 interrupt ID。
- 本轮未新增远程客户端，未声称完成 SSE 故障注入、跨语言协议一致性或云端 Trace 项目归属验收。
  既有 tracing 测试验证本地配置与回调；真实 LangSmith 归属需凭据环境验证。
- Python 3.13 已配置 CI，本轮本地实测范围为 3.11/3.12。

## JavaScript 接入方案（按用户确认，暂不实施）

优先采用 TypeScript SDK 客户端连接既有 Python Agent Server，保持 Python 编译器为唯一执行语义来源。
第一阶段无需复制 IR 编译器或增加浏览器内执行器。独立 npm 包负责类型化调用、流取消与 checkpoint 历史。

1. 先约定事件字段：graph_id、node_id、namespace、event_id、checkpoint_id、event_type、payload。
   保留原始事件，区分 delta 与快照；按 thread_id + event_id 去重，不用内容文本去重。
2. AbortSignal 应同时停止消费并向服务端取消运行；以阻塞工具后的后继计数证明取消后无新增副作用。
   已提交的外部写入不能靠取消撤销。
3. 历史分页保留完整 checkpoint config；固定静态历史验证无重复无遗漏。fork 后切换 thread/checkpoint
   归属，旧流事件不能进入当前视图。
4. 模拟 SSE 在数据块中断、读到 ID 后中断和切换线程时断连，验证 Last-Event-ID、游标及事件顺序。
5. 比较 create/stream/协议调用的 Trace 项目元数据；具备凭据后再验证真实项目归属。
6. 只有明确需要 Node.js 服务端独立执行时，才增加 LangGraph.js 编译后端，并共享黄金输入与规范化轨迹。

依赖版本在实际实施时重新核验官方发布和锁文件，不因为周报版本直接引入 JS 执行依赖。

## 官方依据

- [LangGraph 1.2.22](https://github.com/langchain-ai/langgraph/releases/tag/1.2.22)
- [独立线程子图流修复 #9698](https://github.com/langchain-ai/langgraph/pull/9698)：独立子图消息保留自身命名空间，顶层可为 `()`，不强行改写成父节点。
- [子图完整命名空间匹配 #9615](https://github.com/langchain-ai/langgraph/pull/9615)
- [LangChain 1.5.0](https://github.com/langchain-ai/langchain/releases/tag/langchain%3D%3D1.5.0)
