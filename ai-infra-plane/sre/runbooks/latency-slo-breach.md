# Runbook: latency SLO breach

## Detect

- Alert `ModelServingLatencySLOBreach`
- p95 `serving_ttft_seconds` above 0.75 for 10 minutes
- Error-budget slow-burn or fast-burn alerts

## Immediate actions

1. Check `serving_active_requests` and `serving_queue_depth` for saturation.
2. Confirm HPA/KEDA desired replicas versus ready replicas.
3. If a canary is in progress, pause or abort it.
4. If the vLLM backend is slow, allow CPU degradation only in non-prod; in prod, fail over to the secondary replica.

## Recover

1. Scale the CPU node group or serving replicas within the environment max.
2. Reduce `max_tokens` at the gateway for non-critical traffic if the queue is full.
3. After recovery, confirm p95 TTFT is back under 750ms for 15 minutes.
4. File the SLO miss against the monthly error budget. Do not invent latency numbers; use Prometheus query output only.
