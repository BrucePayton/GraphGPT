import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

UV = shutil.which("uv")
EXAMPLE = Path(__file__).parents[1] / "examples" / "full-featured"


@pytest.mark.integration
@pytest.mark.skipif(UV is None, reason="uv is required to install the example plugin")
def test_full_featured_example_runs_as_installed_project() -> None:
    result = subprocess.run(
        # Use the matrix interpreter even when uv also sees a free-threaded build.
        [
            str(UV),
            "run",
            "--python",
            sys.executable,
            "--project",
            str(EXAMPLE),
            "--locked",
            "graphgpt-full-example",
        ],
        cwd=EXAMPLE,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["status"] == "ok"
    assert set(report["features"]) >= {
        "plugin",
        "send-fanout",
        "subgraph-mapping",
        "retry",
        "cache",
        "command",
        "interrupt-resume",
        "sync-async-stream",
    }
