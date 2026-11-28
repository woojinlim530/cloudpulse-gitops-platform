"""CloudPulse Gateway API — Production-instrumented job ingestion & SLO telemetry service."""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol


class JsonLogFormatter(logging.Formatter):
    """Structured JSON formatter compatible with Loki / Datadog / CloudWatch Logs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": os.getenv("SERVICE_NAME", "cloudpulse-gateway"),
            "env": os.getenv("APP_ENV", "dev"),
            "logger": record.name,
            "message": record.getMessage(),
        }
        if hasattr(record, "extra_fields") and isinstance(record.extra_fields, dict):
            payload.update(record.extra_fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("cloudpulse.gateway")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger


@dataclass
class JobRecord:
    job_id: str
    job_type: str
    payload: dict[str, Any]
    status: str = "queued"
    attempts: int = 0
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class QueueBackend(Protocol):
    def enqueue(self, job: JobRecord) -> None: ...
    def get_job(self, job_id: str) -> JobRecord | None: ...
    def queue_depth(self) -> int: ...
    def ping(self) -> bool: ...


class InMemoryQueueBackend:
    """Thread-safe fallback queue backend for local unit tests and standalone mode."""

    def __init__(self) -> None:
        self._jobs: dict[str, JobRecord] = {}
        self._queue: list[str] = []

    def enqueue(self, job: JobRecord) -> None:
        self._jobs[job.job_id] = job
        self._queue.append(job.job_id)

    def get_job(self, job_id: str) -> JobRecord | None:
        return self._jobs.get(job_id)

    def queue_depth(self) -> int:
        return len(self._queue)

    def ping(self) -> bool:
        return True


class RedisQueueBackend:
    """Redis-backed queue using LPUSH + JSON state keys for horizontal worker scaling."""

    def __init__(self, redis_url: str, queue_key: str = "cloudpulse:jobs:queue") -> None:
        import redis  # type: ignore[import-untyped]

        self._client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2)
        self._queue_key = queue_key

    def enqueue(self, job: JobRecord) -> None:
        pipe = self._client.pipeline()
        pipe.set(f"cloudpulse:job:{job.job_id}", json.dumps(job.to_dict()), ex=86400)
        pipe.lpush(self._queue_key, job.job_id)
        pipe.execute()

    def get_job(self, job_id: str) -> JobRecord | None:
        raw = self._client.get(f"cloudpulse:job:{job_id}")
        if not raw:
            return None
        return JobRecord(**json.loads(raw))

    def queue_depth(self) -> int:
        return int(self._client.llen(self._queue_key))

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except Exception:
            return False


class MetricsRegistry:
    """Lightweight Prometheus exposition registry tracking the 4 Golden Signals."""

    LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)

    def __init__(self) -> None:
        self.http_requests_total: dict[tuple[str, str, str], int] = {}
        self.jobs_enqueued_total: dict[str, int] = {}
        self.latency_bucket_counts: dict[tuple[str, float], int] = {}
        self.latency_sum: dict[str, float] = {}
        self.latency_count: dict[str, int] = {}
        self.inflight_requests: int = 0
        self.start_time = time.time()

    def observe_request(self, method: str, path: str, status_code: int, duration_seconds: float) -> None:
        key = (method, path, str(status_code))
        self.http_requests_total[key] = self.http_requests_total.get(key, 0) + 1
        self.latency_sum[path] = self.latency_sum.get(path, 0.0) + duration_seconds
        self.latency_count[path] = self.latency_count.get(path, 0) + 1
        for bound in self.LATENCY_BUCKETS:
            if duration_seconds <= bound:
                bkey = (path, bound)
                self.latency_bucket_counts[bkey] = self.latency_bucket_counts.get(bkey, 0) + 1

    def inc_job(self, job_type: str) -> None:
        self.jobs_enqueued_total[job_type] = self.jobs_enqueued_total.get(job_type, 0) + 1

    def render_prometheus(self, queue_depth: int, ready: bool) -> str:
        lines: list[str] = [
            "# HELP cloudpulse_http_requests_total Total HTTP requests handled by gateway",
            "# TYPE cloudpulse_http_requests_total counter",
        ]
        for (method, path, status), count in sorted(self.http_requests_total.items()):
            lines.append(
                f'cloudpulse_http_requests_total{{method="{method}",path="{path}",status="{status}"}} {count}'
            )

        lines.extend([
            "# HELP cloudpulse_http_request_duration_seconds HTTP request latency histogram",
            "# TYPE cloudpulse_http_request_duration_seconds histogram",
        ])
        for path, total_count in sorted(self.latency_count.items()):
            for bound in self.LATENCY_BUCKETS:
                cnt = self.latency_bucket_counts.get((path, bound), 0)
                lines.append(f'cloudpulse_http_request_duration_seconds_bucket{{path="{path}",le="{bound}"}} {cnt}')
            lines.append(f'cloudpulse_http_request_duration_seconds_bucket{{path="{path}",le="+Inf"}} {total_count}')
            lines.append(f'cloudpulse_http_request_duration_seconds_sum{{path="{path}"}} {self.latency_sum.get(path, 0.0):.6f}')
            lines.append(f'cloudpulse_http_request_duration_seconds_count{{path="{path}"}} {total_count}')

        lines.extend([
            "# HELP cloudpulse_jobs_enqueued_total Total jobs accepted by gateway",
            "# TYPE cloudpulse_jobs_enqueued_total counter",
        ])
        for job_type, count in sorted(self.jobs_enqueued_total.items()):
            lines.append(f'cloudpulse_jobs_enqueued_total{{job_type="{job_type}"}} {count}')

        lines.extend([
            "# HELP cloudpulse_queue_depth Current number of jobs waiting in queue",
            "# TYPE cloudpulse_queue_depth gauge",
            f"cloudpulse_queue_depth {queue_depth}",
            "# HELP cloudpulse_inflight_requests Current in-flight HTTP requests",
            "# TYPE cloudpulse_inflight_requests gauge",
            f"cloudpulse_inflight_requests {self.inflight_requests}",
            "# HELP cloudpulse_gateway_ready Readiness state (1=ready, 0=draining/unhealthy)",
            "# TYPE cloudpulse_gateway_ready gauge",
            f"cloudpulse_gateway_ready {1 if ready else 0}",
            "# HELP cloudpulse_uptime_seconds Process uptime in seconds",
            "# TYPE cloudpulse_uptime_seconds gauge",
            f"cloudpulse_uptime_seconds {max(0.0, time.time() - self.start_time):.2f}",
        ])
        return "\n".join(lines) + "\n"


class GatewayService:
    """Core business service decoupled from HTTP transport for deterministic testing."""

    ALLOWED_JOB_TYPES = frozenset({"invoice_render", "webhook_dispatch", "metrics_rollup", "audit_export"})

    def __init__(self, queue: QueueBackend | None = None) -> None:
        self.queue: QueueBackend = queue or InMemoryQueueBackend()
        self.metrics = MetricsRegistry()
        self.logger = configure_logging(os.getenv("LOG_LEVEL", "INFO"))
        self.is_draining = False
        self.version = os.getenv("APP_VERSION", "1.0.0")

    def healthz(self) -> tuple[int, dict[str, Any]]:
        return 200, {"status": "alive", "version": self.version}

    def readyz(self) -> tuple[int, dict[str, Any]]:
        if self.is_draining:
            return 503, {"status": "draining", "queue_connected": False}
        ok = self.queue.ping()
        return (200 if ok else 503), {"status": "ready" if ok else "degraded", "queue_connected": ok}

    def create_job(self, job_type: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if job_type not in self.ALLOWED_JOB_TYPES:
            return 400, {"error": f"Unsupported job_type '{job_type}'", "allowed": sorted(self.ALLOWED_JOB_TYPES)}
        if not isinstance(payload, dict):
            return 400, {"error": "payload must be a JSON object"}
        job = JobRecord(job_id=f"job_{uuid.uuid4().hex[:12]}", job_type=job_type, payload=payload)
        self.queue.enqueue(job)
        self.metrics.inc_job(job_type)
        self.logger.info("Job enqueued", extra={"extra_fields": {"job_id": job.job_id, "job_type": job_type}})
        return 202, job.to_dict()

    def get_job(self, job_id: str) -> tuple[int, dict[str, Any]]:
        job = self.queue.get_job(job_id)
        if not job:
            return 404, {"error": "job not found", "job_id": job_id}
        return 200, job.to_dict()

    def render_metrics(self) -> str:
        ready = (not self.is_draining) and self.queue.ping()
        depth = self.queue.queue_depth() if ready else -1
        return self.metrics.render_prometheus(queue_depth=depth, ready=ready)


def build_queue_from_env() -> QueueBackend:
    redis_url = os.getenv("REDIS_URL")
    if redis_url:
        return RedisQueueBackend(redis_url)
    return InMemoryQueueBackend()


def create_fastapi_app(service: GatewayService | None = None):
    """Build FastAPI ASGI app with request latency middleware, SLO endpoints & chaos probes."""
    from fastapi import FastAPI, Request, Response
    from fastapi.responses import JSONResponse, PlainTextResponse

    svc = service or GatewayService(build_queue_from_env())
    app = FastAPI(title="CloudPulse Gateway API", version=svc.version)

    def _handle_sigterm(*_: Any) -> None:
        svc.is_draining = True
        svc.logger.warning("SIGTERM received; marking readiness probe unhealthy for graceful drain")

    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except ValueError:
        pass

    @app.middleware("http")
    async def observe_golden_signals(request: Request, call_next):
        start = time.perf_counter()
        svc.metrics.inflight_requests += 1
        status_code = 500
        try:
            response: Response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            svc.metrics.inflight_requests = max(0, svc.metrics.inflight_requests - 1)
            elapsed = time.perf_counter() - start
            svc.metrics.observe_request(request.method, request.url.path, status_code, elapsed)

    @app.get("/healthz")
    def healthz():
        code, body = svc.healthz()
        return JSONResponse(status_code=code, content=body)

    @app.get("/readyz")
    def readyz():
        code, body = svc.readyz()
        return JSONResponse(status_code=code, content=body)

    @app.get("/metrics")
    def metrics():
        return PlainTextResponse(svc.render_metrics(), media_type="text/plain; version=0.0.4")

    @app.post("/api/v1/jobs")
    async def create_job(request: Request):
        body = await request.json()
        code, resp = svc.create_job(str(body.get("job_type", "")), body.get("payload", {}))
        return JSONResponse(status_code=code, content=resp)

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(job_id: str):
        code, resp = svc.get_job(job_id)
        return JSONResponse(status_code=code, content=resp)

    @app.post("/api/v1/chaos/latency")
    def chaos_latency(ms: int = 350):
        """Controlled fault-injection endpoint for SRE latency SLO burn-rate drills."""
        bounded_ms = max(0, min(ms, 3000))
        time.sleep(bounded_ms / 1000.0)
        return {"injected_latency_ms": bounded_ms}

    @app.post("/api/v1/chaos/error")
    def chaos_error():
        """Controlled 500 fault-injection endpoint for Alertmanager error-budget drills."""
        return JSONResponse(status_code=500, content={"error": "simulated_internal_failure"})

    return app


if __name__ == "__main__":
    import uvicorn  # type: ignore[import-untyped]

    uvicorn.run(
        create_fastapi_app(),
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080")),
        log_config=None,
    )
