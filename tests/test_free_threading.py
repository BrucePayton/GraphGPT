import sys
import threading
import tomllib

import pytest
import yaml
from typer.testing import CliRunner

from graphgpt import compile_workflow
from graphgpt.cli import app
from graphgpt.project import initialize_project
from graphgpt.threading_runtime import require_free_threading, threading_status


def test_parallel_cpu_nodes_and_state_merge(tmp_path):
    barrier = threading.Barrier(2, timeout=10)
    ids = set()
    lock = threading.Lock()
    statuses = []

    def work(_):
        with lock:
            ids.add(threading.get_ident())
            statuses.append(threading_status())
        barrier.wait()
        result = sum(i * i for i in range(100_000))
        return {"values": [result]}

    doc = {
        "apiVersion": "graphgpt.dev/v1alpha1",
        "kind": "Workflow",
        "metadata": {"name": "parallel_cpu"},
        "spec": {
            "state": {"fields": {"values": {"type": "array", "reducer": "add"}}},
            "nodes": {n: {"use": "registry:work"} for n in ("left", "right")},
            "edges": [
                {"from": a, "to": b}
                for a, b in [
                    ("$start", "left"),
                    ("$start", "right"),
                    ("left", "$end"),
                    ("right", "$end"),
                ]
            ],
        },
    }
    path = tmp_path / "parallel.yaml"
    path.write_text(yaml.safe_dump(doc))
    graph = compile_workflow(path, bindings={"work": work})
    for _ in range(3):
        assert graph.invoke({"values": []}, {"max_concurrency": 2}) == {
            "values": [sum(i * i for i in range(100_000))] * 2
        }
    assert len(ids) >= 2
    if threading_status()["free_threaded_build"]:
        require_free_threading()
        assert all(not status["gil_enabled"] for status in statuses)


def test_runtime_guard_and_diagnostics(monkeypatch):
    monkeypatch.setattr("graphgpt.threading_runtime.sysconfig.get_config_var", lambda _: 1)
    monkeypatch.setattr(sys, "_is_gil_enabled", lambda: False, raising=False)
    require_free_threading()
    assert "GIL enabled: False" in CliRunner().invoke(app, ["doctor"]).stdout
    monkeypatch.setattr(sys, "_is_gil_enabled", lambda: True, raising=False)
    with pytest.raises(RuntimeError, match="GIL disabled"):
        require_free_threading()


def test_python314_template_and_cli(tmp_path, monkeypatch):
    monkeypatch.delitem(sys.modules, "nodes", raising=False)
    project = tmp_path / "project"
    result = CliRunner().invoke(
        app, ["init", str(project), "--template", "loop", "--python-version", "3.14"]
    )
    assert result.exit_code == 0, result.output
    assert (project / ".python-version").read_text() == "3.14+gil\n"
    assert (
        tomllib.loads((project / "pyproject.toml").read_text())["project"]["requires-python"]
        == ">=3.14"
    )
    result = CliRunner().invoke(
        app,
        ["run", str(project / "workflow.yaml"), "--input", '{"count":0}', "--max-concurrency", "2"],
    )
    assert result.exit_code == 0, result.output
    assert '"count": 3' in result.stdout
    with pytest.raises(FileExistsError):
        initialize_project("loop", project, python_version="3.14")


def test_guard_fails_before_execution(tmp_path, monkeypatch):
    project = tmp_path / "project"
    initialize_project("loop", project)
    calls = []
    monkeypatch.setattr("graphgpt.cli.compile_workflow", lambda _: calls.append("compiled"))
    monkeypatch.setattr(
        "graphgpt.threading_runtime.threading_status",
        lambda: {"free_threaded_build": False, "gil_enabled": True},
    )
    result = CliRunner().invoke(
        app,
        [
            "run",
            str(project / "workflow.yaml"),
            "--input",
            '{"count":0}',
            "--require-free-threading",
        ],
    )
    assert result.exit_code == 1
    assert "3.14t" in result.output
    assert calls == ["compiled"]


@pytest.mark.parametrize("version", ["3.11t", "3.13t", "3.14t", "3.14oops"])
def test_rejects_invalid_threaded_targets(tmp_path, version):
    with pytest.raises(ValueError):
        initialize_project("loop", tmp_path / "bad", python_version=version)
    assert not (tmp_path / "bad").exists()
