from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import import_module
from importlib.metadata import entry_points
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, NoReturn, cast

from graphgpt.actions import ActionDefinition, make_action_node
from graphgpt.application.secrets import resolve_environment_refs, validate_secret_config
from graphgpt.decisions import make_decision_node
from graphgpt.domain.diagnostics import Diagnostic, GraphGPTError, Severity
from graphgpt.domain.ir import ActionRefIR, ApprovalPolicyIR, DecisionIR, GraphIR
from graphgpt.plugin import (
    LEGACY_NODE_ENTRY_POINT_GROUP,
    PLUGIN_ENTRY_POINT_GROUP,
    GraphGPTPlugin,
    PluginCapability,
    validate_plugin,
)


class BindingRegistry:
    """Explicit project bindings plus safe plugin and Python-reference resolution."""

    def __init__(
        self,
        bindings: dict[str, Any] | None = None,
        *,
        allowed_modules: tuple[str, ...] = (),
        search_path: Path | None = None,
        discover_plugins: bool = True,
    ) -> None:
        self._bindings = dict(bindings or {})
        self._actions: dict[tuple[str, str], ActionDefinition] = {}
        self._allowed_modules = allowed_modules
        self._search_path = search_path.resolve() if search_path else None
        self._legacy_plugins: dict[str, Any] = {}
        self._plugin_points: dict[str, list[Any]] = {}
        self._loaded_plugins: dict[str, GraphGPTPlugin] = {}
        if discover_plugins:
            for point in entry_points(group=LEGACY_NODE_ENTRY_POINT_GROUP):
                self._legacy_plugins.setdefault(point.name, point)
            for point in entry_points(group=PLUGIN_ENTRY_POINT_GROUP):
                self._plugin_points.setdefault(point.name, []).append(point)

    def register_action(self, name: str, version: str, definition: ActionDefinition) -> None:
        if not name or not version or (name, version) in self._actions:
            raise ValueError("action name/version must be non-empty and unique")
        if not callable(definition.handler) and not hasattr(definition.handler, "invoke"):
            raise ValueError("action handler must be callable or Runnable")
        self._actions[name, version] = definition

    def resolve_decision(self, decision: DecisionIR) -> Any:
        return make_decision_node(decision, self.resolve_node(decision.provider, {}))

    def resolve_action(
        self,
        reference: ActionRefIR,
        graph: GraphIR,
        config: dict[str, Any] | None = None,
    ) -> Any:
        definition = self._actions.get((reference.ref, reference.version))
        if definition is None:
            self._fail("ACTION-001", reference.ref, f"unknown action/version {reference.version}")
        resolved_config: dict[str, Any] = {}
        if config:
            secret_diagnostics = validate_secret_config(config, f"action.{reference.ref}")
            if secret_diagnostics:
                raise GraphGPTError(secret_diagnostics)
            resolved_config = cast(
                dict[str, Any],
                resolve_environment_refs(config, f"action.{reference.ref}"),
            )
        from graphgpt.application.ecosystem import build_invocation_contract

        properties = build_invocation_contract(graph, base_url="http://localhost").input_schema[
            "properties"
        ]
        input_props = definition.input_schema.model_json_schema().get("properties", {})
        for name, field in input_props.items():
            if name in properties:
                if (
                    properties[name].get("type") is not None
                    and field.get("type") != properties[name]["type"]
                ):
                    self._fail("ACTION-002", reference.ref, f"incompatible state field '{name}'")
            elif name not in resolved_config:
                self._fail("ACTION-002", reference.ref, f"incompatible state field '{name}'")
        for name, field in (
            definition.output_schema.model_json_schema().get("properties", {}).items()
        ):
            if name not in properties or (
                properties[name].get("type") is not None
                and field.get("type") != properties[name]["type"]
            ):
                self._fail("ACTION-002", reference.ref, f"incompatible state field '{name}'")
        return make_action_node(
            definition,
            [self.resolve_node(hook, {}) for hook in reference.before],
            [self.resolve_node(hook, {}) for hook in reference.after],
            config=resolved_config,
        )

    def resolve_node(
        self,
        reference: str,
        config: dict[str, Any],
        approval: ApprovalPolicyIR | None = None,
    ) -> Any:
        secret_diagnostics = validate_secret_config(config, f"binding.{reference}")
        if secret_diagnostics:
            raise GraphGPTError(secret_diagnostics)
        config = cast(
            dict[str, Any],
            resolve_environment_refs(config, f"binding.{reference}"),
        )
        if reference == "langchain:model":
            return _make_model_node(config)
        if reference == "langchain:agent":
            return _make_agent_node(config, self, approval)
        if approval is not None:
            self._fail("HITL-001", reference, "approval is only supported by langchain:agent")
        if reference == "langgraph:tool-node":
            return _make_tool_node(config, self)
        value = (
            self._resolve_plugin(reference, "node", config)
            if reference.startswith("plugin:")
            else self._resolve(reference)
        )
        if hasattr(value, "invoke") or callable(value):
            return value
        self._fail("BIND-007", reference, "node binding is neither callable nor Runnable")

    def resolve_route(self, reference: str) -> Callable[..., Any]:
        value = (
            self._resolve_plugin(reference, "route", {})
            if reference.startswith("plugin:")
            else self._resolve(reference)
        )
        if callable(value):
            return cast(Callable[..., Any], value)
        self._fail("BIND-007", reference, "route binding is not callable")

    def resolve_runtime(
        self,
        reference: str,
        kind: Literal["checkpointer", "store", "cache"] = "checkpointer",
    ) -> Any:
        if reference in {"memory", "in-memory"}:
            return _memory_runtime(kind)
        if reference.startswith("plugin:"):
            return self._resolve_plugin(reference, kind, {})
        return self._resolve(reference)

    def resolve_middleware(self, reference: str) -> Any:
        """Resolve an opt-in native middleware without importing beta APIs by default."""
        from langchain.agents.middleware import AgentMiddleware

        value = self._resolve(reference)
        if not isinstance(value, AgentMiddleware):
            raise ValueError(f"middleware binding must be an AgentMiddleware: {reference}")
        return value

    def resolve_tool(self, reference: str) -> Any:
        """Resolve and validate a standard tool reference."""
        tool = self._resolve(reference)
        name = _tool_name(tool)
        if not callable(getattr(tool, "invoke", None)) and not callable(tool):
            self._fail("BIND-007", reference, f"tool '{name}' is not callable")
        return tool

    async def add_mcp_tools(
        self,
        target: Any,
        *,
        namespace: str | None = None,
        cache_mode: Literal["use", "refresh", "bypass"] = "use",
    ) -> tuple[str, ...]:
        """Discover official LangChain MCP tools and register stable references."""
        from graphgpt.mcp import discover_mcp_tools

        if namespace is not None and (not namespace or ":" in namespace):
            raise ValueError("MCP namespace must be non-empty and cannot contain ':'")
        tools = await discover_mcp_tools(
            target,
            cache_mode=cache_mode,
        )
        pending: dict[str, Any] = {}
        for tool in tools:
            tool_name = _tool_name(tool)
            binding_name = f"{namespace}.{tool_name}" if namespace else tool_name
            if binding_name in self._bindings or binding_name in pending:
                raise ValueError(f"refusing to overwrite registered binding '{binding_name}'")
            pending[binding_name] = tool
        self._bindings.update(pending)
        return tuple(f"registry:{name}" for name in pending)

    def resolve_ecosystem(self, reference: str, config: dict[str, Any] | None = None) -> Any:
        """Resolve a plugin-provided ecosystem renderer."""
        if not reference.startswith("plugin:"):
            self._fail(
                "PLUGIN-002",
                reference,
                "ecosystem adapters must use plugin:<plugin-name>/<resource-name>",
            )
        return self._resolve_plugin(reference, "ecosystem", config or {})

    def resolve_converter(self, reference: str, config: dict[str, Any] | None = None) -> Any:
        """Resolve a plugin-provided universal conversion adapter."""
        if not reference.startswith("plugin:"):
            self._fail(
                "PLUGIN-002",
                reference,
                "conversion adapters must use plugin:<plugin-name>/<resource-name>",
            )
        return self._resolve_plugin(reference, "converter", config or {})

    def _resolve(self, reference: str) -> Any:
        if reference.startswith("registry:"):
            name = reference.removeprefix("registry:")
            if name in self._bindings:
                return self._bindings[name]
            if name in self._legacy_plugins:
                value = self._legacy_plugins[name].load()
                self._bindings[name] = value
                return value
            self._fail("PLUGIN-003", reference, f"binding '{name}' is not registered")
        if reference.startswith("plugin:"):
            return self._resolve_plugin(reference, "tool", {})
        if reference.startswith("python:"):
            return self._import_python(reference.removeprefix("python:"))
        self._fail(
            "BIND-001",
            reference,
            "unsupported binding scheme; use python:, registry:, plugin:, or a built-in adapter",
        )

    def _resolve_plugin(
        self,
        reference: str,
        capability: PluginCapability,
        config: dict[str, Any],
    ) -> Any:
        target = reference.removeprefix("plugin:")
        plugin_name, separator, resource_name = target.partition("/")
        if not separator or not plugin_name or not resource_name or "/" in resource_name:
            self._fail("PLUGIN-002", reference, "expected plugin:<plugin-name>/<resource-name>")
        plugin = self._load_plugin(plugin_name, reference)
        if capability not in plugin.manifest.capabilities:
            self._fail(
                "PLUGIN-004",
                reference,
                f"plugin '{plugin_name}' does not declare the '{capability}' capability",
            )
        try:
            return plugin.resolve(capability, resource_name, MappingProxyType(dict(config)))
        except GraphGPTError:
            raise
        except Exception as exc:
            self._fail(
                "PLUGIN-006",
                reference,
                f"plugin '{plugin_name}' failed while resolving '{resource_name}' "
                f"({type(exc).__name__})",
            )

    def _load_plugin(self, name: str, reference: str) -> GraphGPTPlugin:
        if name in self._loaded_plugins:
            return self._loaded_plugins[name]
        points = self._plugin_points.get(name, [])
        if not points:
            self._fail("PLUGIN-003", reference, f"plugin '{name}' is not installed")
        if len(points) > 1:
            self._fail("PLUGIN-005", reference, f"multiple entry points register plugin '{name}'")
        try:
            candidate = points[0].load()
        except Exception as exc:
            self._fail(
                "PLUGIN-006",
                reference,
                f"plugin '{name}' failed to load ({type(exc).__name__})",
            )
        diagnostics = validate_plugin(candidate, expected_name=name)
        if diagnostics:
            raise GraphGPTError(diagnostics)
        plugin = cast(GraphGPTPlugin, candidate)
        self._loaded_plugins[name] = plugin
        return plugin

    def _import_python(self, target: str) -> Any:
        if "(" in target or ")" in target or ":" in target:
            self._fail("SEC-001", target, "Python references must use module.symbol syntax")
        module_name, separator, symbol = target.rpartition(".")
        if not separator or not module_name or not symbol:
            self._fail("BIND-002", target, "expected python:module.symbol")
        allowed = any(
            module_name == prefix or module_name.startswith(prefix + ".")
            for prefix in self._allowed_modules
        )
        if not allowed:
            self._fail(
                "SEC-001",
                target,
                f"module '{module_name}' is outside security.allowedModules",
            )
        try:
            with self._module_search_path():
                return getattr(import_module(module_name), symbol)
        except (ImportError, AttributeError) as exc:
            self._fail("BIND-003", target, f"could not import symbol: {exc}")

    @contextmanager
    def _module_search_path(self) -> Iterator[None]:
        value = str(self._search_path) if self._search_path else None
        if value and value not in sys.path:
            sys.path.insert(0, value)
            try:
                yield
            finally:
                sys.path.remove(value)
        else:
            yield

    @staticmethod
    def _fail(code: str, path: str, message: str) -> NoReturn:
        raise GraphGPTError(
            [
                Diagnostic(
                    code=f"GRAPHGPT-{code}",
                    severity=Severity.ERROR,
                    path=path,
                    message=message,
                )
            ]
        )


