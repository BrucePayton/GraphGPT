from __future__ import annotations

import importlib.metadata
import json
import shutil
import subprocess
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer

from graphgpt import __version__
from graphgpt.adapters.converters import CONVERSION_FORMATS
from graphgpt.adapters.ecosystems import BUILTIN_ECOSYSTEM_TARGETS
from graphgpt.api import (
    compile_workflow,
    convert_asset,
    crystallize_trajectory_file,
    detect_asset_format,
    inspect_workflow,
    prepare_runtime_input,
    render_ecosystem_bundle,
    validate_workflow,
    write_conversion_result,
    write_ecosystem_bundle,
)
from graphgpt.application.secrets import redact_secrets
from graphgpt.domain.conversion import Fidelity
from graphgpt.domain.diagnostics import GraphGPTError, Severity
from graphgpt.dsl.models import WorkflowDocument
from graphgpt.evaluation import evaluation_manifest
from graphgpt.observability import callback_for, flush_tracing
from graphgpt.plugin import PLUGIN_API_VERSION, inspect_installed_plugins
from graphgpt.project import TEMPLATES, initialize_plugin, initialize_project, to_mermaid
from graphgpt.runtime import RuntimeCommand, StateInput
from graphgpt.threading_runtime import require_free_threading, threading_status
from graphgpt.tracing import merge_trace_config

app = typer.Typer(help="GraphGPT: compile versioned YAML workflows to native LangGraph.")
plugin_app = typer.Typer(help="Create, inspect, and validate GraphGPT plugins.")
ecosystem_app = typer.Typer(help="Export GraphGPT workflows to agent framework ecosystems.")
app.add_typer(plugin_app, name="plugin")
app.add_typer(ecosystem_app, name="ecosystem")


class OutputFormat(StrEnum):
    HUMAN = "human"
    JSON = "json"


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True),
    ] = False,
) -> None:
    """Build, validate, and run native LangGraph applications."""


@app.command()
def validate(
    path: Path,
    output: Annotated[OutputFormat, typer.Option("--output", "-o")] = OutputFormat.HUMAN,
) -> None:
    """Validate schema and graph semantics without importing user code."""
    try:
        diagnostics = validate_workflow(path)
    except GraphGPTError as exc:
        _emit_diagnostics(exc.diagnostics, output)
        raise typer.Exit(1) from exc
    _emit_diagnostics(diagnostics, output)
    if any(item.severity == Severity.ERROR for item in diagnostics):
        raise typer.Exit(1)
    if not diagnostics and output == OutputFormat.HUMAN:
        typer.echo(f"OK: {path}")


@app.command("inspect")
def inspect_command(path: Path) -> None:
    """Print deterministic normalized IR as JSON."""
    try:
        typer.echo(
            json.dumps(redact_secrets(inspect_workflow(path).to_dict()), indent=2, sort_keys=True)
        )
    except GraphGPTError as exc:
        _emit_diagnostics(exc.diagnostics, OutputFormat.HUMAN)
        raise typer.Exit(1) from exc


@app.command()
def evaluation(path: Path) -> None:
    """Print a deterministic evaluation manifest without contacting Langfuse."""
    diagnostics = validate_workflow(path)
    if any(item.severity == Severity.ERROR for item in diagnostics):
        _emit_diagnostics(diagnostics, OutputFormat.HUMAN)
        raise typer.Exit(1)
    typer.echo(json.dumps(evaluation_manifest(inspect_workflow(path)), indent=2, sort_keys=True))


