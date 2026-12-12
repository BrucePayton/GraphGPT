from __future__ import annotations

import operator
from collections.abc import Hashable
from typing import Annotated, Any, NotRequired, Required, TypedDict, cast

from graphgpt.application.ports import BindingResolver
from graphgpt.domain.ir import GraphIR
from graphgpt.tracing import trace_metadata

_DEFAULT_CHECKPOINTER = object()


class LangGraphCompiler:
    def __init__(self, resolver: BindingResolver):
        self._resolver = resolver

    def compile(
        self,
        graph: GraphIR,
        *,
        node_actions: dict[str, Any] | None = None,
        checkpointer_override: object | None = _DEFAULT_CHECKPOINTER,
    ) -> Any:
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import CachePolicy, RetryPolicy

        state_schema = _make_state_schema(graph)
        builder = StateGraph(state_schema)
        names = {"$start": START, "$end": END}
        actions = node_actions or {}
        for node in graph.nodes:
            if node.id in actions:
                action = actions[node.id]
            elif node.decision:
                action = self._resolver.resolve_decision(node.decision)
            elif node.action:
                action = self._resolver.resolve_action(node.action, graph, node.config)
            else:
                if node.use is None:
                    raise ValueError(f"subgraph node '{node.id}' was not resolved")
                action = (
                    self._resolver.resolve_node(node.use, node.config, node.approval)
                    if node.approval
                    else self._resolver.resolve_node(node.use, node.config)
                )
            builder.add_node(
                node.id,
                action,
                error_handler=(
                    self._resolver.resolve_node(node.error_handler, {})
                    if node.error_handler
                    else None
                ),
                metadata={
                    **node.metadata,
                    **trace_metadata(graph, node_id=node.id),
                    **(
                        {"tool_names": sorted(action.tools_by_name)}
                        if node.use == "langgraph:tool-node"
                        else {}
                    ),
                },
                retry_policy=(
                    RetryPolicy(
                        initial_interval=node.retry.initial_interval,
                        backoff_factor=node.retry.backoff_factor,
                        max_interval=node.retry.max_interval,
                        max_attempts=node.retry.max_attempts,
                        jitter=node.retry.jitter,
                    )
                    if node.retry
                    else None
                ),
                cache_policy=CachePolicy(ttl=node.cache.ttl) if node.cache else None,
                destinations=(
                    tuple(names.get(target, target) for target in node.destinations)
                    if node.destinations
                    else None
                ),
            )
        for edge in graph.edges:
            source = names.get(edge.source, edge.source)
            if edge.target:
                builder.add_edge(source, names.get(edge.target, edge.target))
            elif edge.route:
                path_map = edge.route.path_map or {
                    target: names.get(target, target) for target in edge.route.targets
                }
                path_map = {key: names.get(value, value) for key, value in path_map.items()}
                builder.add_conditional_edges(
                    source,
                    self._resolver.resolve_route(edge.route.use),
                    cast(dict[Hashable, str], path_map),
                )
        if checkpointer_override is _DEFAULT_CHECKPOINTER:
            checkpointer = (
                self._resolver.resolve_runtime(graph.runtime.checkpointer, "checkpointer")
                if graph.runtime.checkpointer and graph.runtime.checkpointer != "server-managed"
                else None
            )
        else:
            checkpointer = checkpointer_override
        store = (
            self._resolver.resolve_runtime(graph.runtime.store, "store")
            if graph.runtime.store and graph.runtime.store != "server-managed"
            else None
        )
        cache = (
            self._resolver.resolve_runtime(graph.runtime.cache, "cache")
            if graph.runtime.cache and graph.runtime.cache != "server-managed"
            else None
        )
        return builder.compile(
            checkpointer=checkpointer,
            cache=cache,
            store=store,
            interrupt_before=list(graph.runtime.interrupt_before),
            interrupt_after=list(graph.runtime.interrupt_after),
            name=graph.name,
        )


def _make_state_schema(graph: GraphIR) -> Any:
    from langgraph.graph.message import add_messages

    types: dict[str, Any] = {
        "any": Any,
        "string": str,
        "str": str,
        "integer": int,
        "int": int,
        "number": float,
        "float": float,
        "boolean": bool,
        "bool": bool,
        "object": dict[str, Any],
        "array": list[Any],
        "messages": list[Any],
    }
    reducers = {"add": operator.add, "messages": add_messages}
    annotations: dict[str, Any] = {}
    if graph.state_type == "messages":
        annotations["messages"] = Annotated[list[Any], add_messages]
    for item in graph.state_fields:
        annotation = types.get(item.type, Any)
        if item.reducer:
            if item.reducer == "delta-add":
                from langgraph.channels import DeltaChannel

                annotation = Annotated[
                    annotation,
                    DeltaChannel(
                        _delta_add, snapshot_frequency=graph.runtime.delta_snapshot_frequency
                    ),
                ]
                annotations[item.name] = annotation
                continue
            reducer = reducers.get(item.reducer)
            if reducer is None:
                reducer = self_resolver_error(item.reducer)
            annotation = Annotated[annotation, reducer]
        annotations[item.name] = Required[annotation] if item.required else NotRequired[annotation]
    return TypedDict(  # type: ignore[operator]
        f"{graph.name.title().replace('_', '')}State", annotations, total=False
    )


def _delta_add(current: Any, updates: Any) -> Any:
    result = [] if current is None else list(current)
    for update in updates:
        result.extend(update)
    return result


def self_resolver_error(reference: str) -> Any:
    raise ValueError(f"unknown reducer '{reference}'; v0.1 supports 'add' and 'messages' built-ins")
