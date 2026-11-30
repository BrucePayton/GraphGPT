import asyncio

import pytest
import yaml
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from graphgpt import BindingRegistry, compile_workflow, validate_workflow
from graphgpt.domain.diagnostics import GraphGPTError


def document(policy=None, retry=True):
    config = {"tools": ["registry:create_order"]}
    if policy is not None:
        config["toolPolicies"] = {"registry:create_order": policy}
    node = {"use": "langgraph:tool-node", "with": config}
    if retry:
        node["retry"] = {"maxAttempts": 2, "initialInterval": 0.001, "jitter": False}
    return {
        "apiVersion": "graphgpt.dev/v1alpha1",
        "kind": "Workflow",
        "metadata": {"name": "safety"},
        "spec": {
            "state": {"type": "messages"},
            "nodes": {"tools": node},
            "edges": [{"from": "$start", "to": "tools"}, {"from": "tools", "to": "$end"}],
        },
    }


@pytest.mark.parametrize(
    "policy",
    [
        None,
        {"side_effect": "write"},
        {"side_effect": "typo"},
        {"side_effect": "read", "typo": True},
    ],
)
def test_rejects_unsafe_or_malformed_retries(tmp_path, policy):
    path = tmp_path / "workflow.yaml"
    path.write_text(yaml.safe_dump(document(policy)))
    assert any(d.code == "GRAPHGPT-TOOL-001" for d in validate_workflow(path))
    with pytest.raises(GraphGPTError):
        compile_workflow(path)


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("key", ["order-42", ""])
def test_committed_write_response_loss_and_key_validation(tmp_path, asynchronous, key):
    orders = {}
    attempts = []

    @tool
    def create_order(request_id: str) -> str:
        """Create one order per durable request ID."""
        attempts.append(request_id)
        orders.setdefault(request_id, f"order-{len(orders)}")
        if len(attempts) == 1:
            raise ConnectionError("committed, response lost")
        return orders[request_id]

    path = tmp_path / "workflow.yaml"
    path.write_text(
        yaml.safe_dump(document({"side_effect": "write", "idempotency_key": "request_id"}))
    )
    graph = compile_workflow(path, registry=BindingRegistry({"create_order": create_order}))
    state = {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[{"name": "create_order", "args": {"request_id": key}, "id": "call-1"}],
            )
        ]
    }
    if not key:
        with pytest.raises(ValueError, match="idempotency"):
            asyncio.run(graph.ainvoke(state)) if asynchronous else graph.invoke(state)
        assert attempts == []
        assert orders == {}
    else:
        result = asyncio.run(graph.ainvoke(state)) if asynchronous else graph.invoke(state)
        assert attempts == [key, key]
        assert orders == {key: "order-0"}
        assert result["messages"][-1].content == "order-0"


def test_unknown_write_is_not_retried_by_default(tmp_path):
    attempts = []

    @tool
    def create_order(request_id: str) -> str:
        """Simulate a non-idempotent external write."""
        attempts.append(request_id)
        raise ConnectionError("committed, response lost")

    path = tmp_path / "workflow.yaml"
    path.write_text(yaml.safe_dump(document(retry=False)))
    graph = compile_workflow(path, registry=BindingRegistry({"create_order": create_order}))
    with pytest.raises(ConnectionError):
        graph.invoke(
            {
                "messages": [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {"name": "create_order", "args": {"request_id": "x"}, "id": "c"}
                        ],
                    )
                ]
            }
        )
    assert attempts == ["x"]


def test_agent_replay_and_unknown_policy_are_rejected(tmp_path):
    for agent in (False, True):
        doc = document({"side_effect": "read"})
        node = doc["spec"]["nodes"]["tools"]
        if agent:
            node["use"] = "langchain:agent"
            node["with"]["model"] = "fake"
        else:
            node["with"]["toolPolicies"]["registry:unknown"] = {"side_effect": "read"}
        path = tmp_path / "workflow.yaml"
        path.write_text(yaml.safe_dump(doc))
        assert any(d.code == "GRAPHGPT-TOOL-001" for d in validate_workflow(path))


def test_duplicate_tool_names_rejected():
    @tool
    def lookup() -> str:
        """Read a value."""
        return "ok"

    registry = BindingRegistry({"first": lookup, "second": lookup})
    with pytest.raises(ValueError, match="unique"):
        registry.resolve_node(
            "langgraph:tool-node", {"tools": ["registry:first", "registry:second"]}
        )


def test_tool_names_and_node_identity_reach_callbacks(tmp_path):
    from langchain_core.callbacks import BaseCallbackHandler

    @tool
    def create_order(request_id: str) -> str:
        """Create an order."""
        return request_id

    @tool
    def read_order() -> str:
        """Read an order."""
        return "ok"

    doc = document(retry=False)
    doc["spec"]["nodes"]["tools"]["with"]["tools"].append("registry:read_order")
    path = tmp_path / "workflow.yaml"
    path.write_text(yaml.safe_dump(doc))
    graph = compile_workflow(
        path, bindings={"create_order": create_order, "read_order": read_order}
    )
    evidence = []

    class Audit(BaseCallbackHandler):
        def on_tool_start(self, serialized, input_str, **kwargs):
            evidence.append((serialized["name"], kwargs["metadata"]))

    graph.invoke(
        {
            "messages": [
                AIMessage(content="", tool_calls=[{"name": "read_order", "args": {}, "id": "read"}])
            ]
        },
        {"callbacks": [Audit()]},
    )
    name, metadata = evidence[0]
    assert name == "read_order"
    assert metadata["tool_names"] == ["create_order", "read_order"]
    assert metadata["node_id"] == "tools"
    assert metadata["graph_id"] == "safety"
