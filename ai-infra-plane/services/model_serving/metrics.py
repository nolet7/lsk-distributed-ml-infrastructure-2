"""Prometheus metrics for private model serving."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest


class ServingMetrics:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        self.requests_total = Counter(
            "serving_requests_total",
            "Chat completion requests by status and replica.",
            ["status", "replica_id", "engine"],
            registry=self.registry,
        )
        self.errors_total = Counter(
            "serving_errors_total",
            "Serving errors by reason.",
            ["reason", "replica_id"],
            registry=self.registry,
        )
        self.active_requests = Gauge(
            "serving_active_requests",
            "In-flight chat completion requests.",
            ["replica_id"],
            registry=self.registry,
        )
        self.queue_depth = Gauge(
            "serving_queue_depth",
            "Requests waiting for a concurrency slot.",
            ["replica_id"],
            registry=self.registry,
        )
        self.ttft_seconds = Histogram(
            "serving_ttft_seconds",
            "Time to first token in seconds.",
            ["replica_id", "engine"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
            registry=self.registry,
        )
        self.tokens_per_second = Histogram(
            "serving_tokens_per_second",
            "Completion tokens generated per second.",
            ["replica_id", "engine"],
            buckets=(1, 5, 10, 25, 50, 100, 250, 500, 1000),
            registry=self.registry,
        )
        self.latency_seconds = Histogram(
            "serving_request_latency_seconds",
            "End-to-end chat completion latency.",
            ["replica_id", "engine"],
            buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
            registry=self.registry,
        )
        self.failovers_total = Counter(
            "serving_failovers_total",
            "Primary replica failovers to the secondary replica.",
            ["from_replica", "to_replica"],
            registry=self.registry,
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
