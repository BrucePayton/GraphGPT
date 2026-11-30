"""CPU-bound sibling nodes; each owns its inputs and returns an isolated update."""

import threading

from graphgpt.threading_runtime import threading_status


def calculate(state: dict) -> dict:
    iterations = state["iterations"]
    if iterations < 0:
        raise ValueError("iterations must be non-negative")
    return {
        "results": [
            {
                "thread_id": threading.get_ident(),
                "gil_enabled": threading_status()["gil_enabled"],
                "checksum": sum(i * i for i in range(iterations)),
            }
        ]
    }
