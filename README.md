# ☁️ CloudPulse — Production GitOps, IaC & SRE Observability Platform

[![CI Pipeline](https://github.com/woojinlim530/cloudpulse-gitops-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/woojinlim530/cloudpulse-gitops-platform/actions/workflows/ci.yml)
[![Terraform](https://img.shields.io/badge/Terraform-1.9%2B-7B42BC?logo=terraform&logoColor=white)](infra/terraform)
[![Kubernetes](https://img.shields.io/badge/Kubernetes-EKS%201.31-326CE5?logo=kubernetes&logoColor=white)](deploy/helm/cloudpulse)
[![ArgoCD](https://img.shields.io/badge/GitOps-ArgoCD-EF7B4D?logo=argo&logoColor=white)](deploy/argocd)
[![Prometheus](https://img.shields.io/badge/Observability-Prometheus%20%2B%20Grafana-E6522C?logo=prometheus&logoColor=white)](observability)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An end-to-end **DevOps & Platform Engineering** reference platform demonstrating production cloud infrastructure (**AWS EKS + Terraform**), **GitOps continuous delivery (Helm + ArgoCD)**, **container & Kubernetes security hardening**, **multi-window SLO burn-rate alerting (Prometheus + Alertmanager + Grafana)**, **automated DevSecOps CI/CD (GitHub Actions + Trivy)**, and **SRE chaos/load drills (k6)**.

---

## 🏗️ Architecture

```mermaid
flowchart LR
    Code[Push / Release Tag] --> GHA[GitHub Actions CI/CD\nUnit Tests • Ruff • Trivy • Helm • Terraform]
    GHA --> GHCR[(GHCR Registry)]
    GHA --> Argo[ArgoCD ApplicationSet\nAuto-Sync • Prune • Self-Heal]

    subgraph EKS["AWS EKS 1.31 Cluster (Provisioned via Modular Terraform)"]
        Argo --> GW[Gateway API\nHPA • PDB • SIGTERM Drain]
        Argo --> WK[Async Worker\nExponential Backoff • DLQ]
        GW --> Redis[(Redis Queue)]
        WK --> Redis
    end

    GW -. "/metrics" .-> Prom[Prometheus\nSLO Burn-Rate Alerts]
    WK -. "/metrics" .-> Prom
    Prom --> AM[Alertmanager]
    Prom --> Graf[Grafana\n4 Golden Signals]
```

> Deep-dive architecture decisions & security controls: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

---

## ✨ Platform Highlights

- **Instrumented Microservices (`services/`)**
  - **`gateway-api`**: FastAPI HTTP gateway with `/healthz`, `/readyz` (auto-drains to `503` on `SIGTERM`), `/metrics` (Prometheus histograms & counters), structured JSON logs, and controlled fault-injection endpoints (`/api/v1/chaos/latency`, `/api/v1/chaos/error`) for live SRE drills.
  - **`worker`**: Asynchronous Redis queue consumer with bounded exponential-backoff retries, Dead-Letter Queue (`DLQ`) routing, graceful `SIGTERM` job drain, and dedicated `:9091/metrics` exporter.
- **Modular AWS Terraform IaC (`infra/terraform/`)**
  - Reusable `modules/vpc` (3-AZ public/private subnets + EKS discovery tags), `modules/eks` (EKS 1.31, KMS envelope encryption for Secrets, IMDSv2-enforced launch templates, full control-plane audit logs), and `modules/iam-irsa` (least-privilege OIDC workload identity).
  - Separate `environments/dev` (cost-optimized single-NAT + Spot nodes) and `environments/prod` (3-AZ HA NAT + On-Demand nodes + private API endpoint).
- **Hardened Kubernetes + Helm + ArgoCD GitOps (`deploy/`)**
  - Multi-stage non-root (`UID 10001`) Dockerfiles with `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, and `RuntimeDefault` seccomp profile.
  - Zero-downtime rolling updates (`maxUnavailable: 0`), `HorizontalPodAutoscaler` (`autoscaling/v2` with scale-down stabilization), `PodDisruptionBudget`, `topologySpreadConstraints`, and zero-trust `NetworkPolicy`.
  - ArgoCD `AppProject` + `ApplicationSet` managing `dev` and `prod` declaratively with `prune: true` and `selfHeal: true`.
- **SRE Observability & SLO Enforcement (`observability/`, `loadtest/`, `docs/RUNBOOK.md`)**
  - Multi-window **Error-Budget Burn-Rate Alerts** (`99.9%` availability SLO, `14.4x` critical page), `p95 > 250ms` latency alert, queue saturation & DLQ alerts.
  - Auto-provisioned Grafana **4 Golden Signals** dashboard (`cloudpulse-slo.json`).
  - `k6` load test (`loadtest/k6-slo-test.js`) gating `p(95) < 250ms` and `error_rate < 0.5%`, paired with actionable incident runbooks in [`docs/RUNBOOK.md`](docs/RUNBOOK.md).
- **Automated DevSecOps Pipelines (`.github/workflows/`)**
  - `ci.yml`: Ruff lint, Python unit tests, multi-stage Docker build + **Trivy** CVE scan, Helm lint & template validation (`dev` + `prod`), Terraform `fmt -check` & `validate`, and observability YAML/JSON validation.
  - `cd-gitops.yml`: Tag-triggered immutable container publishing to GitHub Container Registry (`GHCR`).

---

## 🚀 Quick Start (Local Full Stack)

```bash
# 1. Run unit tests (Gateway API + Async Worker)
make test

# 2. Boot the complete local stack (Gateway + Worker + Redis + Prometheus + Alertmanager + Grafana)
make up

# 3. Verify health, submit a job, and inspect Prometheus metrics
curl http://localhost:8080/healthz
curl -X POST http://localhost:8080/api/v1/jobs \
  -H "Content-Type: application/json" \
  -d '{"job_type":"invoice_render","payload":{"invoice_id":"INV-1001"}}'
curl http://localhost:8080/metrics
```

| Local Service | URL | Credentials |
| :--- | :--- | :--- |
| Gateway API | http://localhost:8080/docs | — |
| Worker Metrics | http://localhost:9091/metrics | — |
| Prometheus | http://localhost:9090 | — |
| Alertmanager | http://localhost:9093 | — |
| Grafana (SLO Dashboard) | http://localhost:3000 | `admin` / `cloudpulse-local` |

---

## 📁 Repository Layout

```text
cloudpulse-gitops-platform/
├── .github/workflows/
│   ├── ci.yml                     # Lint, unit tests, Trivy CVE scan, Helm lint, Terraform validate
│   └── cd-gitops.yml              # Release tag -> GHCR immutable image publishing
├── services/
│   ├── gateway-api/               # FastAPI service, Prometheus metrics, Dockerfile, unit tests
│   └── worker/                    # Async Redis worker, retry/backoff + DLQ, Dockerfile, unit tests
├── infra/terraform/
│   ├── modules/{vpc,eks,iam-irsa} # Reusable AWS IaC modules
│   └── environments/{dev,prod}    # Isolated dev (Spot/1-NAT) & prod (HA/3-AZ) stacks
├── deploy/
│   ├── helm/cloudpulse/           # Hardened Helm chart (HPA, PDB, NetworkPolicy, Probes)
│   └── argocd/applicationset.yaml # ArgoCD GitOps multi-env ApplicationSet + AppProject
├── observability/
│   ├── prometheus/                # Scrape config + multi-window SLO burn-rate alert rules
│   ├── alertmanager/              # Severity-based routing + inhibition rules
│   └── grafana/                   # Auto-provisioned Prometheus datasource + SLO dashboard JSON
├── loadtest/k6-slo-test.js        # k6 load test asserting p95 < 250ms & error rate < 0.5%
├── docs/{ARCHITECTURE,RUNBOOK}.md # Architecture diagram & SRE incident response playbooks
├── docker-compose.yml             # One-command full local stack
└── Makefile                       # Common dev, test, lint, IaC & loadtest targets
```

---

## 📄 License

MIT © 2026 Woojin Lim