@app.command()
def run(
    path: Path,
    input: Annotated[str | None, typer.Option("--input", "-i")] = None,
    stream: Annotated[bool, typer.Option("--stream")] = False,
    trace: Annotated[str, typer.Option("--trace")] = "none",
    max_concurrency: Annotated[int | None, typer.Option("--max-concurrency", min=1)] = None,
    free_threading: Annotated[
        bool, typer.Option("--require-free-threading", help="Fail if the GIL is enabled.")
    ] = False,
    thread_id: Annotated[str | None, typer.Option("--thread-id")] = None,
    config: Annotated[
        str,
        typer.Option("--config", help="RunnableConfig JSON with tags, metadata, or configurable."),
    ] = "{}",
    resume: Annotated[
        str | None,
        typer.Option("--resume", help="JSON response for a dynamic interrupt()."),
    ] = None,
    continue_thread: Annotated[
        bool,
        typer.Option("--continue", help="Resume a static interrupt with None input."),
    ] = False,
) -> None:
    """Compile and invoke a workflow locally."""
    if trace not in {"none", "langsmith", "langfuse"}:
        raise typer.BadParameter("trace must be none, langsmith, or langfuse")
    selected_inputs = sum((input is not None, resume is not None, continue_thread))
    if selected_inputs > 1:
        raise typer.BadParameter("--input, --resume, and --continue are mutually exclusive")
    try:
        invocation_config = _json_object(config, "config")
        if max_concurrency is not None:
            invocation_config["max_concurrency"] = max_concurrency
        configurable = invocation_config.setdefault("configurable", {})
        if not isinstance(configurable, dict):
            raise ValueError("config.configurable must be a JSON object")
        if thread_id:
            configurable["thread_id"] = thread_id
        if not configurable:
            invocation_config.pop("configurable")

        if resume is not None:
            resume_value = json.loads(resume)
            if not configurable.get("thread_id"):
                raise ValueError("--resume requires --thread-id or config.configurable.thread_id")
            runtime_input: StateInput | RuntimeCommand = RuntimeCommand.resume(resume_value)
        elif continue_thread:
            if not configurable.get("thread_id"):
                raise ValueError("--continue requires --thread-id or config.configurable.thread_id")
            runtime_input = RuntimeCommand.continue_thread()
        else:
            parsed_input = json.loads(input or "{}")
            if not isinstance(parsed_input, dict):
                raise ValueError("input must be a JSON object")
            runtime_input = StateInput(parsed_input)
        payload: Any = prepare_runtime_input(path, runtime_input)
        graph = compile_workflow(path)
        invocation_config = merge_trace_config(inspect_workflow(path), invocation_config)
        callback = callback_for(trace)  # type: ignore[arg-type]
        if callback:
            invocation_config["callbacks"] = [callback]
        if free_threading:
            require_free_threading()
        try:
            if stream:
                for event in graph.stream(payload, config=invocation_config or None):
                    typer.echo(json.dumps(event, default=str, sort_keys=True))
            else:
                result = graph.invoke(payload, config=invocation_config or None)
                typer.echo(json.dumps(result, default=str))
            if free_threading:
                require_free_threading()
        finally:
            flush_tracing(trace)
    except (GraphGPTError, json.JSONDecodeError, RuntimeError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


def _json_object(value: str, name: str) -> dict[str, Any]:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError(f"{name} must be a JSON object")
    return parsed


@app.command()
def init(
    destination: Path,
    template: Annotated[str, typer.Option("--template", "-t")] = "chat",
    python_version: Annotated[str, typer.Option("--python-version")] = "3.11",
) -> None:
    """Create a LangGraph CLI-ready GraphGPT project."""
    try:
        created = initialize_project(template, destination, python_version=python_version)
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Created {len(created)} files in {destination}")


@plugin_app.command("list")
def plugin_list(
    output: Annotated[OutputFormat, typer.Option("--output", "-o")] = OutputFormat.HUMAN,
) -> None:
    """Discover and validate installed graphgpt.plugins entry points."""
    inspections = inspect_installed_plugins()
    if output == OutputFormat.JSON:
        typer.echo(json.dumps([item.to_dict() for item in inspections], indent=2))
    elif not inspections:
        typer.echo("No GraphGPT plugins installed.")
    else:
        for item in inspections:
            if item.healthy and item.manifest:
                capabilities = ",".join(sorted(item.manifest.capabilities))
                package = f" ({item.distribution})" if item.distribution else ""
                typer.echo(f"OK {item.name} {item.manifest.version} [{capabilities}]{package}")
            else:
                for diagnostic in item.diagnostics:
                    typer.echo(diagnostic.render())
    if any(not item.healthy for item in inspections):
        raise typer.Exit(1)


@plugin_app.command("init")
def plugin_init(
    destination: Path,
    name: Annotated[str, typer.Option("--name", "-n")],
) -> None:
    """Create an installable community plugin package with tests and entry point."""
    try:
        created = initialize_plugin(name, destination)
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Created plugin '{name}' with {len(created)} files in {destination}")


@ecosystem_app.command("list")
def ecosystem_list() -> None:
    """List built-in ecosystem export targets."""
    for target in BUILTIN_ECOSYSTEM_TARGETS:
        typer.echo(target)


@ecosystem_app.command("export")
def ecosystem_export(
    path: Path,
    target: Annotated[str, typer.Option("--target", "-t")],
    base_url: Annotated[str, typer.Option("--base-url")],
    output: Annotated[Path, typer.Option("--output", "-o")],
    auth: Annotated[str, typer.Option("--auth")] = "bearer",
) -> None:
    """Create importable Dify, n8n, or plugin-provided integration assets."""
    try:
        artifacts = render_ecosystem_bundle(
            path,
            target=target,
            base_url=base_url,
            auth=auth,
        )
        created = write_ecosystem_bundle(artifacts, output)
    except (GraphGPTError, FileExistsError, OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Created {len(created)} {target} ecosystem artifacts in {output}")


@app.command("formats")
def conversion_formats() -> None:
    """List built-in universal conversion formats."""
    for format_name in CONVERSION_FORMATS:
        typer.echo(format_name)


@app.command("detect")
def detect_command(path: Path) -> None:
    """Detect an MCP, Skill, workflow, LangGraph, Dify, or universal asset."""
    try:
        typer.echo(detect_asset_format(path))
    except (OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("convert")
def convert_command(
    path: Path,
    target: Annotated[str, typer.Option("--to", "-t")],
    output: Annotated[Path, typer.Option("--output", "-o")],
    source: Annotated[str, typer.Option("--from", "-f")] = "auto",
    base_url: Annotated[str | None, typer.Option("--base-url")] = None,
    fail_on_lossy: Annotated[bool, typer.Option("--fail-on-lossy")] = False,
) -> None:
    """Convert through the universal IR and emit a machine-readable fidelity report."""
    try:
        options = {"base_url": base_url} if base_url else {}
        result = convert_asset(
            path,
            source=source,
            target=target,
            options=options,
        )
        if fail_on_lossy and result.fidelity in {Fidelity.LOSSY, Fidelity.UNSUPPORTED}:
            typer.echo(json.dumps(result.report(), indent=2), err=True)
            raise typer.Exit(2)
        created = write_conversion_result(result, output)
    except typer.Exit:
        raise
    except (GraphGPTError, FileExistsError, OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(
        f"Created {len(created)} artifacts in {output} "
        f"({result.source_format} -> {result.target_format}, {result.fidelity.value})"
    )


@app.command("crystallize")
def crystallize_command(
    path: Path,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write crystallized workflow YAML to a file."),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option("--name", "-n", help="Override the crystallized workflow metadata.name."),
    ] = None,
    target_artifact: Annotated[
        list[str] | None,
        typer.Option(
            "--target-artifact",
            "-a",
            help="Target artifact ID to backward-slice from (repeatable).",
        ),
    ] = None,
    report: Annotated[
        bool,
        typer.Option(
            "--report",
            help="Emit JSON crystallization summary (to stdout with -o, or stderr otherwise).",
        ),
    ] = False,
    report_output: Annotated[
        Path | None,
        typer.Option("--report-output", help="Write JSON crystallization summary to a file."),
    ] = None,
    keep_empty: Annotated[
        bool,
        typer.Option(
            "--keep-empty",
            help="Keep unreferenced zero-row steps instead of pruning them.",
        ),
    ] = False,
) -> None:
    """Slice an exploratory trajectory file and compile a lossless GraphGPT DAG workflow."""
    try:
        result = crystallize_trajectory_file(
            path,
            name=name,
            target_artifacts=target_artifact or None,
            drop_empty_unreferenced=not keep_empty,
        )
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(result.workflow_yaml, encoding="utf-8")
        else:
            typer.echo(result.workflow_yaml, nl=False)

        if report_output or report:
            rendered_report = json.dumps(result.report(), indent=2, sort_keys=True) + "\n"
            if report_output:
                report_output.parent.mkdir(parents=True, exist_ok=True)
                report_output.write_text(rendered_report, encoding="utf-8")
            if report:
                typer.echo(rendered_report, nl=False, err=output is None)
    except (GraphGPTError, OSError, ValueError, json.JSONDecodeError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command()
def schema(output: Annotated[Path | None, typer.Option("--output", "-o")] = None) -> None:
    """Export the v1alpha1 JSON Schema."""
    rendered = json.dumps(WorkflowDocument.model_json_schema(), indent=2, sort_keys=True) + "\n"
    if output:
        output.write_text(rendered, encoding="utf-8")
    else:
        typer.echo(rendered, nl=False)


@app.command()
def export(
    path: Path,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    format: Annotated[str, typer.Option("--format", "-f")] = "mermaid",
) -> None:
    """Export a normalized workflow as Mermaid or JSON IR."""
    graph = inspect_workflow(path)
    if format == "mermaid":
        rendered = to_mermaid(graph)
    elif format == "json":
        rendered = json.dumps(redact_secrets(graph.to_dict()), indent=2, sort_keys=True) + "\n"
    else:
        raise typer.BadParameter("format must be mermaid or json")
    if output:
        output.write_text(rendered, encoding="utf-8")
    else:
        typer.echo(rendered, nl=False)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def dev(
    context: typer.Context,
    config: Annotated[Path, typer.Option("--config", "-c")] = Path("langgraph.json"),
) -> None:
    """Delegate development serving to the official LangGraph CLI."""
    executable = shutil.which("langgraph")
    if not executable:
        typer.echo("langgraph CLI not found; install langgraph-cli[inmem]", err=True)
        raise typer.Exit(1)
    config_path = config.expanduser().resolve()
    if not config_path.is_file():
        typer.echo(f"LangGraph config not found: {config}", err=True)
        raise typer.Exit(1)
    result = subprocess.run(
        [executable, "dev", "--config", config_path.name, *context.args],
        cwd=config_path.parent,
        check=False,
    )
    raise typer.Exit(result.returncode)


@app.command()
def doctor() -> None:
    """Report runtime, integrations, and CLI compatibility."""
    typer.echo(f"GraphGPT {__version__}")
    typer.echo(f"Python {sys.version.split()[0]}")
    status = threading_status()
    typer.echo(f"free-threaded build: {status['free_threaded_build']}")
    typer.echo(f"GIL enabled: {status['gil_enabled']}")
    typer.echo(f"plugin API: {PLUGIN_API_VERSION}")
    for package in ("langgraph", "langchain", "langsmith", "langfuse"):
        try:
            version = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            version = "not installed"
        typer.echo(f"{package}: {version}")
    typer.echo(f"langgraph CLI: {shutil.which('langgraph') or 'not installed'}")
    typer.echo("templates: " + ", ".join(TEMPLATES))
    typer.echo("ecosystems: " + ", ".join(BUILTIN_ECOSYSTEM_TARGETS))
    typer.echo("conversion formats: " + ", ".join(CONVERSION_FORMATS))


def _emit_diagnostics(diagnostics: list[Any], output: OutputFormat) -> None:
    if output == OutputFormat.JSON:
        typer.echo(json.dumps([item.to_dict() for item in diagnostics], indent=2))
    else:
        for item in diagnostics:
            typer.echo(item.render())


if __name__ == "__main__":
    app()
