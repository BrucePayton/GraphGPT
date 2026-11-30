"""Importable, pure CPU task. No graph, callbacks, or external writes in workers."""

import os


def calculate(state: dict) -> dict:
    return {
        "results": [
            {
                "pid": os.getpid(),
                "checksum": sum(i * i for i in range(state["iterations"])),
            }
        ]
    }
