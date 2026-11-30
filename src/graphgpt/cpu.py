"""Explicitly owned CPU workers for serializable, synchronous state transformations."""

from __future__ import annotations

import asyncio
import inspect
import multiprocessing
import pickle
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor
from threading import Lock
from typing import Any

from langchain_core.runnables import RunnableLambda


def _execute(handler: Callable[[dict[str, Any]], dict[str, Any]], payload: bytes) -> bytes:
    result = handler(pickle.loads(payload))
    if not isinstance(result, dict):
        raise TypeError("CPU nodes must return a dict state update")
    return pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL)


class CpuNodePool:
    """A context-managed process pool shared by independent CPU nodes.

    Handlers must be importable, pickleable synchronous functions accepting one
    state dict and returning a dict update. Workers do not receive RunnableConfig,
    callback objects, graph runtime, or shared mutable state. Running CPU work
    cannot be interrupted by cancelling the awaiting coroutine; closing waits for
    it to finish. Only use trusted, side-effect-free handlers.
    """

    def __init__(self, max_workers: int = 2) -> None:
        if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
            raise ValueError("max_workers must be a positive integer")
        self._max_workers = max_workers
        self._pool: ProcessPoolExecutor | None = None
        self._lock = Lock()
        self._closed = False

    def __enter__(self) -> CpuNodePool:
        with self._lock:
            if self._closed or self._pool is not None:
                raise RuntimeError("CPU pool cannot be reopened or entered twice")
            self._pool = ProcessPoolExecutor(
                max_workers=self._max_workers,
                mp_context=multiprocessing.get_context("spawn"),
            )
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)

    def _submit(self, handler: Any, state: dict[str, Any]) -> Future[bytes]:
        # Snapshot on the caller thread, before queueing, to avoid mutation races.
        payload = pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
        with self._lock:
            if self._pool is None or self._closed:
                raise RuntimeError("CPU pool must be used inside its active context")
            return self._pool.submit(_execute, handler, payload)

    def node(
        self, handler: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> RunnableLambda[dict[str, Any], dict[str, Any]]:
        if not callable(handler) or inspect.iscoroutinefunction(handler):
            raise TypeError("CPU handler must be a synchronous callable")
        # Reject lambdas/local closures before starting a workflow.
        try:
            pickle.dumps(handler, protocol=pickle.HIGHEST_PROTOCOL)
        except (pickle.PicklingError, AttributeError, TypeError) as exc:
            raise TypeError("CPU handler must be importable and pickleable") from exc

        def invoke(state: dict[str, Any]) -> dict[str, Any]:
            result: dict[str, Any] = pickle.loads(self._submit(handler, state).result())
            return result

        async def ainvoke(state: dict[str, Any]) -> dict[str, Any]:
            serialized = await asyncio.wrap_future(self._submit(handler, state))
            result: dict[str, Any] = pickle.loads(serialized)
            return result

        return RunnableLambda(invoke, afunc=ainvoke)
