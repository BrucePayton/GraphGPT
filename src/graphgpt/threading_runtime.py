"""Inspect the actual interpreter; never force unsafe extensions to run without the GIL."""

from __future__ import annotations

import sys
import sysconfig
from typing import TypedDict


class ThreadingStatus(TypedDict):
    free_threaded_build: bool
    gil_enabled: bool


def threading_status() -> ThreadingStatus:
    check_gil = getattr(sys, "_is_gil_enabled", lambda: True)
    return {
        "free_threaded_build": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
        "gil_enabled": bool(check_gil()),
    }


def require_free_threading() -> None:
    status = threading_status()
    if not status["free_threaded_build"] or status["gil_enabled"]:
        raise RuntimeError(
            "Free threading requires Python 3.14t with the GIL disabled. "
            "The current orjson dependency blocks this mode; use regular Python 3.14 "
            "for supported multithreaded execution. Do not force PYTHON_GIL=0 "
            "to bypass extension compatibility checks."
        )
