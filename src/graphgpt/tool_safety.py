"""Explicit replay contracts; deduplication remains the external service's responsibility."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class ToolPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    side_effect: Literal["read", "write"]
    idempotency_key: str | None = Field(default=None, min_length=1)


def tool_policies(config: dict[str, Any]) -> dict[str, ToolPolicy]:
    policies = TypeAdapter(dict[str, ToolPolicy]).validate_python(
        config.get("toolPolicies", {}), strict=True
    )
    unknown = set(policies) - set(config.get("tools", []))
    if unknown:
        raise ValueError(f"toolPolicies references unregistered tools: {sorted(unknown)}")
    return policies


def validate_tool_retry(config: dict[str, Any], *, retries: bool, agent: bool) -> None:
    policies = tool_policies(config)
    if retries and agent and config.get("tools"):
        raise ValueError("agent-level retry may regenerate tool arguments; retry tools explicitly")
    if retries:
        for reference in config.get("tools", []):
            policy = policies.get(reference)
            if policy is None or (policy.side_effect == "write" and not policy.idempotency_key):
                raise ValueError(
                    f"retry requires a read policy or service-backed idempotency key: {reference}"
                )


def guard_tool_call(request: Any, policies: dict[str, ToolPolicy]) -> None:
    policy = policies.get(request.tool_call["name"])
    if policy and policy.idempotency_key:
        value = request.tool_call["args"].get(policy.idempotency_key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"tool requires non-empty idempotency argument: {policy.idempotency_key}"
            )
