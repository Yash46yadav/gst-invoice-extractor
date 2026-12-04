"""Cooperative lifecycle helpers for one background inference call."""

import asyncio
import logging
import time
from contextlib import suppress
from threading import Event
from typing import Any, Callable

from starlette.concurrency import run_in_threadpool

LOG = logging.getLogger(__name__)


class InferenceCancelled(Exception):
    """Indicate that generation stopped after its client disconnected."""


def log_inference_stage(stage: str, started: float, stop: Event) -> None:
    """Log bounded progress without model inputs or outputs."""
    LOG.warning(
        "model_inference_stage stage=%s elapsed_seconds=%.3f cancellation_requested=%s",
        stage, time.monotonic() - started, str(stop.is_set()).lower(),
    )


def ensure_inference_active(stage: str, started: float, stop: Event) -> None:
    """Stop before another expensive stage after a client disconnect."""
    if stop.is_set():
        LOG.warning(
            "model_inference_cancelled stage=%s elapsed_seconds=%.3f "
            "cancellation_requested=true",
            stage, time.monotonic() - started,
        )
        raise InferenceCancelled


def run_pre_generation_stages(
    stop: Event,
    prompt_preprocess: Callable[[], Any],
    image_preprocess: Callable[[Any, float], Any],
    generate: Callable[[Any, float], Any],
) -> Any:
    """Run checked preprocessing stages and enter generation once still active."""
    started = time.monotonic()
    ensure_inference_active("before_prompt_preprocessing", started, stop)
    prompt = prompt_preprocess()
    log_inference_stage("prompt_preprocessing_complete", started, stop)
    ensure_inference_active("before_image_preprocessing", started, stop)
    inputs = image_preprocess(prompt, started)
    log_inference_stage("image_preprocessing_complete", started, stop)
    ensure_inference_active("before_generate", started, stop)
    log_inference_stage("generate_enter", started, stop)
    return generate(inputs, started)


async def _watch_disconnect(request: Any, stop: Event, started: float) -> None:
    """Wait as the sole receive-channel reader for a client disconnect."""
    try:
        while not stop.is_set():
            message = await request.receive()
            if message.get("type") != "http.disconnect":
                continue
            LOG.warning(
                "model_client_disconnect_detected elapsed_seconds=%.3f",
                time.monotonic() - started,
            )
            stop.set()
            return
    except asyncio.CancelledError:
        raise
    except Exception:
        LOG.warning("model_disconnect_watcher_exit reason=RECEIVE_ERROR")


async def run_inference(request: Any, function: Callable[..., Any], *args: Any) -> Any:
    """Run inference until completion while cooperatively watching disconnects."""
    stop = Event()
    started = time.monotonic()
    watcher = asyncio.create_task(_watch_disconnect(request, stop, started))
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
        log = LOG.warning if stop.is_set() else LOG.info
        log(
            "model_inference_exit elapsed_seconds=%.3f cancellation_requested=%s",
            time.monotonic() - started, str(stop.is_set()).lower(),
        )
