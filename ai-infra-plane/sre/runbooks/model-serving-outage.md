# Runbook: model serving outage

## Detect

- `GET /readyz` returns 503 on the primary replica
- Alert `ModelServingDown` or `ModelServingHighErrorRate`
- Architecture 1 LLM Gateway reports vLLM provider errors and should fail over to this plane's secondary replica

## Immediate actions

1. Confirm primary `/healthz` and `/readyz`.
2. If primary is not ready, shift traffic to the secondary replica Service.
3. Check `serving_errors_total`, `serving_active_requests`, and queue depth.
4. If the vLLM adapter is degraded, confirm `X-Serving-Degraded: cpu` and keep CPU fallback enabled for non-prod.
5. Page the serving owner if both replicas fail readiness for more than five minutes.

## Recover

1. Drain the failed replica (`AIP_DRAIN=true`) before restart.
2. Roll back the last canary if the outage started during a rollout.
3. Verify `/v1/chat/completions` and SSE streaming from the Architecture 1 gateway path.
4. Record the incident start and resolve timestamps for DORA MTTR.

## Do not

- Do not run `terraform apply` as an incident shortcut.
- Do not disable NetworkPolicy to restore traffic.
