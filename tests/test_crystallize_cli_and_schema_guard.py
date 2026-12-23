from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from typer.testing import CliRunner

from graphgpt import (
    __version__,
    crystallize_trajectory_file,
    load_trajectory_file,
    trajectory_step_from_dict,
)
from graphgpt.cli import app

runner = CliRunner()
REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_schema_guard_module() -> Any:
    script_path = REPO_ROOT / "scripts" / "check_schema_sync.py"
    spec = importlib.util.spec_from_file_location("check_schema_sync", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sample_trajectory_steps() -> list[dict[str, Any]]:
    return [
        {
            "step_id": "sql_bad",
            "action_ref": "nl2sql.query",
            "status": "failed",
            "config": {"sql": "SELECT broken"},
        },
        {
            "step_id": "sql_old",
            "action_ref": "nl2sql.query",
            "status": "ok",
            "superseded_by": "sql_a",
            "produced_artifacts": ["snap_old"],
            "config": {"sql": "SELECT old"},
        },
        {
            "step_id": "sql_dead_end",
            "action_ref": "nl2sql.query",
            "status": "ok",
            "row_count": 0,
            "produced_artifacts": ["snap_empty"],
            "config": {"sql": "SELECT 0"},
        },
        {
            "step_id": "sql_a",
            "action_ref": "nl2sql.query",
            "action_version": "1.0",
            "status": "ok",
            "config": {"sql": "SELECT region, sales FROM orders"},
            "produced_artifacts": ["snap_orders"],
            "writes": ["orders_df"],
            "turn_id": "turn_1",
        },
        {
            "step_id": "sql_b",
            "action_ref": "nl2sql.query",
            "action_version": "1.0",
            "status": "ok",
            "config": {"sql": "SELECT region, budget FROM targets"},
            "produced_artifacts": ["snap_targets"],
            "writes": ["targets_df"],
            "turn_id": "turn_1",
        },
        {
            "step_id": "py_join",
            "action_ref": "python.execute",
            "action_version": "2.0",
            "status": "ok",
            "config": {"code": "df = orders.merge(targets, on='region')"},
            "consumed_artifacts": ["snap_orders", "snap_targets"],
            "produced_artifacts": ["snap_final"],
            "writes": ["result"],
            "turn_id": "turn_2",
        },
    ]


def test_version_is_0_11_1() -> None:
    assert __version__ == "0.11.2"


def test_trajectory_step_from_dict_validation() -> None:
    step = trajectory_step_from_dict({"action_ref": "nl2sql.query"}, index=2)
    assert step.step_id == "step_3"
    assert step.action_version == "1.0"
    assert step.writes == ("result",)

    with pytest.raises(ValueError, match="must be an object"):
        trajectory_step_from_dict("bad", index=0)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="action_ref"):
        trajectory_step_from_dict({"step_id": "s1"})

    with pytest.raises(ValueError, match="attempt_epoch"):
        trajectory_step_from_dict({"action_ref": "a.b", "attempt_epoch": True})

    with pytest.raises(ValueError, match="produced_artifacts"):
        trajectory_step_from_dict({"action_ref": "a.b", "produced_artifacts": [123]})


def test_load_and_crystallize_trajectory_file_json_and_yaml(tmp_path: Path) -> None:
    json_path = tmp_path / "sales_traj.json"
    json_path.write_text(json.dumps(_sample_trajectory_steps()), encoding="utf-8")

    loaded = load_trajectory_file(json_path)
    assert loaded["name"] is None
    assert len(loaded["steps"]) == 6

    result = crystallize_trajectory_file(json_path)
    assert result.is_parallel_dag is True
    assert [s.step_id for s in result.kept_steps] == ["sql_a", "sql_b", "py_join"]
    assert {d.step_id: d.reason for d in result.dropped_steps} == {
        "sql_bad": "failed",
        "sql_old": "superseded",
        "sql_dead_end": "empty_unreferenced",
    }

    report = result.report()
    encoded = json.dumps(report)
    decoded = json.loads(encoded)
    assert decoded["workflow_name"] == "sales_traj"
    assert decoded["kept_count"] == 3
    assert decoded["dropped_count"] == 3
    assert decoded["is_parallel_dag"] is True
    assert len(decoded["kept_steps"]) == 3
    assert len(decoded["dropped_steps"]) == 3

    yaml_path = tmp_path / "wrapped_traj.yaml"
    yaml_payload = {
        "name": "regional_variance",
        "target_artifacts": ["snap_orders"],
        "labels": {"domain": "analytics"},
        "annotations": {"source": "askdata"},
        "steps": _sample_trajectory_steps(),
    }
    yaml_path.write_text(yaml.safe_dump(yaml_payload, sort_keys=False), encoding="utf-8")

    yaml_result = crystallize_trajectory_file(yaml_path)
    assert [s.step_id for s in yaml_result.kept_steps] == ["sql_a"]
    assert yaml_result.workflow_document["metadata"]["name"] == "regional_variance"
    assert yaml_result.workflow_document["metadata"]["labels"] == {"domain": "analytics"}
    assert yaml_result.workflow_document["metadata"]["annotations"] == {"source": "askdata"}


