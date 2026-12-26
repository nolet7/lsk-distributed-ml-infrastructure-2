"""OpenTelemetry tracing across gateway, guardrails, agent, MCP, and providers."""

from __future__ import annotations

import os
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

MAX_RECORDED_SPANS = 1000
_SPANS: deque[dict[str, Any]] = deque(maxlen=MAX_RECORDED_SPANS)
_INMEMORY_ADDED = False
_OTLP_ENDPOINTS: set[str] = set()
_OTLP_EXPORT_COUNT = 0


class InMemorySpanExporter(SpanExporter):
    def export(self, spans):  # type: ignore[no-untyped-def]
        for span in spans:
            _SPANS.append(
                {
                    "name": span.name,
                    "trace_id": format(span.context.trace_id, "032x"),
                    "span_id": format(span.context.span_id, "016x"),
                    "attributes": dict(span.attributes or {}),
                }
            )
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


class CountingExporter(SpanExporter):
    """Wraps another exporter and counts successful exports for tests."""

    def __init__(self, inner: SpanExporter) -> None:
        self.inner = inner

    def export(self, spans):  # type: ignore[no-untyped-def]
        global _OTLP_EXPORT_COUNT
        result = self.inner.export(spans)
        if result == SpanExportResult.SUCCESS:
            _OTLP_EXPORT_COUNT += len(list(spans))
        return result

    def shutdown(self) -> None:
        self.inner.shutdown()


def _provider(service_name: str) -> TracerProvider:
    current = trace.get_tracer_provider()
    if isinstance(current, TracerProvider):
        return current
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    trace.set_tracer_provider(provider)
    created = trace.get_tracer_provider()
    if isinstance(created, TracerProvider):
        return created
    return provider


def setup_tracing(service_name: str = "genai-control-plane") -> None:
    global _INMEMORY_ADDED
    provider = _provider(service_name)
    if not _INMEMORY_ADDED:
        provider.add_span_processor(SimpleSpanProcessor(InMemorySpanExporter()))
        _INMEMORY_ADDED = True
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if endpoint and endpoint not in _OTLP_ENDPOINTS:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = CountingExporter(OTLPSpanExporter())
        provider.add_span_processor(BatchSpanProcessor(exporter))
        _OTLP_ENDPOINTS.add(endpoint)


def tracer() -> trace.Tracer:
    return trace.get_tracer("genai-control-plane")


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[trace.Span]:
    with tracer().start_as_current_span(name) as current:
        for key, value in attributes.items():
            if value is not None:
                current.set_attribute(key, value)
        yield current


def recorded_spans() -> list[dict[str, Any]]:
    return list(_SPANS)


def reset_spans() -> None:
    _SPANS.clear()


def otlp_export_count() -> int:
    return _OTLP_EXPORT_COUNT


def force_flush(timeout_millis: int = 5000) -> None:
    provider = trace.get_tracer_provider()
    flush = getattr(provider, "force_flush", None)
    if callable(flush):
        flush(timeout_millis)
