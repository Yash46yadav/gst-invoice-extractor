"""Verify cooperative model inference lifecycle without loading model libraries."""

import asyncio
from threading import Event, Lock
from unittest.mock import AsyncMock

from model_service.lifecycle import InferenceCancelled, run_inference


def test_normal_completion_stops_disconnect_watcher() -> None:
    async def scenario() -> None:
        request = AsyncMock()
        request.is_disconnected.return_value = False

        result = await run_inference(request, lambda value, stop: value, "complete")

        assert result == "complete"
        calls = request.is_disconnected.await_count
        await asyncio.sleep(0.15)
        assert request.is_disconnected.await_count == calls

    asyncio.run(scenario())


def test_disconnect_signals_generation_and_waits_for_thread_exit() -> None:
    async def scenario() -> None:
        request = AsyncMock()
        request.is_disconnected.side_effect = (False, True)
        exited = Event()

        def inference(stop: Event) -> None:
            assert stop.wait(timeout=2)
            exited.set()
            raise InferenceCancelled

        try:
            await run_inference(request, inference)
        except InferenceCancelled:
            pass
        else:
            raise AssertionError("disconnect did not cancel inference")
        assert exited.is_set()

    asyncio.run(scenario())


def test_inference_exception_stops_disconnect_watcher() -> None:
    async def scenario() -> None:
        request = AsyncMock()
        request.is_disconnected.return_value = False

        def inference(stop: Event) -> None:
            raise RuntimeError("bounded fixture")

        try:
            await run_inference(request, inference)
        except RuntimeError:
            pass
        else:
            raise AssertionError("inference exception was not propagated")
        calls = request.is_disconnected.await_count
        await asyncio.sleep(0.15)
        assert request.is_disconnected.await_count == calls

    asyncio.run(scenario())


def test_slot_is_released_only_after_inference_thread_exits() -> None:
    async def scenario() -> None:
        request = AsyncMock()
        request.is_disconnected.side_effect = (False, True)
        gate = Lock()
        exited = Event()

        def inference(stop: Event) -> None:
            assert stop.wait(timeout=2)
            exited.set()
            raise InferenceCancelled

        assert gate.acquire(blocking=False)
        try:
            try:
                await run_inference(request, inference)
            except InferenceCancelled:
                pass
            else:
                raise AssertionError("disconnect did not cancel inference")
            assert exited.is_set()
            assert not gate.acquire(blocking=False)
        finally:
            gate.release()

        assert gate.acquire(blocking=False)
        gate.release()

    asyncio.run(scenario())
