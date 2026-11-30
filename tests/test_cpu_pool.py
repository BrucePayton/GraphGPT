import asyncio
import os

import pytest

from graphgpt import CpuNodePool, compile_workflow


def calculate(state):
    return {"results": [{"pid": os.getpid(), "value": sum(i * i for i in range(state["n"]))}]}


def fail(state):
    raise ValueError("worker failed")


def invalid_result(state):
    return ["invalid"]


def mutate(state):
    state["values"].append("worker")
    return state


def test_generated_graph_cpu_nodes_sync_async(tmp_path):
    path = tmp_path / "cpu.yaml"
    path.write_text("""apiVersion: graphgpt.dev/v1alpha1
kind: Workflow
metadata: {name: cpu}
spec:
  state:
    fields:
      n: {type: integer}
      results: {type: array, reducer: add}
  nodes:
    a: {use: 'registry:cpu'}
    b: {use: 'registry:cpu'}
  edges:
    - {from: $start, to: a}
    - {from: $start, to: b}
    - {from: a, to: $end}
    - {from: b, to: $end}
""")
    with CpuNodePool(max_workers=2) as pool:
        graph = compile_workflow(path, bindings={"cpu": pool.node(calculate)})
        for result in (
            graph.invoke({"n": 500_000}, {"max_concurrency": 2}),
            asyncio.run(graph.ainvoke({"n": 500_000}, {"max_concurrency": 2})),
        ):
            assert [r["value"] for r in result["results"]] == [
                sum(i * i for i in range(500_000))
            ] * 2
            assert all(r["pid"] != os.getpid() for r in result["results"])
    with pytest.raises(RuntimeError, match="active context"):
        graph.invoke({"n": 1})


def test_isolation_failure_and_shutdown():
    with CpuNodePool(1) as pool:
        state = {"values": []}
        assert pool.node(mutate).invoke(state) == {"values": ["worker"]}
        assert state == {"values": []}
        with pytest.raises(ValueError, match="worker failed"):
            pool.node(fail).invoke({})
        with pytest.raises(TypeError, match="dict state update"):
            asyncio.run(pool.node(invalid_result).ainvoke({}))
        assert pool.node(calculate).invoke({"n": 2})["results"][0]["value"] == 1
    pool.close()
    with pytest.raises(RuntimeError, match="reopened"):
        pool.__enter__()


def test_reject_invalid_lifecycle_and_handlers():
    for workers in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            CpuNodePool(workers)
    pool = CpuNodePool()
    with pytest.raises(RuntimeError, match="active context"):
        pool.node(calculate).invoke({"n": 2})
    with pytest.raises((AttributeError, TypeError)):
        pool.node(lambda state: state)

    async def async_handler(state):
        return state

    with pytest.raises(TypeError, match="synchronous"):
        pool.node(async_handler)
    with pool, pytest.raises(RuntimeError, match="entered twice"):
        pool.__enter__()


def slow_work(state):
    import time
    from pathlib import Path

    Path(state["started"]).touch()
    time.sleep(0.3)
    return {"done": True}


def test_cancelling_wait_does_not_publish_result(tmp_path):
    async def run(pool):
        node = pool.node(slow_work)
        started = tmp_path / "started"
        task = asyncio.create_task(node.ainvoke({"started": str(started)}))
        async with asyncio.timeout(10):
            while not started.exists():
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task.cancelled()

    # Exiting joins running workers even when their caller stopped waiting.
    with CpuNodePool(1) as pool:
        asyncio.run(run(pool))
    with pytest.raises(RuntimeError, match="active context"):
        pool.node(calculate).invoke({"n": 1})


def rendezvous(state):
    import time
    from pathlib import Path

    directory = Path(state["directory"])
    (directory / str(os.getpid())).touch()
    deadline = time.monotonic() + 10
    while len(list(directory.iterdir())) < 2:
        if time.monotonic() > deadline:
            raise TimeoutError("two independent CPU workers did not start")
        time.sleep(0.01)
    return {"pid": os.getpid()}


def test_two_workers_can_be_active_together(tmp_path):
    async def run(pool):
        node = pool.node(rendezvous)
        results = await asyncio.gather(
            *[node.ainvoke({"directory": str(tmp_path)}) for _ in range(2)]
        )
        assert len({result["pid"] for result in results}) == 2

    with CpuNodePool(2) as pool:
        asyncio.run(run(pool))
