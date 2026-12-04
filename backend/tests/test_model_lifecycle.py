"""Verify cooperative model inference lifecycle without loading model libraries."""

import asyncio
import logging
import socket
import time
from threading import Event, Lock
from threading import Thread
from unittest.mock import AsyncMock, Mock

import uvicorn
from fastapi import FastAPI, Request, Response
import pytest

from model_service.lifecycle import (
    InferenceCancelled, run_inference, run_pre_generation_stages,
)


def test_normal_completion_stops_disconnect_watcher() -> None:
    async def scenario() -> None:
        request = AsyncMock()

        async def receive() -> dict:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        request.receive.side_effect = receive

        result = await run_inference(request, lambda value, stop: value, "complete")

        assert result == "complete"
        calls = request.receive.await_count
        await asyncio.sleep(0.15)
        assert request.receive.await_count == calls

    asyncio.run(scenario())


def test_disconnect_signals_generation_and_waits_for_thread_exit() -> None:
    async def scenario() -> None:
        request = AsyncMock()
        request.receive.return_value = {"type": "http.disconnect"}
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

        async def receive() -> dict:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        request.receive.side_effect = receive

        def inference(stop: Event) -> None:
            raise RuntimeError("bounded fixture")

        try:
            await run_inference(request, inference)
        except RuntimeError:
            pass
        else:
            raise AssertionError("inference exception was not propagated")
        calls = request.receive.await_count
        await asyncio.sleep(0.15)
        assert request.receive.await_count == calls

    asyncio.run(scenario())


def test_cancellation_during_preprocessing_does_not_enter_generate(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop = Event()
    generate = Mock()

    def image_preprocess(prompt: str, started: float) -> str:
        assert prompt == "prepared prompt"
        assert started <= time.monotonic()
        stop.set()
        return "prepared image"

    caplog.set_level(logging.INFO, logger="model_service.lifecycle")
    with pytest.raises(InferenceCancelled):
        run_pre_generation_stages(
            stop,
            lambda: "prepared prompt",
            image_preprocess,
            generate,
        )

    generate.assert_not_called()
    assert "stage=prompt_preprocessing_complete" in caplog.text
    assert "stage=image_preprocessing_complete" in caplog.text
    assert "stage=before_generate" in caplog.text
    assert "cancellation_requested=true" in caplog.text


def test_pre_generation_stage_markers_are_emitted_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="model_service.lifecycle")

    result = run_pre_generation_stages(
        Event(),
        lambda: "prepared prompt",
        lambda prompt, started: (prompt, started),
        lambda inputs, started: "generated",
    )

    assert result == "generated"
    for stage in (
        "prompt_preprocessing_complete", "image_preprocessing_complete", "generate_enter",
    ):
        assert caplog.text.count(f"stage={stage} ") == 1


def test_slot_is_released_only_after_inference_thread_exits() -> None:
    async def scenario() -> None:
        request = AsyncMock()
        request.receive.return_value = {"type": "http.disconnect"}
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


def test_real_uvicorn_disconnect_cancels_after_complete_upload(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="model_service.lifecycle")
    app = FastAPI()
    gate = Lock()
    inference_started = Event()
    inference_exited = Event()

    def inference(stop: Event) -> None:
        inference_started.set()
        if not stop.wait(timeout=3):
            raise TimeoutError("disconnect was not observed")
        inference_exited.set()
        raise InferenceCancelled

    @app.post("/infer")
    async def endpoint(request: Request) -> Response:
        async for _chunk in request.stream():
            pass
        if not gate.acquire(blocking=False):
            return Response(status_code=503)
        try:
            await run_inference(request, inference)
            return Response(status_code=200)
        except InferenceCancelled:
            return Response(status_code=503)
        finally:
            gate.release()

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(
        app, log_level="critical", lifespan="off", access_log=False,
    ))
    thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 3
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)

    client = socket.create_connection(("127.0.0.1", port), timeout=2)
    try:
        body = b"complete upload"
        client.sendall(
            b"POST /infer HTTP/1.1\r\nHost: fixture\r\nContent-Length: "
            + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body
        )
        assert inference_started.wait(timeout=2)
    finally:
        client.close()

    try:
        assert inference_exited.wait(timeout=2)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if gate.acquire(blocking=False):
                gate.release()
                break
            time.sleep(0.01)
        else:
            raise AssertionError("inference slot did not reopen")
        assert "model_client_disconnect_detected elapsed_seconds=" in caplog.text
        assert "model_inference_exit elapsed_seconds=" in caplog.text
        assert "cancellation_requested=true" in caplog.text
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        listener.close()
        assert not thread.is_alive()
