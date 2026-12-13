"""Verify schemas/workflow-v1alpha1.schema.json matches WorkflowDocument.model_json_schema()."""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

from graphgpt.dsl.models import WorkflowDocument

DEFAULT_SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent / "schemas" / "workflow-v1alpha1.schema.json"
)


def render_schema() -> str:
    """Render the canonical v1alpha1 JSON Schema string."""
    return json.dumps(WorkflowDocument.model_json_schema(), indent=2, sort_keys=True) + "\n"


def check_schema_sync(schema_path: Path = DEFAULT_SCHEMA_PATH, *, write: bool = False) -> int:
    """Return 0 if the schema file matches the model, or 1 on drift (unless write=True)."""
    expected = render_schema()
    if write:
        schema_path.parent.mkdir(parents=True, exist_ok=True)
        schema_path.write_text(expected, encoding="utf-8")
        print(f"WROTE: {schema_path}")
        return 0

    if not schema_path.is_file():
        print(f"ERROR: schema file not found: {schema_path}", file=sys.stderr)
        print(
            "Run `uv run python scripts/check_schema_sync.py --write` to regenerate.",
            file=sys.stderr,
        )
        return 1

    actual = schema_path.read_text(encoding="utf-8")
    if actual == expected:
        print(f"OK: schema is in sync ({schema_path})")
        return 0

    diff_lines = list(
        difflib.unified_diff(
            actual.splitlines(),
            expected.splitlines(),
            fromfile=str(schema_path),
            tofile="WorkflowDocument.model_json_schema()",
            lineterm="",
        )
    )
    print(f"ERROR: schema drift detected in {schema_path}", file=sys.stderr)
    for line in diff_lines[:60]:
        print(line, file=sys.stderr)
    if len(diff_lines) > 60:
        print(f"... ({len(diff_lines) - 60} more diff lines omitted)", file=sys.stderr)
    print(
        "Run `uv run graphgpt schema -o schemas/workflow-v1alpha1.schema.json` "
        "or `uv run python scripts/check_schema_sync.py --write` to sync.",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check GraphGPT v1alpha1 JSON Schema sync.")
    parser.add_argument(
        "--schema-path",
        type=Path,
        default=DEFAULT_SCHEMA_PATH,
        help="Path to workflow-v1alpha1.schema.json",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Overwrite the schema file with the current model schema.",
    )
    args = parser.parse_args(argv)
    return check_schema_sync(args.schema_path, write=args.write)


if __name__ == "__main__":
    raise SystemExit(main())
