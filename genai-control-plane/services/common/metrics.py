"""Prometheus metrics for the control plane."""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

REGISTRY = CollectorRegistry()

REQUESTS = Counter(
    "genai_requests_total",
    "Chat completion requests",
    ["status", "model", "business_unit"],
    registry=REGISTRY,
)
LATENCY = Histogram(
    "genai_request_latency_seconds",
    "End-to-end request latency",
    ["route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)
TTFT = Histogram(
    "genai_ttft_seconds",
    "Time to first streamed token",
    ["model"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2),
    registry=REGISTRY,
)
FALLBACKS = Counter(
    "genai_fallback_total",
    "Provider failovers",
    ["from_provider", "to_provider"],
    registry=REGISTRY,
)
CACHE_HITS = Counter(
    "genai_cache_hits_total",
    "Cache hits",
    ["kind"],
    registry=REGISTRY,
)
CACHE_MISSES = Counter(
    "genai_cache_misses_total",
    "Cache misses",
    registry=REGISTRY,
)
TOKENS = Counter(
    "genai_tokens_total",
    "Token usage",
    ["business_unit", "direction"],
    registry=REGISTRY,
)
COST = Counter(
    "genai_cost_usd_total",
    "Attributed spend in USD",
    ["business_unit"],
    registry=REGISTRY,
)
GUARDRAIL_BLOCKS = Counter(
    "genai_guardrail_blocks_total",
    "Guardrail blocks",
    ["reason"],
    registry=REGISTRY,
)
GUARDRAIL_REDACTIONS = Counter(
    "genai_guardrail_redactions_total",
    "PII redaction events",
    ["entity"],
    registry=REGISTRY,
)
MCP_CALLS = Counter(
    "genai_mcp_tool_calls_total",
    "MCP tool calls",
    ["tool", "status"],
    registry=REGISTRY,
)
CACHE_HIT_RATIO = Gauge(
    "genai_cache_hit_ratio",
    "Cache hit ratio since process start",
    registry=REGISTRY,
)

_cache_hits = 0
_cache_lookups = 0


def observe_cache(hit: bool, kind: str | None = None) -> None:
    global _cache_hits, _cache_lookups
    _cache_lookups += 1
    if hit:
        _cache_hits += 1
        CACHE_HITS.labels(kind=kind or "exact").inc()
    else:
        CACHE_MISSES.inc()
    CACHE_HIT_RATIO.set(_cache_hits / _cache_lookups if _cache_lookups else 0.0)


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
