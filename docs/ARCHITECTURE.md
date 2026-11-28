# CloudPulse Platform Architecture

## System Overview

```mermaid
flowchart LR
    Dev[Developer Push / Tag] --> CI[GitHub Actions CI/CD\nTests • Ruff • Trivy • Helm • Terraform]
    CI --> GHCR[GHCR Container Registry]
    CI --> GitRepo[GitOps Repo\ndeploy/helm/cloudpulse]
    GitRepo --> ArgoCD[ArgoCD ApplicationSet\nAuto-Sync & Self-Heal]

    subgraph AWS["AWS VPC (3-AZ Private Subnets via Terraform)"]
        subgraph EKS["Amazon EKS 1.31 (IRSA + KMS Secrets Encryption)"]
            ArgoCD --> GW[Gateway API Pods\nHPA + PDB + Non-Root]
            ArgoCD --> WK[Async Worker Pods\nRetry + Backoff + DLQ]
            GW --> Redis[(Redis Queue)]
            WK --> Redis
            NetPol[Zero-Trust NetworkPolicy] -.enforces.-> GW
            NetPol -.enforces.-> WK
        end
        subgraph Obs["Observability Plane"]
            Prom[Prometheus\nSLO Burn-Rate Rules] --> AM[Alertmanager]
            Prom --> Graf[Grafana\n4 Golden Signals]
            GW -. "/metrics" .-> Prom
            WK -. "/metrics" .-> Prom
        end
    end
```

## Key DevOps & Security Decisions

| Layer | Implementation | Why |
| :--- | :--- | :--- |
| **Infrastructure as Code** | Modular Terraform (`vpc`, `eks`, `iam-irsa`) with `dev` & `prod` isolation | Reproducible multi-AZ AWS infrastructure; single NAT in dev for cost savings, 3-AZ NAT + private EKS endpoint in prod |
| **Workload Identity** | AWS EKS OIDC + IRSA (`modules/iam-irsa`) | Eliminates static IAM access keys inside pods |
| **Container Hardening** | Multi-stage `python:3.12-slim`, UID `10001`, `readOnlyRootFilesystem: true`, `capabilities.drop: ["ALL"]`, `seccompProfile: RuntimeDefault` | Minimizes attack surface and satisfies CIS Kubernetes Benchmark |
| **Zero-Downtime Deploys** | `maxUnavailable: 0`, `PodDisruptionBudget`, `SIGTERM` readiness draining (`/readyz` → 503) | Guarantees zero dropped requests during rolling updates and node drains |
| **Network Isolation** | Kubernetes `NetworkPolicy` default-deny with explicit ingress (Ingress Controller + Monitoring) and egress (DNS + Redis) | Zero-trust pod-to-pod segmentation |
| **SRE Observability** | Multi-window error-budget burn-rate alerts (`14.4x` critical) + Grafana Golden Signals dashboard + k6 SLO load tests | Alerts on user-facing SLO burn rather than noisy raw CPU spikes |
