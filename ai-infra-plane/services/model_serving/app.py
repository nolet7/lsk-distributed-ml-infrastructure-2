"""Async FastAPI OpenAI-compatible inference service."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from services.model_serving.config import Settings, get_settings
from services.model_serving.engines.base import EngineError
from services.model_serving.engines.router import build_engine
from services.model_serving.metrics import ServingMetrics
from services.model_serving.queue import QueueFullError, QueueTimeoutError, RequestGate
from services.model_serving.schemas import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ModelCard,
    Usage,
)
from services.model_serving.telemetry import recorded_spans, setup_tracing, span


def _messages_as_dicts(request: ChatCompletionRequest) -> list[dict[str, Any]]:
    return [message.model_dump(exclude_none=True) for message in request.messages]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_tracing(settings.app_name)
    engine = build_engine(settings)
    metrics = ServingMetrics()
    gate = RequestGate(settings.max_concurrent, settings.max_queue, settings.queue_timeout_s)
    app = FastAPI(title=settings.app_name, version="1.0.0")
    FastAPIInstrumentor.instrument_app(app)
    app.state.settings = settings
    app.state.engine = engine
    app.state.metrics = metrics
    app.state.gate = gate

    def _authorize(authorization: str | None) -> None:
        if not settings.require_auth and not authorization:
            return
        expected = f"Bearer {settings.api_key}"
        if authorization != expected:
            metrics.errors_total.labels(reason="unauthorized", replica_id=settings.replica_id).inc()
            raise HTTPException(status_code=401, detail="invalid or missing bearer token")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name, "replica_id": settings.replica_id}

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        if settings.drain or settings.inject_fault:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "replica_id": settings.replica_id,
                    "reason": "drain" if settings.drain else "injected_fault",
                },
            )
        ready = await engine.ready()
        if not ready:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "replica_id": settings.replica_id},
            )
        return JSONResponse(
            status_code=200,
            content={
                "status": "ready",
                "replica_id": settings.replica_id,
                "engine": getattr(engine, "name", settings.engine),
            },
        )

    @app.get("/metrics")
    async def metrics_endpoint() -> Response:
        metrics.queue_depth.labels(replica_id=settings.replica_id).set(gate.waiting)
        return Response(content=metrics.render(), media_type="text/plain; version=0.0.4")

    @app.get("/v1/traces")
    async def traces() -> dict[str, Any]:
        return {"spans": recorded_spans()[-100:]}

    @app.get("/v1/models")
    async def list_models(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _authorize(authorization)
        card = ModelCard(id=settings.model_id, owned_by=settings.owned_by)
        return {"object": "list", "data": [card.model_dump()]}

    async def _stream_completion(
        request: ChatCompletionRequest,
        completion_id: str,
        created: int,
    ) -> AsyncIterator[bytes]:
        started = time.perf_counter()
        first_token_at: float | None = None
        completion_tokens = 0
        engine_name = getattr(engine, "name", settings.engine)
        stream_span = span(
            "serving.stream",
            replica_id=settings.replica_id,
            engine=engine_name,
            model=request.model or settings.model_id,
        )
        stream_span.__enter__()
        try:
            async for token in engine.stream(
                model=request.model or settings.model_id,
                messages=_messages_as_dicts(request),
                temperature=request.temperature,
                max_tokens=request.max_tokens,
            ):
                if first_token_at is None:
                    first_token_at = time.perf_counter()
                    metrics.ttft_seconds.labels(
                        replica_id=settings.replica_id, engine=engine_name
                    ).observe(first_token_at - started)
                completion_tokens += 1
                chunk = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": request.model or settings.model_id,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": token},
                            "finish_reason": None,
                        }
                    ],
                    "replica_id": settings.replica_id,
                }
                yield f"data: {json.dumps(chunk)}\n\n".encode()
            final = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": request.model or settings.model_id,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "replica_id": settings.replica_id,
            }
            yield f"data: {json.dumps(final)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            elapsed = max(time.perf_counter() - started, 1e-6)
            metrics.tokens_per_second.labels(
                replica_id=settings.replica_id, engine=engine_name
            ).observe(completion_tokens / elapsed)
            metrics.latency_seconds.labels(
                replica_id=settings.replica_id, engine=engine_name
            ).observe(elapsed)
            metrics.requests_total.labels(
                status="ok", replica_id=settings.replica_id, engine=engine_name
            ).inc()
        except Exception:
            metrics.errors_total.labels(reason="stream_error", replica_id=settings.replica_id).inc()
            metrics.requests_total.labels(
                status="error", replica_id=settings.replica_id, engine=engine_name
            ).inc()
            raise
        finally:
            metrics.active_requests.labels(replica_id=settings.replica_id).dec()
            stream_span.__exit__(None, None, None)

    @app.post("/v1/chat/completions")
    async def chat_completions(
        payload: ChatCompletionRequest,
        authorization: str | None = Header(default=None),
    ) -> Any:
        _authorize(authorization)
        if settings.inject_fault:
            metrics.errors_total.labels(
                reason="injected_fault", replica_id=settings.replica_id
            ).inc()
            raise HTTPException(status_code=503, detail="replica unavailable")
        engine_name = getattr(engine, "name", settings.engine)
        try:
            await gate.acquire_slot()
        except QueueFullError as exc:
            metrics.errors_total.labels(reason="queue_full", replica_id=settings.replica_id).inc()
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except QueueTimeoutError as exc:
            metrics.errors_total.labels(
                reason="queue_timeout", replica_id=settings.replica_id
            ).inc()
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        metrics.active_requests.labels(replica_id=settings.replica_id).inc()
        metrics.queue_depth.labels(replica_id=settings.replica_id).set(gate.waiting)
        if payload.stream:
            completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
            created = int(time.time())

            async def _guarded_stream() -> AsyncIterator[bytes]:
                try:
                    async for chunk in _stream_completion(payload, completion_id, created):
                        yield chunk
                finally:
                    gate.release_slot()

            return StreamingResponse(_guarded_stream(), media_type="text/event-stream")

        started = time.perf_counter()
        try:
            try:
                with span(
                    "serving.complete",
                    replica_id=settings.replica_id,
                    engine=engine_name,
                    model=payload.model or settings.model_id,
                ):
                    result = await engine.generate(
                        model=payload.model or settings.model_id,
                        messages=_messages_as_dicts(payload),
                        temperature=payload.temperature,
                        max_tokens=payload.max_tokens,
                    )
            except EngineError as exc:
                metrics.errors_total.labels(
                    reason="engine_error", replica_id=settings.replica_id
                ).inc()
                metrics.requests_total.labels(
                    status="error", replica_id=settings.replica_id, engine=engine_name
                ).inc()
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            elapsed = max(time.perf_counter() - started, 1e-6)
            metrics.ttft_seconds.labels(
                replica_id=settings.replica_id, engine=result.engine
            ).observe(elapsed)
            metrics.tokens_per_second.labels(
                replica_id=settings.replica_id, engine=result.engine
            ).observe(result.completion_tokens / elapsed)
            metrics.latency_seconds.labels(
                replica_id=settings.replica_id, engine=result.engine
            ).observe(elapsed)
            metrics.requests_total.labels(
                status="ok", replica_id=settings.replica_id, engine=result.engine
            ).inc()
            body = ChatCompletionResponse(
                id=f"chatcmpl-{uuid.uuid4().hex[:12]}",
                created=int(time.time()),
                model=payload.model or settings.model_id,
                choices=[
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": result.content},
                        "finish_reason": result.finish_reason,
                    }
                ],
                usage=Usage(
                    prompt_tokens=result.prompt_tokens,
                    completion_tokens=result.completion_tokens,
                    total_tokens=result.prompt_tokens + result.completion_tokens,
                ),
                replica_id=settings.replica_id,
                degraded=result.degraded,
                engine=result.engine,
            )
            headers = {}
            if result.degraded:
                headers["X-Serving-Degraded"] = "cpu"
            return JSONResponse(content=body.model_dump(), headers=headers)
        finally:
            metrics.active_requests.labels(replica_id=settings.replica_id).dec()
            gate.release_slot()

    return app


app = create_app()
