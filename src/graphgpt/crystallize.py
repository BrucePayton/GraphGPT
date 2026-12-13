"""Lossless trajectory backward-slicing and DAG workflow crystallization for GraphGPT."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import yaml  # type: ignore[import-untyped]

from graphgpt.application.transform import to_ir
from graphgpt.application.validate import validate_ir
from graphgpt.domain.diagnostics import Severity
from graphgpt.dsl.models import API_VERSION, WorkflowDocument

_FAILED_STATUSES = frozenset({"failed", "error", "cancelled", "timeout"})
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")


@dataclass(frozen=True, slots=True)
class TrajectoryStep:
    """Single observed execution step from an exploratory Agent run."""

    step_id: str
    action_ref: str
    action_version: str = "1.0"
    status: str = "ok"
    config: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    produced_artifacts: tuple[str, ...] = ()
    consumed_artifacts: tuple[str, ...] = ()
    writes: tuple[str, ...] = ("result",)
    attempt_epoch: int = 0
    superseded_by: str | None = None
    row_count: int | None = None
    turn_id: str | None = None


@dataclass(frozen=True, slots=True)
class DroppedStep:
    """Record of an exploratory step pruned during crystallization."""

    step_id: str
    action_ref: str
    reason: str


@dataclass(frozen=True, slots=True)
class CrystallizationResult:
    """Result of trajectory lineage slicing and lossless DAG compilation."""

    kept_steps: tuple[TrajectoryStep, ...]
    dropped_steps: tuple[DroppedStep, ...]
    workflow_document: dict[str, Any]
    workflow_yaml: str
    dag_edges: tuple[tuple[str, str], ...]
    is_parallel_dag: bool

    def report(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of kept/dropped steps and DAG topology."""
        return {
            "workflow_name": self.workflow_document["metadata"]["name"],
            "kept_count": len(self.kept_steps),
            "dropped_count": len(self.dropped_steps),
            "is_parallel_dag": self.is_parallel_dag,
            "dag_edges": [[src, dst] for src, dst in self.dag_edges],
            "kept_steps": [
                {
                    "step_id": step.step_id,
                    "action_ref": step.action_ref,
                    "action_version": step.action_version,
                    "produced_artifacts": list(step.produced_artifacts),
                    "consumed_artifacts": list(step.consumed_artifacts),
                }
                for step in self.kept_steps
            ],
            "dropped_steps": [
                {
                    "step_id": item.step_id,
                    "action_ref": item.action_ref,
                    "reason": item.reason,
                }
                for item in self.dropped_steps
            ],
        }


