"""Install, import, validate, compile and invoke three templates in isolated environments."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from graphgpt.project import initialize_project


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--python", default="3.11")
    args = parser.parse_args()
    wheel = args.wheel.resolve()
    interpreter = args.python + ("+gil" if args.python == "3.14" else "")
    cases = [
        ("branch", {"approved": True}, {"approved": True, "result": "accepted"}),
        ("loop", {"count": 0}, {"count": 3}),
        ("tool-use", {"value": 4}, {"value": 4, "result": 8}),
    ]
    for template, payload, expected in cases:
        with tempfile.TemporaryDirectory(prefix="graphgpt-golden-") as directory:
            root = Path(directory)
            project = root / "project"
            initialize_project(template, project, python_version=args.python)
            subprocess.run(["uv", "venv", "--python", interpreter, str(root / "venv")], check=True)
            python = root / "venv/bin/python"
            subprocess.run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    str(python),
                    str(wheel),
                    str(project),
                    "langgraph==1.2.22",
                    "langchain==1.5.0",
                    "langchain-core==1.8.0",
                ],
                check=True,
            )
            code = (
                "import json, graph; from graphgpt import validate_workflow; "
                "assert not validate_workflow('workflow.yaml'); "
                f"assert graph.graph.invoke({payload!r}) == {expected!r}; "
                "import platform; from importlib.metadata import version; "
                "print(json.dumps({'python':platform.python_version(), "
                "'versions':{n:version(n) for n in "
                "['langgraph','langchain','langchain-core']}}))"
            )
            result = subprocess.run(
                [str(python), "-c", code], cwd=project, check=True, capture_output=True, text=True
            )
            print(json.dumps({"template": template, **json.loads(result.stdout)}))


if __name__ == "__main__":
    main()