def _make_model_node(config: dict[str, Any]) -> Any:
    try:
        from langchain.chat_models import init_chat_model
        from langchain_core.runnables import RunnableConfig, RunnableLambda
    except ImportError as exc:
        raise RuntimeError("Install GraphGPT with the 'langchain' extra") from exc
    model_name = config.get("model")
    if not isinstance(model_name, str):
        raise ValueError("langchain:model requires with.model")
    kwargs = dict(config.get("config", {}))
    model = init_chat_model(model_name, **kwargs)
    input_key = str(config.get("inputKey", "messages"))
    output_key = str(config.get("outputKey", "messages"))

    def invoke(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        return {output_key: [model.invoke(state[input_key], config=config)]}

    async def ainvoke(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        return {output_key: [await model.ainvoke(state[input_key], config=config)]}

    return RunnableLambda(invoke, afunc=ainvoke)


def _make_agent_node(
    config: dict[str, Any],
    registry: BindingRegistry,
    approval: ApprovalPolicyIR | None,
) -> Any:
    try:
        from langchain.agents import create_agent
    except ImportError as exc:
        raise RuntimeError("Install GraphGPT with the 'langchain' extra") from exc
    model = config.get("model")
    if not isinstance(model, str):
        raise ValueError("langchain:agent requires with.model")
    tools = [registry.resolve_tool(str(item)) for item in config.get("tools", [])]
    references = config.get("middleware", [])
    if not isinstance(references, list) or any(not isinstance(ref, str) for ref in references):
        raise ValueError("with.middleware must be a list of binding references")
    middleware: list[Any] = [registry.resolve_middleware(ref) for ref in references]
    if approval is not None:
        tool_names = {_tool_name(tool) for tool in tools}
        unknown_tools = sorted(set(approval.tools) - tool_names)
        if unknown_tools:
            raise ValueError(
                f"approval references tools not registered on this agent: {unknown_tools}"
            )
        try:
            from langchain.agents.middleware import HumanInTheLoopMiddleware
        except ImportError as exc:
            raise RuntimeError(
                "approval requires langchain>=1.4.6; install GraphGPT with the 'langchain' extra"
            ) from exc
        interrupt_on: dict[str, Any] = {
            tool_name: {
                "allowed_decisions": list(policy.allowed_decisions),
                **({"description": policy.description} if policy.description else {}),
            }
            for tool_name, policy in approval.tools.items()
        }
        try:
            middleware_factory: Any = HumanInTheLoopMiddleware
            middleware.append(
                middleware_factory(
                    interrupt_on=interrupt_on,
                    interrupt_mode=approval.mode,
                )
            )
        except TypeError as exc:
            raise RuntimeError("approval mode requires langchain>=1.4.6") from exc
    agent_options: dict[str, Any] = {
        "model": model,
        "tools": tools,
        "system_prompt": config.get("systemPrompt"),
    }
    if middleware:
        agent_options["middleware"] = middleware
    return create_agent(**agent_options)


def _tool_name(tool: Any) -> str:
    name = getattr(tool, "name", None) or getattr(tool, "__name__", None)
    if not isinstance(name, str) or not name:
        raise ValueError("agent tools must expose a non-empty name for approval matching")
    return name


def _make_tool_node(config: dict[str, Any], registry: BindingRegistry) -> Any:
    from langgraph.prebuilt import ToolNode

    tools = [registry.resolve_tool(str(item)) for item in config.get("tools", [])]
    from graphgpt.tool_safety import guard_tool_call, tool_policies

    declared = tool_policies(config)
    policies = {
        _tool_name(tool): declared[reference]
        for reference, tool in zip(config.get("tools", []), tools, strict=True)
        if reference in declared
    }
    if len({_tool_name(tool) for tool in tools}) != len(tools):
        raise ValueError("ToolNode tool names must be unique")
    if not policies:
        return ToolNode(tools)

    def wrap(request: Any, execute: Any) -> Any:
        guard_tool_call(request, policies)
        return execute(request)

    async def awrap(request: Any, execute: Any) -> Any:
        guard_tool_call(request, policies)
        return await execute(request)

    return ToolNode(tools, wrap_tool_call=wrap, awrap_tool_call=awrap)


def _memory_runtime(kind: Literal["checkpointer", "store", "cache"]) -> Any:
    if kind == "checkpointer":
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()
    if kind == "store":
        from langgraph.store.memory import InMemoryStore

        return InMemoryStore()
    from langgraph.cache.memory import InMemoryCache

    return InMemoryCache()
