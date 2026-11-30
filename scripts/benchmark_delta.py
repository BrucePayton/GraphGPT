"""Reproducible in-memory checkpoint benchmark; bytes are a serialized size proxy."""

from __future__ import annotations

import hashlib
import json
import pickle
import statistics
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import InMemorySaver

from graphgpt import BindingRegistry, compile_workflow


def benchmark(frequency: int, updates: int = 1005) -> dict[str, object]:
    saver = InMemorySaver()
    doc = {
        "apiVersion": "graphgpt.dev/v1alpha1",
        "kind": "Workflow",
        "metadata": {"name": "delta_benchmark"},
        "spec": {
            "state": {"fields": {"values": {"type": "array", "reducer": "delta-add"}}},
            "nodes": {"step": {"use": "registry:step"}},
            "edges": [{"from": "$start", "to": "step"}, {"from": "step", "to": "$end"}],
            "runtime": {"checkpointer": "registry:saver", "deltaSnapshotFrequency": frequency},
        },
    }
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "workflow.yaml"
        path.write_text(yaml.safe_dump(doc))
        graph = compile_workflow(
            path, registry=BindingRegistry({"saver": saver, "step": lambda _: {"values": ["x"]}})
        )
        config = {"configurable": {"thread_id": "benchmark"}}
        started = time.perf_counter()
        for _ in range(updates):
            graph.invoke({"values": []}, config)
        write_seconds = time.perf_counter() - started
        times = []
        for _ in range(10):
            started = time.perf_counter()
            state = graph.get_state(config)
            times.append(time.perf_counter() - started)
        assert state.values["values"] == ["x"] * updates
        retained_bytes = len(
            pickle.dumps(
                (
                    {
                        t: {ns: dict(items) for ns, items in spaces.items()}
                        for t, spaces in saver.storage.items()
                    },
                    dict(saver.blobs),
                    dict(saver.writes),
                )
            )
        )
        digest = hashlib.sha256(json.dumps(state.values, sort_keys=True).encode()).hexdigest()
        assert graph.invoke(None, state.config)["values"] == ["x"] * updates
        assert graph.invoke({"values": []}, config)["values"] == ["x"] * (updates + 1)
        return {
            "frequency": frequency,
            "updates": updates,
            "state_sha256": digest,
            "write_seconds": write_seconds,
            "median_read_seconds": statistics.median(times),
            "serialized_memory_bytes": retained_bytes,
            "resume_verified": True,
        }


if __name__ == "__main__":
    results = [benchmark(frequency) for frequency in (100, 1000)]
    assert results[0]["state_sha256"] == results[1]["state_sha256"]
    print(
        json.dumps(
            {
                "langgraph": version("langgraph"),
                "backend": "InMemorySaver",
                "size_method": "pickle(storage, blobs, writes); not disk/database bytes",
                "results": results,
            },
            indent=2,
        )
    )
