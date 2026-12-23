from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from graphgpt.project import initialize_project

LANGGRAPH_CLI = shutil.which("langgraph")


def _validate_project(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    project = tmp_path / "agent"
    initialize_project("branch", project)

    # Never pass provider credentials, proxy settings or tracing config to the dev server.
    env = {key: os.environ[key] for key in ("PATH", "TMPDIR", "SYSTEMROOT") if key in os.environ}
    env.update(
        HOME=str(tmp_path),
        LANGGRAPH_CLI_NO_ANALYTICS="1",
        LANGGRAPH_NO_VERSION_CHECK="1",
        LANGSMITH_TRACING="false",
        LANGCHAIN_TRACING_V2="false",
        DO_NOT_TRACK="1",
        NO_PROXY="localhost,127.0.0.1",
    )
    validated = subprocess.run(
        [str(LANGGRAPH_CLI), "validate", "--config", "langgraph.json"],
        cwd=project,
        env=env,
        check=False,
        timeout=30,
        capture_output=True,
        text=True,
    )
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert "is valid" in validated.stdout

    return project, env


@pytest.mark.integration
@pytest.mark.skipif(LANGGRAPH_CLI is None, reason="install the 'cli' extra")
def test_validate_generated_project(tmp_path: Path) -> None:
    _validate_project(tmp_path)


@pytest.mark.integration
@pytest.mark.skipif(LANGGRAPH_CLI is None, reason="install the 'cli' extra")
def test_generated_project_loads_in_langgraph_agent_server(tmp_path: Path) -> None:
    project, env = _validate_project(tmp_path)
    port = _available_port()
    log = tmp_path / "server.log"
    with log.open("w") as output:
        server = subprocess.Popen(
            [
                str(LANGGRAPH_CLI),
                "dev",
                "--config",
                "langgraph.json",
                "--no-browser",
                "--no-reload",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=project,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            text=True,
        )
    try:
        local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if server.poll() is not None:
                pytest.fail(_server_output(log, "Agent Server exited during startup"))
            try:
                with local.open(f"http://127.0.0.1:{port}/ok", timeout=1) as response:
                    assert response.status == 200
                    break
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.2)
        else:
            pytest.fail(_server_output(log, "Agent Server did not become healthy"))
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def _available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _server_output(log: Path, message: str) -> str:
    return message + "\n" + log.read_text(errors="replace")[-4000:]
