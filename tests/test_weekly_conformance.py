"""Week 4-6 native/generated differential contracts, without external services."""

import asyncio
import json
import subprocess
import sys

import pytest
import yaml
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import UnknownInterruptError
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import Command, interrupt

from graphgpt import BindingRegistry, compile_workflow
from graphgpt.project import initialize_project


def generated(tmp_path, nodes, names, bindings, filename="root.yaml", memory=False):
    path = tmp_path / filename
    path.write_text(
        yaml.safe_dump(
            {
                "apiVersion": "graphgpt.dev/v1alpha1",
                "kind": "Workflow",
                "metadata": {"name": filename.replace(".yaml", "")},
                "spec": {
                    "state": {"type": "messages"},
                    "nodes": nodes,
                    "runtime": {"checkpointer": "memory"} if memory else {},
                    "edges": [
                        {"from": a, "to": b}
                        for a, b in zip(["$start", *names], [*names, "$end"], strict=True)
                    ],
                },
            }
        )
    )
    return compile_workflow(path, registry=BindingRegistry(bindings, discover_plugins=False))


def native(nodes, memory=False):
    builder = StateGraph(MessagesState)
    previous = START
    for name, action in nodes.items():
        builder.add_node(name, action)
        builder.add_edge(previous, name)
        previous = name
    builder.add_edge(previous, END)
    return builder.compile(checkpointer=InMemorySaver() if memory else None)


def normalize(events):
    return [
        (
            tuple(segment.split(":")[0] for segment in ns),
            {name: [m.content for m in update["messages"]] for name, update in value.items()},
        )
        for ns, value in events
    ]


def test_nested_namespaces_events_and_filtering(tmp_path):
    def reply(_):
        return {"messages": [AIMessage(content="ok")]}

    leaf = generated(
        tmp_path, {"reply": {"use": "registry:reply"}}, ["reply"], {"reply": reply}, "leaf.yaml"
    )
    child = generated(
        tmp_path,
        {"review": {"subgraph": {"path": "leaf.yaml"}}},
        ["review"],
        {"reply": reply},
        "child.yaml",
    )
    del leaf, child
    nodes = {
        "research": {"subgraph": {"path": "child.yaml"}},
        "research_review": {"subgraph": {"path": "leaf.yaml"}},
    }
    graph = generated(tmp_path, nodes, list(nodes), {"reply": reply})
    leaf_native = native({"reply": reply})
    handwritten = native(
        {"research": native({"review": leaf_native}), "research_review": leaf_native}
    )
    for g in (graph, handwritten):
        for ns in ("research", "research_review", "research|review"):
            assert [name for name, _ in g.get_subgraphs(namespace=ns, recurse=True)] == [ns]
        assert list(g.get_subgraphs(namespace="research_r", recurse=True)) == []
    streams = [
        normalize(g.stream({"messages": []}, stream_mode="updates", subgraphs=True))
        for g in (graph, handwritten)
    ]
    assert streams[0] == streams[1]
    assert streams[0][0][0] == ("research", "review")
    assert [m.content for m in graph.invoke({"messages": []})["messages"]] == ["ok", "ok"]
    events = list(graph.stream({"messages": []}, stream_mode="updates", subgraphs=False))
    assert [list(e) for e in events] == [["research"], ["research_review"]]


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("subgraphs", [False, True])
def test_own_thread_child_message_stream(tmp_path, asynchronous, subgraphs):
    def reply(_):
        return {"messages": [AIMessage(content="child", id="child-message")]}

    child = generated(
        tmp_path,
        {"reply": {"use": "registry:reply"}},
        ["reply"],
        {"reply": reply},
        "child.yaml",
        memory=True,
    )
    child_native = native({"reply": reply}, memory=True)

    def wrapper(g):
        if asynchronous:

            async def call(state):
                await g.ainvoke(state, {"configurable": {"thread_id": "independent-child"}})
                return {}
        else:

            def call(state):
                g.invoke(state, {"configurable": {"thread_id": "independent-child"}})
                return {}

        return call

    graph = generated(
        tmp_path,
        {"call": {"use": "registry:call"}},
        ["call"],
        {"call": wrapper(child)},
        memory=True,
    )
    handwritten = native({"call": wrapper(child_native)}, memory=True)

    async def collect(g):
        return [
            e
            async for e in g.astream(
                {"messages": []},
                {"configurable": {"thread_id": "parent"}},
                stream_mode="messages",
                subgraphs=subgraphs,
            )
        ]

    outputs = []
    for g in (graph, handwritten):
        events = (
            asyncio.run(collect(g))
            if asynchronous
            else list(
                g.stream(
                    {"messages": []},
                    {"configurable": {"thread_id": "parent"}},
                    stream_mode="messages",
                    subgraphs=subgraphs,
                )
            )
        )
        outputs.append(
            [(ns, m.content, meta["langgraph_node"]) for ns, (m, meta) in events]
            if subgraphs
            else events
        )
    assert outputs[0] == outputs[1]
    assert outputs[0] == ([((), "child", "reply")] if subgraphs else [])


