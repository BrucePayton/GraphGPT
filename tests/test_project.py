import json
import tomllib
from pathlib import Path

import pytest

from graphgpt.project import _template_files, initialize_plugin, initialize_project


def test_init_generates_langgraph_cli_project(tmp_path: Path) -> None:
    output = tmp_path / "agent"
    created = initialize_project("branch", output)
    assert len(created) == 6
    config = json.loads((output / "langgraph.json").read_text(encoding="utf-8"))
    assert config == {
        "dependencies": ["."],
        "graphs": {"branch": "./graph.py:graph"},
        "env": ".env",
    }
    assert "compile_workflow" in (output / "graph.py").read_text(encoding="utf-8")
    package_config = (output / "pyproject.toml").read_text(encoding="utf-8")
    assert "graphgpt-builder>=0.11.1,<0.12" in package_config


def test_template_files_ignore_runtime_artifacts(tmp_path: Path) -> None:
    (tmp_path / "workflow.yaml").write_text("kind: Workflow\n", encoding="utf-8")
    (tmp_path / "nodes.py").write_text("", encoding="utf-8")
    (tmp_path / "nodes.pyc").write_bytes(b"bytecode")
    (tmp_path / ".DS_Store").write_bytes(b"metadata")
    (tmp_path / "__pycache__").mkdir()

    assert [path.name for path in _template_files(tmp_path)] == ["nodes.py", "workflow.yaml"]


def test_init_preflights_all_outputs_before_writing(tmp_path: Path) -> None:
    output = tmp_path / "agent"
    output.mkdir()
    graph_module = output / "graph.py"
    graph_module.write_text("# keep me\n", encoding="utf-8")

    try:
        initialize_project("branch", output)
    except FileExistsError as exc:
        assert str(graph_module) in str(exc)
    else:
        raise AssertionError("expected an existing generated file to block initialization")

    assert graph_module.read_text(encoding="utf-8") == "# keep me\n"
    assert sorted(path.name for path in output.iterdir()) == ["graph.py"]


def test_plugin_init_generates_publishable_entry_point_and_working_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "community-plugin"

    created = initialize_plugin("community-tools", output)

    assert len(created) == 8
    package_config = tomllib.loads((output / "pyproject.toml").read_text(encoding="utf-8"))
    assert package_config["project"]["name"] == "graphgpt-community-tools"
    assert package_config["project"]["entry-points"]["graphgpt.plugins"] == {
        "community-tools": "graphgpt_community_tools.plugin:plugin"
    }
    assert "graphgpt-builder>=0.11.1,<0.12" in package_config["project"]["dependencies"]
    assert (output / ".github/workflows/ci.yml").is_file()

    monkeypatch.syspath_prepend(str(output / "src"))
    from graphgpt_community_tools.plugin import plugin

    assert plugin.manifest.name == "community-tools"
    node = plugin.resolve("node", "echo", {"prefix": "hello "})
    assert node({"input": "ecosystem"}) == {"result": "hello ecosystem"}


def test_plugin_init_rejects_invalid_names_and_existing_outputs(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="plugin name"):
        initialize_plugin("Invalid Plugin", tmp_path / "invalid")

    output = tmp_path / "existing"
    initialize_plugin("community", output)
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        initialize_plugin("community", output)


def test_release_metadata_matches_builder_and_locks():
    from graphgpt.version import __version__

    root = Path(__file__).resolve().parents[1]
    assert tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"] == __version__
    for path in (root, root / "examples/full-featured"):
        packages = tomllib.loads((path / "uv.lock").read_text())["package"]
        assert [p["version"] for p in packages if p["name"] == "graphgpt-builder"] == [__version__]
    assert f"本分支版本为 v{__version__}。" in (root / "README.md").read_text()
    assert (root / "CHANGELOG.md").read_text().split("## ", 1)[1].startswith(__version__ + " ")
