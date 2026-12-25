# Runbook: canary rollback

## Detect

- Argo Rollouts analysis fails `model-serving-canary-success`
- Alert `CanaryRollbackRecommended`
- Canary error rate above 2 percent or p95 TTFT above 750ms

## Immediate actions

1. Abort the Rollout: `kubectl argo rollouts abort ai-model-serving -n ai-infra-prod`
2. Confirm stable Service still selects the previous ReplicaSet.
3. Keep canary weight at 0 until the analysis metrics recover.
4. Capture Prometheus snapshots for error rate and TTFT.

## Recover

1. Fix the candidate image or config in Git; do not patch prod by hand.
2. Re-run the canary from 10 percent after CI is green.
3. If abort does not restore stable traffic, scale the stable ReplicaSet back to the prod replica count and open an incident.

## Verify

- `/readyz` is 200 on stable pods
- Error rate below 2 percent for 10 minutes
- Architecture 1 gateway completions succeed against the private backend