def test_strict_resume_rejects_wrong_consumed_and_stale_ids(tmp_path):
    # Upstream exposes the local switch only as a reserved configurable key.
    # Keep it in this compatibility test, not the public GraphGPT contract.
    for use_generated in (True, False):
        writes = []

        def review(_, writes=writes):
            first = interrupt("first")
            second = interrupt("second")
            writes.append((first, second))
            return {"messages": [AIMessage(content="approved")]}

        graph = (
            generated(
                tmp_path,
                {"review": {"use": "registry:review"}},
                ["review"],
                {"review": review},
                memory=True,
            )
            if use_generated
            else native({"review": review}, memory=True)
        )
        config = {"configurable": {"thread_id": "review", "__pregel_strict_resume": True}}
        first = graph.invoke({"messages": []}, config)["__interrupt__"][0].id
        before = graph.get_state(config)
        with pytest.raises(UnknownInterruptError):
            graph.invoke(Command(resume={"0" * 32: "wrong"}), config)
        assert graph.get_state(config) == before
        second = graph.invoke(Command(resume={first: "yes"}), config)["__interrupt__"][0].id
        assert second != first
        before = graph.get_state(config)
        with pytest.raises(UnknownInterruptError):
            graph.invoke(Command(resume={first: "stale"}), config)
        assert graph.get_state(config) == before
        graph.invoke(Command(resume={second: "yes"}), config)
        with pytest.raises(UnknownInterruptError):
            graph.invoke(Command(resume={second: "duplicate"}), config)
        assert writes == [("yes", "yes")]


@pytest.mark.parametrize(
    "template,payload,expected",
    [
        ("branch", {"approved": True}, {"approved": True, "result": "accepted"}),
        ("loop", {"count": 0}, {"count": 3}),
        ("tool-use", {"value": 4}, {"value": 4, "result": 8}),
    ],
)
def test_generated_golden_projects(tmp_path, template, payload, expected):
    initialize_project(template, tmp_path)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json, graph; print(json.dumps(graph.graph.invoke(" + repr(payload) + ")))",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout) == expected


def test_python310_rejected_before_output(tmp_path):
    destination = tmp_path / "unsupported"
    with pytest.raises(ValueError, match=r"Python 3\.11"):
        initialize_project("branch", destination, python_version="3.10")
    assert not destination.exists()


def test_parallel_strict_resume_is_unambiguous(tmp_path):
    def review(_):
        interrupt("approve")
        return {}

    graph = generated(
        tmp_path,
        {"left": {"use": "registry:review"}, "right": {"use": "registry:review"}},
        ["left", "right"],
        {"review": review},
        memory=True,
    )
    path = tmp_path / "root.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["spec"]["edges"] = [
        {"from": a, "to": b}
        for a, b in [("$start", "left"), ("$start", "right"), ("left", "$end"), ("right", "$end")]
    ]
    path.write_text(yaml.safe_dump(doc))
    graph = compile_workflow(path, bindings={"review": review})
    builder = StateGraph(MessagesState)
    for name in ("left", "right"):
        builder.add_node(name, review)
        builder.add_edge(START, name)
        builder.add_edge(name, END)
    for g in (graph, builder.compile(checkpointer=InMemorySaver())):
        config = {"configurable": {"thread_id": "parallel", "__pregel_strict_resume": True}}
        paused = g.invoke({"messages": []}, config)["__interrupt__"]
        assert len(paused) == 2
        before = g.get_state(config)
        with pytest.raises(UnknownInterruptError):
            g.invoke(Command(resume="ambiguous"), config)
        assert g.get_state(config) == before
        g.invoke(Command(resume={i.id: "yes" for i in paused}), config)
        assert not g.get_state(config).next


@pytest.mark.parametrize("refusal", [False, True])
def test_model_refusal_does_not_trigger_tools(tmp_path, monkeypatch, refusal):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.tools import tool
    from langgraph.prebuilt import tools_condition

    calls = []

    @tool
    def lookup() -> str:
        """Look up a value."""
        calls.append("lookup")
        return "ok"

    response = (
        AIMessage(content=[{"type": "refusal", "refusal": "Cannot comply"}])
        if refusal
        else AIMessage(content="", tool_calls=[{"name": "lookup", "args": {}, "id": "lookup-1"}])
    )
    model = FakeMessagesListChatModel(responses=[response])
    monkeypatch.setattr("langchain.chat_models.init_chat_model", lambda *a, **k: model)
    generated(
        tmp_path,
        {
            "model": {"use": "langchain:model", "with": {"model": "fake"}},
            "tools": {"use": "langgraph:tool-node", "with": {"tools": ["registry:lookup"]}},
        },
        ["model", "tools"],
        {"lookup": lookup},
    )
    path = tmp_path / "root.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["spec"]["edges"] = [
        {"from": "$start", "to": "model"},
        {
            "from": "model",
            "route": {
                "use": "registry:route",
                "targets": ["tools", "$end"],
                "pathMap": {"tools": "tools", "__end__": "$end"},
            },
        },
        {"from": "tools", "to": "$end"},
    ]
    path.write_text(yaml.safe_dump(doc))
    graph = compile_workflow(path, bindings={"lookup": lookup, "route": tools_condition})
    result = graph.invoke({"messages": [("user", "test")]})
    assert calls == ([] if refusal else ["lookup"])
    if refusal:
        assert result["messages"][-1].content == response.content


def test_cancelled_tool_does_not_run_successor(tmp_path):
    from langchain_core.tools import tool

    started = asyncio.Event()
    calls = []

    @tool
    async def lookup() -> str:
        """Wait until cancelled."""
        started.set()
        await asyncio.Event().wait()
        calls.append("tool-finished")
        return "unexpected"

    def after(_):
        calls.append("successor")
        return {}

    graph = generated(
        tmp_path,
        {
            "tools": {"use": "langgraph:tool-node", "with": {"tools": ["registry:lookup"]}},
            "after": {"use": "registry:after"},
        },
        ["tools", "after"],
        {"lookup": lookup, "after": after},
    )

    async def run():
        task = asyncio.create_task(
            graph.ainvoke(
                {
                    "messages": [
                        AIMessage(
                            content="", tool_calls=[{"name": "lookup", "args": {}, "id": "c"}]
                        )
                    ]
                }
            )
        )
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert calls == []