def test_load_trajectory_file_rejects_invalid_payloads(tmp_path: Path) -> None:
    bad_obj = tmp_path / "bad_obj.json"
    bad_obj.write_text(json.dumps({"name": "no_steps"}), encoding="utf-8")
    with pytest.raises(ValueError, match="steps"):
        load_trajectory_file(bad_obj)

    bad_scalar = tmp_path / "bad_scalar.yaml"
    bad_scalar.write_text("just a string\n", encoding="utf-8")
    with pytest.raises(ValueError, match="list or object"):
        load_trajectory_file(bad_scalar)

    bad_labels = tmp_path / "bad_labels.json"
    bad_labels.write_text(json.dumps({"steps": [], "labels": {"a": 1}}), encoding="utf-8")
    with pytest.raises(ValueError, match="labels"):
        load_trajectory_file(bad_labels)


def test_cli_crystallize_stdout_and_file_outputs(tmp_path: Path) -> None:
    traj_path = tmp_path / "traj.json"
    traj_path.write_text(json.dumps(_sample_trajectory_steps()), encoding="utf-8")

    # 1. YAML to stdout, JSON report to stderr
    stdout_res = runner.invoke(
        app,
        ["crystallize", str(traj_path), "--name", "cli_dag", "--report"],
    )
    assert stdout_res.exit_code == 0
    parsed_yaml = yaml.safe_load(stdout_res.stdout)
    assert parsed_yaml["kind"] == "Workflow"
    assert parsed_yaml["metadata"]["name"] == "cli_dag"
    assert set(parsed_yaml["spec"]["nodes"].keys()) == {"sql_a", "sql_b", "py_join"}
    stderr_report = json.loads(stdout_res.stderr)
    assert stderr_report["kept_count"] == 3
    assert stderr_report["is_parallel_dag"] is True

    # 2. YAML to -o file, JSON report to stdout and --report-output file, then validate output
    out_yaml = tmp_path / "out" / "workflow.yaml"
    out_report = tmp_path / "out" / "report.json"
    file_res = runner.invoke(
        app,
        [
            "crystallize",
            str(traj_path),
            "-o",
            str(out_yaml),
            "--target-artifact",
            "snap_orders",
            "--report",
            "--report-output",
            str(out_report),
        ],
    )
    assert file_res.exit_code == 0
    assert out_yaml.is_file()
    assert out_report.is_file()
    stdout_report = json.loads(file_res.stdout)
    saved_report = json.loads(out_report.read_text(encoding="utf-8"))
    assert stdout_report == saved_report
    assert saved_report["kept_count"] == 1
    assert saved_report["kept_steps"][0]["step_id"] == "sql_a"

    val_res = runner.invoke(app, ["validate", str(out_yaml)])
    assert val_res.exit_code == 0


def test_cli_crystallize_keep_empty_and_error_cases(tmp_path: Path) -> None:
    no_lineage_steps = [
        {"step_id": "probe", "action_ref": "nl2sql.query", "row_count": 0},
        {"step_id": "final", "action_ref": "nl2sql.query", "row_count": 5},
    ]
    traj_path = tmp_path / "linear.json"
    traj_path.write_text(json.dumps(no_lineage_steps), encoding="utf-8")

    pruned = runner.invoke(app, ["crystallize", str(traj_path)])
    assert pruned.exit_code == 0
    assert list(yaml.safe_load(pruned.stdout)["spec"]["nodes"].keys()) == ["final"]

    kept = runner.invoke(app, ["crystallize", str(traj_path), "--keep-empty"])
    assert kept.exit_code == 0
    assert list(yaml.safe_load(kept.stdout)["spec"]["nodes"].keys()) == ["probe", "final"]

    missing = runner.invoke(app, ["crystallize", str(tmp_path / "does_not_exist.json")])
    assert missing.exit_code == 1

    all_failed = tmp_path / "failed.json"
    all_failed.write_text(
        json.dumps([{"step_id": "s1", "action_ref": "nl2sql.query", "status": "failed"}]),
        encoding="utf-8",
    )
    failed_res = runner.invoke(app, ["crystallize", str(all_failed)])
    assert failed_res.exit_code == 1
    assert "no valid steps remain" in failed_res.stderr


def test_schema_sync_guard_passes_detects_drift_and_writes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    guard = _load_schema_guard_module()

    # Repo schema itself must be in sync
    assert guard.check_schema_sync() == 0
    out = capsys.readouterr()
    assert "OK: schema is in sync" in out.out

    # Missing file fails
    missing_path = tmp_path / "missing.schema.json"
    assert guard.check_schema_sync(missing_path) == 1
    assert "not found" in capsys.readouterr().err

    # Drifted file fails with diff hint
    drifted_path = tmp_path / "drifted.schema.json"
    drifted_path.write_text('{"title": "Stale"}\n', encoding="utf-8")
    assert guard.check_schema_sync(drifted_path) == 1
    err = capsys.readouterr().err
    assert "schema drift detected" in err

    # --write repairs drift and subsequent check passes
    assert guard.main(["--schema-path", str(drifted_path), "--write"]) == 0
    assert guard.main(["--schema-path", str(drifted_path)]) == 0
