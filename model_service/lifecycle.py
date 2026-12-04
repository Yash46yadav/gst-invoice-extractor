"""Cooperative lifecycle helpers for one background inference call."""

import asyncio
from contextlib import suppress
from threading import Event
from typing import Any, Callable

from starlette.concurrency import run_in_threadpool


class InferenceCancelled(Exception):
    """Indicate that generation stopped after its client disconnected."""


async def _watch_disconnect(request: Any, stop: Event) -> None:
    """Signal a running inference after the uploaded request disconnects."""
    while not stop.is_set():
        if await request.is_disconnected():
            stop.set()
            return
        await asyncio.sleep(0.1)


async def run_inference(request: Any, function: Callable[..., Any], *args: Any) -> Any:
    """Run inference until completion while cooperatively watching disconnects."""
    stop = Event()
    watcher = asyncio.create_task(_watch_disconnect(request, stop))
    worker = asyncio.create_task(run_in_threadpool(function, *args, stop))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        stop.set()
        with suppress(asyncio.CancelledError, Exception):
            await asyncio.shield(worker)
        raise
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
