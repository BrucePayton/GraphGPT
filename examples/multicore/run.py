"""Run from repository root: uv run python examples/multicore/run.py."""

import argparse
import json
import time
from pathlib import Path

from worker import calculate

from graphgpt import CpuNodePool, compile_workflow


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--iterations", type=int, default=10_000_000)
    args = parser.parse_args()
    if args.iterations < 0:
        parser.error("iterations must be non-negative")
    with CpuNodePool(args.workers) as pool:
        graph = compile_workflow(
            Path(__file__).with_name("workflow.yaml"), bindings={"cpu": pool.node(calculate)}
        )
        started = time.perf_counter()
        output = graph.invoke({"iterations": args.iterations}, {"max_concurrency": args.workers})
        print(json.dumps({"elapsed_seconds": time.perf_counter() - started, **output}))


if __name__ == "__main__":
    main()
