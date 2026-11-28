# CloudPulse SRE Incident Runbook

Standard operating procedures referenced directly from Prometheus Alertmanager annotations (`observability/prometheus/alerts.yml`).

---

## 1. High Error Budget Burn (`GatewayErrorBudgetBurnCritical`)

**Trigger:** 5xx error ratio exceeds `1.44%` (`14.4x` burn rate on a `99.9%` 30-day availability SLO) across both `5m` and `1h` windows.

### Triage Steps
1. Check recent ArgoCD syncs and deployment revisions:
   ```bash
   argocd app history cloudpulse-prod
   kubectl -n cloudpulse-prod rollout history deployment/cloudpulse-gateway
   ```
2. Inspect structured JSON error logs:
   ```bash
   kubectl -n cloudpulse-prod logs -l app.kubernetes.io/name=cloudpulse-gateway --since=15m | jq 'select(.level=="ERROR" or .level=="WARNING")'
   ```
3. Verify Redis connectivity and readiness probe status:
   ```bash
   kubectl -n cloudpulse-prod get pods -o wide
   kubectl -n cloudpulse-prod describe pod -l app.kubernetes.io/name=cloudpulse-gateway
   ```

### Immediate Mitigation (Rollback)
If correlated with a recent rollout, revert via GitOps (preferred) or emergency Helm rollback:
```bash
git revert <bad-commit-sha> && git push origin main
# Emergency cluster-level rollback while GitOps reconciles:
kubectl -n cloudpulse-prod rollout undo deployment/cloudpulse-gateway
```

---

## 2. Latency Spike (`GatewayHighLatencyP95`)

**Trigger:** `p95` HTTP latency exceeds `250ms` for `5m`.

1. Verify HPA scaling state and pod CPU throttling:
   ```bash
   kubectl -n cloudpulse-prod get hpa cloudpulse-gateway
   kubectl -n cloudpulse-prod top pods
   ```
2. Check if chaos drill endpoint (`/api/v1/chaos/latency`) is active or Redis latency is elevated.
3. Scale minimum replicas temporarily if traffic surge exceeds HPA ramp rate.

---

## 3. Queue Backlog & Dead-Letter Queue Growth (`QueueDepthSaturation` / `WorkerDeadLetterQueueGrowth`)

1. Inspect worker pods and DLQ count via Prometheus metric `cloudpulse_worker_jobs_dlq_total`.
2. Inspect failed job payloads in Redis `cloudpulse:jobs:dlq` (`LRANGE cloudpulse:jobs:dlq 0 10`).
3. Confirm worker pods are not stuck in `CrashLoopBackOff` and scale `worker.replicaCount` in `deploy/helm/cloudpulse/values-prod.yaml`.
