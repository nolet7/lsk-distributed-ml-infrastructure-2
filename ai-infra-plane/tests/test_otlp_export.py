import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor


class _Handler(BaseHTTPRequestHandler):
    received: list[bytes] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        _Handler.received.append(self.rfile.read(length))
        self.send_response(200)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A003
        return


def test_serving_otlp_exporter_posts_spans(monkeypatch) -> None:
    _Handler.received = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    provider = None
    try:
        port = server.server_address[1]
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{port}")
        provider = TracerProvider(resource=Resource.create({"service.name": "otlp-serving-test"}))
        provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter()))
        tracer = provider.get_tracer("otlp-serving-test")
        with tracer.start_as_current_span("otlp.probe"):
            pass
        provider.force_flush()
        assert _Handler.received
    finally:
        if provider is not None:
            provider.shutdown()
        server.shutdown()
        thread.join(timeout=2)


def test_setup_tracing_enables_otlp_when_endpoint_set(monkeypatch) -> None:
    from opentelemetry.sdk.trace.export import SpanExportResult
    from services.model_serving.telemetry import force_flush, setup_tracing, span

    exported: list[int] = []

    class FakeExporter:
        def export(self, spans):  # type: ignore[no-untyped-def]
            exported.append(len(list(spans)))
            return SpanExportResult.SUCCESS

        def shutdown(self) -> None:
            return None

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otlp.test:4318")
    monkeypatch.setattr(
        "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter",
        lambda *args, **kwargs: FakeExporter(),
    )
    setup_tracing()
    with span("otlp.wired"):
        pass
    force_flush()
    assert exported

