from types import SimpleNamespace

import pytest
from langchain.agents.middleware import AutoModeMiddleware, ModelChoice, ModelRouterMiddleware
from langchain_core.decisions import ChoiceAnswer
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import HumanMessage

from graphgpt import BindingRegistry


def test_native_router_binding_output_cost_and_failure(monkeypatch):
    calls = []
    answer = ChoiceAnswer(type="choice", choice="fast", probabilities={"fast": 1}, confidence=1)

    def classify(value):
        calls.append(value)
        return SimpleNamespace(choices={"model_route": answer})

    classifier = SimpleNamespace(invoke=classify)
    model = FakeListChatModel(responses=["ok"])
    router = ModelRouterMiddleware(
        choices={"fast": ModelChoice(model=model, criteria="simple tasks")},
        instructions="Pick a model",
        classifier=classifier,
    )
    registry = BindingRegistry({"router": router})
    captured = []
    monkeypatch.setattr("langchain.agents.create_agent", lambda **kw: captured.append(kw))
    registry.resolve_node("langchain:agent", {"model": "fake", "middleware": ["registry:router"]})
    assert captured[0]["middleware"] == [router]
    state = router.before_agent({"messages": [HumanMessage(content="hello")]}, None)
    assert state["model_route"] == answer
    assert len(calls) == 1  # One classifier call per before_agent; no paid service is used.
    request = SimpleNamespace(state=state, override=lambda **kw: kw)
    assert router.wrap_model_call(request, lambda value: value)["model"] is model

    def fail(_):
        raise ConnectionError("classifier unavailable")

    classifier.invoke = fail
    with pytest.raises(ConnectionError):
        router.before_agent({"messages": [HumanMessage(content="hello")]}, None)
    registry.resolve_node("langchain:agent", {"model": "fake"})
    assert "middleware" not in captured[-1]


@pytest.mark.parametrize("risk", [0.1, 0.9])
def test_native_risk_classification_blocks_side_effects(risk):
    calls = []
    classifier = SimpleNamespace(
        invoke=lambda _: SimpleNamespace(nouls={"is_risky": SimpleNamespace(noul=risk)})
    )
    middleware = AutoModeMiddleware(tools=["write"], classifier=classifier)
    registry = BindingRegistry({"risk": middleware})
    assert registry.resolve_middleware("registry:risk") is middleware
    request = SimpleNamespace(
        tool_call={"name": "write", "args": {}, "id": "c"}, state={"messages": []}, tool=None
    )
    result = middleware.wrap_tool_call(request, lambda _: calls.append("write"))
    assert calls == (["write"] if risk < 0.5 else [])
    if risk >= 0.5:
        assert result.status == "error"


def test_invalid_middleware_is_rejected():
    registry = BindingRegistry({"bad": object()})
    with pytest.raises(ValueError, match="AgentMiddleware"):
        registry.resolve_middleware("registry:bad")
    with pytest.raises(ValueError, match="list"):
        registry.resolve_node("langchain:agent", {"model": "fake", "middleware": "registry:bad"})
