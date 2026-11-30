# Python 3.14 与多线程执行

验证日期：2026-11-30。

## 已启用的支持

项目 `.python-version` 使用 `3.14+gil` 明确选择普通 CPython 3.14；保留库最低 Python 3.11 以兼容现有用户。
本地 `.venv` 已迁移到 3.14。CI 增加 3.14，与 3.11/3.12/3.13 并列运行完整测试及三个生成工程的安装验收。
新建工程可指定 `--python-version 3.14`，输出 `requires-python >=3.14` 和 `.python-version`。

LangGraph 原生执行器会使用线程执行可以并行的同步节点。本次增加显式线程并发上限，
不改变 DAG 的依赖顺序；两个同时写同一字段的节点仍需 reducer。

```bash
uv sync --locked --extra dev --extra langchain --extra mcp --extra cli --extra langfuse
uv run graphgpt doctor
uv run graphgpt run examples/multithreaded/workflow.yaml --input '{"iterations":1000000,"results":[]}' --max-concurrency 2
uv run graphgpt init /tmp/my-314-agent --template loop --python-version 3.14
```

Python 调用保持原生形式：`graph.invoke(payload, {"max_concurrency": 4})`。
CLI 的 `--max-concurrency` 优先于 `--config` 中的同名字段，必须大于零。

测试用两个相互等待的节点证明执行发生在不同工作线程，并在三轮执行中验证 reducer 合并结果。
节点代码应使用局部数据；跨线程共享的业务状态由调用方加锁。先在单一线程配置 Registry、编译图，
再并行运行节点；本次不宣称 Registry 动态修改、同时编译不同项目或共享同一 checkpoint 线程安全。
`AsyncTaskRunner` 仍由一个事件循环拥有，不能把同一实例跨线程使用。

## 本地验收结果

普通 CPython 3.14.2：**201 passed / 1 xfailed**，覆盖率 **94.16%**。
Ruff、mypy、源码包和 wheel 构建通过；Branch、Loop、Tool-use 三个生成工程均完成隔离安装、
导入、校验、编译和运行。示例输出两个不同工作线程 ID，节点校验和一致。
预期失败仍为既有上游 #9344。远程 CI 已配置，尚未运行。

## 无 GIL 模式：上游依赖阻塞，尚未启用

普通 3.14 的线程适合 I/O 并发，不能保证纯 Python CPU 计算在多个核心同时运行。
真正无 GIL 需要独立的 `3.14t` 构建，不能通过普通解释器的开关转换。

本机已安装 CPython 3.14.6 free-threaded 并实际尝试锁文件安装：

- 核心路径 `langgraph → langgraph-sdk → orjson==3.11.9` 无法构建。
- Agent Server 路径 `langgraph-cli[inmem] → langgraph-api → orjson` 同样受阻。
- 构建错误明确为 `orjson v3.11.9 does not support free-threaded Python`。
- 上游源码的实验构建开关并不代表无 GIL 支持，模块仍声明 `Py_MOD_GIL_USED`。

因此没有绕过依赖检查、替换第三方实现或强行设置 `PYTHON_GIL=0`。
`graphgpt init --python-version 3.14t` 会在生成文件前明确拒绝，避免产出无法安装的工程。
`graphgpt doctor` 报告实际 free-threaded build 与 GIL 状态。
`graphgpt run ... --require-free-threading` 在执行前检查，执行后再次检查，GIL 开启时失败。
后置检查不能回滚执行期间已发生的外部副作用。

解除无 GIL 支持限制需要：上游提供支持自由线程的 JSON 依赖及其兼容 SDK，
然后通过完整依赖导入、节点执行期间 GIL 状态断言、并发回归和服务端验收，才能启用 3.14t 默认环境。
目前 CI 只承诺普通 3.14，不添加已知必败的 3.14t 安装任务。

## 官方依据

- [Python 自由线程文档](https://docs.python.org/3.14/howto/free-threading-python.html)：独立解释器构建、扩展可能重新启用 GIL、检测实际状态。
- [uv Python 版本选择](https://docs.astral.sh/uv/concepts/python-versions/)：`3.14t` 与普通 `3.14` 的选择。
- [orjson 构建检查](https://github.com/ijl/orjson/blob/master/build.rs)：自由线程构建限制；本次结论以锁定版本实际构建结果为准。

## CPU 多核执行：CpuNodePool

新增显式拥有生命周期的 `CpuNodePool`，使用 `spawn` 进程池，将纯 CPU 节点分发到独立进程，
绕开普通线程的 GIL 限制。此能力不依赖 3.14t，不代表已解除 orjson 的自由线程限制。
图调度、checkpointer 和模型/工具运行仍在主进程；只把显式绑定的函数和状态快照发送给工作进程。

```python
from graphgpt import CpuNodePool, compile_workflow
from my_cpu_nodes import calculate  # 可导入模块中的同步函数：state dict -> update dict

if __name__ == "__main__":
    with CpuNodePool(max_workers=2) as pool:
        graph = compile_workflow("workflow.yaml", bindings={"cpu": pool.node(calculate)})
        result = graph.invoke({"iterations": 1000000}, {"max_concurrency": 2})
```

YAML 节点使用 `use: registry:cpu`。`pool.node(...)` 同时提供 invoke/ainvoke，池在同一上下文内
可跨节点、多轮执行复用。`max_workers` 限制 CPU 进程数，`max_concurrency` 限制图级并发。
发送前在调用线程序列化输入，避免队列等待期间调用方修改状态导致竞态。

可运行示例：

```bash
uv run python examples/multicore/run.py --workers 2 --iterations 10000000
```

本地示例两个工作进程分别完成计算，checksum 均为 `333333283333335000000`。
不以时间阈值判定测试通过：进程启动与序列化成本可能使短任务更慢。

边界：

- 函数必须可导入且可 pickle，参数与结果同样需可序列化；不接受 lambda、本地闭包或 async 函数。
- 函数只接收状态字典，返回状态更新字典；不跨进程传递 RunnableConfig、callbacks、runtime、interrupt 或 Command。
- 只用于受信任、无外部副作用的计算；不把任意不可信序列化数据交给 pickle。
- 同步异常和异步异常向调用方传播；关闭后不能继续提交任务，也不能重新打开同一池。
- 取消异步等待会尝试取消尚未运行的任务，**不能终止已运行的计算**；上下文退出会等待运行中的计算结束。
- 池须在 `with` 中使用，脚本须有 `if __name__ == "__main__"`，避免 spawn 重复启动。
- Registry 动态修改和同一 checkpoint 的并发写入没有因此变成线程安全。

采用进程池是因为 [Python 标准库的 ProcessPoolExecutor](https://docs.python.org/3.14/library/concurrent.futures.html#processpoolexecutor)
提供独立进程和显式生命周期。没有把完整 LangGraph 放入 InterpreterPoolExecutor：orjson 官方仍不支持子解释器，
这条路径需要单独的扩展兼容验收。

本轮增量验收：Python 3.14 全套 **206 passed / 1 xfailed**，覆盖率 **94.14%**；
Python 3.12 的 5 项 CPU 池专项测试全部通过。包含实际双进程会合、同步/异步结果合并、
输入隔离、错误传播、取消等待与池关闭测试。静态检查与源码包/wheel 构建通过。
