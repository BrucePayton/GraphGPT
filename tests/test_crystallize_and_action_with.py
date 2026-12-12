from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel

from graphgpt import (
    ActionDefinition,
    BindingRegistry,
    TrajectoryStep,
    compile_workflow,
    crystallize_trajectory,
    slice_trajectory_by_lineage,
)
from graphgpt.application.transform import to_ir
from graphgpt.dsl.models import WorkflowDocument


class SqlInput(BaseModel):
    sql: str
    region: str


class SqlOutput(BaseModel):
    result: str


def test_action_node_accepts_static_with_and_state_overrides(tmp_path: Path) -> None:
    def run_sql(payload: dict[str, Any]) -> dict[str, str]:
        return {"result": f"{payload['region']}::{payload['sql']}"}

    registry = BindingRegistry(discover_plugins=False)
    registry.register_action(
        "askdata.nl2sql_query", "1.0", ActionDefinition(run_sql, SqlInput, SqlOutput)
    )

    doc = {
        "apiVersion": "graphgpt.dev/v1alpha1",
        "kind": "Workflow",
        "metadata": {
            "name": "lossless_action_wf",
            "labels": {"domain": "sales"},
            "annotations": {
                "business_assumptions": {"revenue_caliber": "net_excl_tax"},
                "resource_fingerprint": "sha256:abc123",
            },
        },
        "spec": {
            "state": {
                "fields": {
                    "region": {"type": "string"},
                    "result": {"type": "string"},
                }
            },
            "nodes": {
                "extract": {
                    "action": {"ref": "askdata.nl2sql_query", "version": "1.0"},
                    "with": {
                        "sql": "SELECT sum(net_amt) FROM sales WHERE region = :region",
                        "region": "华东",
                    },
                    "writes": ["result"],
                }
            },
            "edges": [
                {"from": "$start", "to": "extract"},
                {"from": "extract", "to": "$end"},
            ],
        },
    }

    parsed = WorkflowDocument.model_validate(doc)
    ir = to_ir(parsed)
    assert ir.metadata["annotations"]["business_assumptions"]["revenue_caliber"] == "net_excl_tax"

    wf_path = tmp_path / "workflow.yaml"
    wf_path.write_text(yaml.safe_dump(doc, allow_unicode=True))
    graph = compile_workflow(wf_path, registry=registry)

    # Uses static `with` defaults when state omits `region`
    out_default = graph.invoke({})
    assert out_default["result"] == "华东::SELECT sum(net_amt) FROM sales WHERE region = :region"

    # Runtime state overrides static `with` default
    out_override = asyncio.run(graph.ainvoke({"region": "华南"}))
    assert out_override["result"] == "华南::SELECT sum(net_amt) FROM sales WHERE region = :region"


def test_backward_lineage_slicing_prunes_failed_superseded_and_dead_ends() -> None:
    steps = [
        # Turn 1: wrong table (technical ok, 0 rows, never consumed)
        TrajectoryStep(
            step_id="run_1",
            action_ref="askdata.nl2sql_query",
            status="ok",
            config={"sql": "SELECT * FROM wrong_tbl"},
            produced_artifacts=("snap_dead",),
            row_count=0,
            turn_id="turn_1",
        ),
        # Turn 1: failed query
        TrajectoryStep(
            step_id="run_2",
            action_ref="askdata.nl2sql_query",
            status="failed",
            config={"sql": "SELECT bad_col FROM sales"},
            turn_id="turn_1",
        ),
        # Turn 1: valid upstream query A (reused in turn 2!)
        TrajectoryStep(
            step_id="run_3",
            action_ref="askdata.nl2sql_query",
            status="ok",
            config={"sql": "SELECT region, sum(amt) FROM sales GROUP BY region"},
            produced_artifacts=("snap_sales",),
            row_count=12,
            turn_id="turn_1",
        ),
        # Turn 2: valid parallel upstream query B
        TrajectoryStep(
            step_id="run_4",
            action_ref="askdata.nl2sql_query",
            status="ok",
            config={"sql": "SELECT region, target FROM targets"},
            produced_artifacts=("snap_targets",),
            row_count=12,
            turn_id="turn_2",
        ),
        # Turn 2: superseded chart before self-heal
        TrajectoryStep(
            step_id="run_5",
            action_ref="askdata.dashboard_generate",
            status="ok",
            consumed_artifacts=("snap_sales",),
            produced_artifacts=("dash_old",),
            superseded_by="run_6",
            turn_id="turn_2",
        ),
        # Turn 2: final merged dashboard consuming snap_sales (turn 1) + snap_targets (turn 2)
        TrajectoryStep(
            step_id="run_6",
            action_ref="askdata.dashboard_generate",
            status="ok",
            config={"title": "区域达成看板"},
            consumed_artifacts=("snap_sales", "snap_targets"),
            produced_artifacts=("dash_final",),
            turn_id="turn_2",
        ),
    ]

    kept, dropped = slice_trajectory_by_lineage(steps, target_artifacts={"dash_final"})
    assert [s.step_id for s in kept] == ["run_3", "run_4", "run_6"]
    dropped_map = {d.step_id: d.reason for d in dropped}
    assert dropped_map == {
        "run_1": "empty_unreferenced",
        "run_2": "failed",
        "run_5": "superseded",
    }

    result = crystallize_trajectory(
        steps,
        name="regional_attainment",
        target_artifacts={"dash_final"},
        annotations={"business_assumptions": {"caliber": "net"}},
    )
    assert result.is_parallel_dag is True
    assert ("$start", "run_3") in result.dag_edges
    assert ("$start", "run_4") in result.dag_edges
    assert ("run_3", "run_6") in result.dag_edges
    assert ("run_4", "run_6") in result.dag_edges
    assert ("run_6", "$end") in result.dag_edges
    # Lossless `with` preserved on compiled nodes
    assert result.workflow_document["spec"]["nodes"]["run_3"]["with"]["sql"] == (
        "SELECT region, sum(amt) FROM sales GROUP BY region"
    )
    assert result.workflow_document["metadata"]["annotations"]["business_assumptions"] == {
        "caliber": "net"
    }


def test_crystallize_raises_when_all_steps_failed() -> None:
    with pytest.raises(ValueError, match="no valid steps remain"):
        crystallize_trajectory(
            [TrajectoryStep(step_id="r1", action_ref="askdata.nl2sql_query", status="failed")],
            name="empty_wf",
        )