def _string_tuple(value: Any, field_name: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    if value is None:
        return default
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{field_name} must be a list of strings")
    return tuple(value)


def trajectory_step_from_dict(raw: dict[str, Any], *, index: int = 0) -> TrajectoryStep:
    """Parse a JSON/YAML dictionary into a validated TrajectoryStep."""
    if not isinstance(raw, dict):
        raise ValueError(f"trajectory step at index {index} must be an object")
    action_ref = raw.get("action_ref")
    if not isinstance(action_ref, str) or not action_ref.strip():
        raise ValueError(f"trajectory step at index {index} requires a non-empty string action_ref")
    step_id = raw.get("step_id")
    if step_id is None:
        step_id = f"step_{index + 1}"
    elif not isinstance(step_id, str) or not step_id.strip():
        raise ValueError(f"trajectory step at index {index} step_id must be a non-empty string")
    action_version = raw.get("action_version", "1.0")
    if not isinstance(action_version, str) or not action_version.strip():
        raise ValueError(f"trajectory step '{step_id}' action_version must be a non-empty string")
    status = raw.get("status", "ok")
    if not isinstance(status, str):
        raise ValueError(f"trajectory step '{step_id}' status must be a string")
    config = raw.get("config") or {}
    if not isinstance(config, dict):
        raise ValueError(f"trajectory step '{step_id}' config must be an object")
    metadata = raw.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise ValueError(f"trajectory step '{step_id}' metadata must be an object")
    attempt_epoch = raw.get("attempt_epoch", 0)
    if isinstance(attempt_epoch, bool) or not isinstance(attempt_epoch, int):
        raise ValueError(f"trajectory step '{step_id}' attempt_epoch must be an integer")
    superseded_by = raw.get("superseded_by")
    if superseded_by is not None and not isinstance(superseded_by, str):
        raise ValueError(f"trajectory step '{step_id}' superseded_by must be a string or null")
    row_count = raw.get("row_count")
    if row_count is not None and (isinstance(row_count, bool) or not isinstance(row_count, int)):
        raise ValueError(f"trajectory step '{step_id}' row_count must be an integer or null")
    turn_id = raw.get("turn_id")
    if turn_id is not None and not isinstance(turn_id, str):
        raise ValueError(f"trajectory step '{step_id}' turn_id must be a string or null")

    return TrajectoryStep(
        step_id=step_id,
        action_ref=action_ref,
        action_version=action_version,
        status=status,
        config=dict(config),
        metadata=dict(metadata),
        produced_artifacts=_string_tuple(raw.get("produced_artifacts"), "produced_artifacts"),
        consumed_artifacts=_string_tuple(raw.get("consumed_artifacts"), "consumed_artifacts"),
        writes=_string_tuple(raw.get("writes"), "writes", default=("result",)),
        attempt_epoch=attempt_epoch,
        superseded_by=superseded_by,
        row_count=row_count,
        turn_id=turn_id,
    )


def _sanitize_name(raw: str, fallback: str = "crystallized_workflow") -> str:
    cleaned = _SAFE_ID_RE.sub("_", (raw or "").strip()).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"wf_{cleaned}" if cleaned else fallback
    return cleaned[:64]


def _sanitize_node_id(raw: str, index: int) -> str:
    cleaned = _SAFE_ID_RE.sub("_", (raw or "").strip()).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"step_{index}"
    return cleaned[:64]


def slice_trajectory_by_lineage(
    steps: list[TrajectoryStep] | tuple[TrajectoryStep, ...],
    *,
    target_artifacts: set[str] | tuple[str, ...] | list[str] | None = None,
    drop_empty_unreferenced: bool = True,
) -> tuple[tuple[TrajectoryStep, ...], tuple[DroppedStep, ...]]:
    """Prune failed, superseded, and dead-end steps via backward artifact-lineage slicing.

    Preserves chronological order of the kept causal ancestry across multiple turns.
    """
    if not steps:
        return (), ()

    dropped: list[DroppedStep] = []
    valid_steps: list[TrajectoryStep] = []

    for step in steps:
        status_norm = (step.status or "ok").strip().lower()
        if status_norm in _FAILED_STATUSES:
            dropped.append(DroppedStep(step.step_id, step.action_ref, "failed"))
            continue
        if step.superseded_by:
            dropped.append(DroppedStep(step.step_id, step.action_ref, "superseded"))
            continue
        valid_steps.append(step)

    if not valid_steps:
        return (), tuple(dropped)

    # Map artifact -> latest valid producer step_id
    producer_by_artifact: dict[str, str] = {}
    step_by_id: dict[str, TrajectoryStep] = {}
    for step in valid_steps:
        step_by_id[step.step_id] = step
        for art in step.produced_artifacts:
            if art:
                producer_by_artifact[art] = step.step_id

    # Determine anchor steps for backward slicing
    anchors: list[str] = []
    explicit_targets = {a for a in (target_artifacts or ()) if a}
    if explicit_targets:
        for art in explicit_targets:
            prod = producer_by_artifact.get(art)
            if prod and prod not in anchors:
                anchors.append(prod)

    has_any_lineage = any(s.produced_artifacts or s.consumed_artifacts for s in valid_steps)

    if not anchors and has_any_lineage:
        # Use terminal artifact-producing steps (artifacts never consumed downstream)
        consumed_all = {art for s in valid_steps for art in s.consumed_artifacts if art}
        # Prefer the latest terminal step that produced an artifact
        for step in reversed(valid_steps):
            if any(art not in consumed_all for art in step.produced_artifacts if art):
                anchors.append(step.step_id)
                break
        if not anchors:
            anchors.append(valid_steps[-1].step_id)

    if anchors:
        kept_ids: set[str] = set()
        queue: deque[str] = deque(anchors)
        while queue:
            curr_id = queue.popleft()
            if curr_id in kept_ids:
                continue
            kept_ids.add(curr_id)
            curr_step = step_by_id.get(curr_id)
            if curr_step is None:
                continue
            for art in curr_step.consumed_artifacts:
                prod_id = producer_by_artifact.get(art)
                if prod_id and prod_id not in kept_ids:
                    queue.append(prod_id)

        kept_steps: list[TrajectoryStep] = []
        for step in valid_steps:
            if step.step_id in kept_ids:
                kept_steps.append(step)
            else:
                reason = (
                    "empty_unreferenced"
                    if drop_empty_unreferenced and step.row_count == 0
                    else "unreachable_dead_end"
                )
                dropped.append(DroppedStep(step.step_id, step.action_ref, reason))
        return tuple(kept_steps), tuple(dropped)

    # No artifact lineage available: optionally prune unreferenced zero-row exploratory steps
    kept_steps = []
    for idx, step in enumerate(valid_steps):
        if (
            drop_empty_unreferenced
            and step.row_count == 0
            and idx < len(valid_steps) - 1
        ):
            dropped.append(DroppedStep(step.step_id, step.action_ref, "empty_unreferenced"))
            continue
        kept_steps.append(step)

    return tuple(kept_steps), tuple(dropped)


def crystallize_trajectory(
    steps: list[TrajectoryStep] | tuple[TrajectoryStep, ...],
    *,
    name: str,
    target_artifacts: set[str] | tuple[str, ...] | list[str] | None = None,
    labels: dict[str, str] | None = None,
    annotations: dict[str, Any] | None = None,
    state_fields: dict[str, dict[str, Any]] | None = None,
    drop_empty_unreferenced: bool = True,
) -> CrystallizationResult:
    """Slice an exploratory trajectory and compile a lossless GraphGPT v1alpha1 DAG workflow."""
    kept_steps, dropped_steps = slice_trajectory_by_lineage(
        steps,
        target_artifacts=target_artifacts,
        drop_empty_unreferenced=drop_empty_unreferenced,
    )
    if not kept_steps:
        raise ValueError("no valid steps remain after trajectory lineage slicing")

    # Assign unique safe node IDs
    node_ids: list[str] = []
    seen_ids: set[str] = set()
    step_id_to_node: dict[str, str] = {}
    for idx, step in enumerate(kept_steps, start=1):
        base = _sanitize_node_id(step.step_id, idx)
        candidate = base
        suffix = 2
        while candidate in seen_ids:
            candidate = f"{base}_{suffix}"
            suffix += 1
        seen_ids.add(candidate)
        node_ids.append(candidate)
        step_id_to_node[step.step_id] = candidate

    # Build nodes preserving lossless `with` config and `metadata`
    nodes_doc: dict[str, Any] = {}
    declared_writes: set[str] = set()
    for node_id, step in zip(node_ids, kept_steps, strict=True):
        writes = list(dict.fromkeys(step.writes or ("result",)))
        declared_writes.update(writes)
        node_entry: dict[str, Any] = {
            "action": {
                "ref": step.action_ref,
                "version": step.action_version or "1.0",
            },
            "writes": writes,
        }
        if step.config:
            node_entry["with"] = dict(step.config)
        meta = dict(step.metadata or {})
        if step.produced_artifacts:
            meta.setdefault("produced_artifacts", list(step.produced_artifacts))
        if step.consumed_artifacts:
            meta.setdefault("consumed_artifacts", list(step.consumed_artifacts))
        if step.turn_id:
            meta.setdefault("turn_id", step.turn_id)
        if meta:
            node_entry["metadata"] = meta
        nodes_doc[node_id] = node_entry

    # Construct DAG edges from artifact lineage (or fall back to linear chain)
    producer_node_by_artifact: dict[str, str] = {}
    raw_edges: list[tuple[str, str]] = []
    has_artifact_edges = False
    for node_id, step in zip(node_ids, kept_steps, strict=True):
        for art in step.consumed_artifacts:
            prod_node = producer_node_by_artifact.get(art)
            if prod_node and prod_node != node_id and (prod_node, node_id) not in raw_edges:
                raw_edges.append((prod_node, node_id))
                has_artifact_edges = True
        for art in step.produced_artifacts:
            if art:
                producer_node_by_artifact[art] = node_id

    if has_artifact_edges:
        in_degree: dict[str, int] = {nid: 0 for nid in node_ids}
        out_degree: dict[str, int] = {nid: 0 for nid in node_ids}
        for src, dst in raw_edges:
            out_degree[src] += 1
            in_degree[dst] += 1
        roots = [nid for nid in node_ids if in_degree[nid] == 0]
        leaves = [nid for nid in node_ids if out_degree[nid] == 0]
        final_edges: list[tuple[str, str]] = []
        for root in roots:
            final_edges.append(("$start", root))
        final_edges.extend(raw_edges)
        for leaf in leaves:
            final_edges.append((leaf, "$end"))
        is_parallel = len(roots) > 1 or any(
            sum(1 for s, _ in raw_edges if s == nid) > 1 for nid in node_ids
        )
    else:
        final_edges = [("$start", node_ids[0])]
        for idx in range(len(node_ids) - 1):
            final_edges.append((node_ids[idx], node_ids[idx + 1]))
        final_edges.append((node_ids[-1], "$end"))
        is_parallel = False

    # Build state fields ensuring all declared writes exist
    merged_state_fields: dict[str, Any] = {
        "query": {"type": "string"},
        "result": {"type": "any"},
        **(state_fields or {}),
    }
    for write_key in sorted(declared_writes):
        merged_state_fields.setdefault(write_key, {"type": "any"})

    metadata_doc: dict[str, Any] = {
        "name": _sanitize_name(name),
        "labels": dict(labels or {}),
    }
    if annotations:
        metadata_doc["annotations"] = dict(annotations)

    workflow_doc: dict[str, Any] = {
        "apiVersion": API_VERSION,
        "kind": "Workflow",
        "metadata": metadata_doc,
        "spec": {
            "state": {
                "type": "dict",
                "fields": merged_state_fields,
            },
            "nodes": nodes_doc,
            "edges": [{"from": src, "to": dst} for src, dst in final_edges],
        },
    }

    # Validate strictly through GraphGPT schema + IR validator
    parsed = WorkflowDocument.model_validate(workflow_doc)
    diagnostics = validate_ir(to_ir(parsed))
    errors = [d for d in diagnostics if d.severity == Severity.ERROR]
    if errors:
        raise ValueError(
            "crystallized workflow failed validation: "
            + "; ".join(f"{e.code}:{e.message}" for e in errors)
        )

    workflow_yaml = yaml.safe_dump(workflow_doc, allow_unicode=True, sort_keys=False)
    return CrystallizationResult(
        kept_steps=kept_steps,
        dropped_steps=dropped_steps,
        workflow_document=workflow_doc,
        workflow_yaml=workflow_yaml,
        dag_edges=tuple(final_edges),
        is_parallel_dag=is_parallel,
    )
