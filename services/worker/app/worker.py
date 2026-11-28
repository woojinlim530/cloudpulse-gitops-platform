"""CloudPulse Async Job Worker — Retry with exponential backoff, DLQ, and graceful SIGTERM drain."""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Event, Thread
from typing import Any, Callable


def _setup_logger() -> logging.Logger:
    logger = logging.getLogger("cloudpulse.worker")
    logger.setLevel(getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO))
    if not logger.handlers:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logger.addHandler(h)
    return logger


@dataclass
class WorkerStats:
    processed_total: int = 0
    failed_total: int = 0
    retried_total: int = 0
    dlq_total: int = 0
    last_heartbeat_epoch: float = 0.0

    def render_prometheus(self) -> str:
        return "\n".join([
            "# HELP cloudpulse_worker_jobs_processed_total Total jobs completed successfully",
            "# TYPE cloudpulse_worker_jobs_processed_total counter",
            f"cloudpulse_worker_jobs_processed_total {self.processed_total}",
            "# HELP cloudpulse_worker_jobs_failed_total Total job execution failures",
            "# TYPE cloudpulse_worker_jobs_failed_total counter",
            f"cloudpulse_worker_jobs_failed_total {self.failed_total}",
            "# HELP cloudpulse_worker_jobs_retried_total Total job retry attempts",
            "# TYPE cloudpulse_worker_jobs_retried_total counter",
            f"cloudpulse_worker_jobs_retried_total {self.retried_total}",
            "# HELP cloudpulse_worker_jobs_dlq_total Total jobs moved to dead-letter queue",
            "# TYPE cloudpulse_worker_jobs_dlq_total counter",
            f"cloudpulse_worker_jobs_dlq_total {self.dlq_total}",
            "# HELP cloudpulse_worker_last_heartbeat_timestamp_seconds Last worker loop heartbeat",
            "# TYPE cloudpulse_worker_last_heartbeat_timestamp_seconds gauge",
            f"cloudpulse_worker_last_heartbeat_timestamp_seconds {self.last_heartbeat_epoch:.2f}",
        ]) + "\n"


class JobProcessor:
    """Executes queued jobs with bounded exponential backoff and Dead-Letter Queue routing."""

    def __init__(
        self,
        max_retries: int = 3,
        base_backoff_seconds: float = 0.2,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.max_retries = max_retries
        self.base_backoff_seconds = base_backoff_seconds
        self.sleep_fn = sleep_fn
        self.stats = WorkerStats(last_heartbeat_epoch=time.time())
        self.dlq: list[dict[str, Any]] = []
        self.logger = _setup_logger()

    def process_job(
        self,
        job: dict[str, Any],
        handler: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        fn = handler or self._default_handler
        attempts = int(job.get("attempts", 0))
        while attempts < self.max_retries:
            attempts += 1
            job["attempts"] = attempts
            job["updated_at"] = datetime.now(timezone.utc).isoformat()
            try:
                fn(job)
                job["status"] = "completed"
                self.stats.processed_total += 1
                self.stats.last_heartbeat_epoch = time.time()
                return job
            except Exception as exc:
                self.stats.failed_total += 1
                self.logger.warning("Job %s failed on attempt %d/%d: %s", job.get("job_id"), attempts, self.max_retries, exc)
                if attempts < self.max_retries:
                    self.stats.retried_total += 1
                    delay = self.base_backoff_seconds * (2 ** (attempts - 1))
                    self.sleep_fn(delay)
                else:
                    job["status"] = "dead_lettered"
                    job["last_error"] = str(exc)
                    self.stats.dlq_total += 1
                    self.dlq.append(job)
                    return job
        return job

    @staticmethod
    def _default_handler(job: dict[str, Any]) -> None:
        if job.get("payload", {}).get("force_fail"):
            raise RuntimeError("forced failure for DLQ drill")


def start_metrics_server(stats: WorkerStats, port: int = 9091) -> HTTPServer:
    class MetricsHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/metrics":
                body = stats.render_prometheus().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4")
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/healthz":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status":"alive"}')
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = HTTPServer(("0.0.0.0", port), MetricsHandler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server


def run_worker_loop() -> None:
    import redis  # type: ignore[import-untyped]

    redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
    queue_key = os.getenv("QUEUE_KEY", "cloudpulse:jobs:queue")
    dlq_key = os.getenv("DLQ_KEY", "cloudpulse:jobs:dlq")
    metrics_port = int(os.getenv("METRICS_PORT", "9091"))

    processor = JobProcessor(max_retries=int(os.getenv("MAX_RETRIES", "3")))
    start_metrics_server(processor.stats, port=metrics_port)
    client = redis.Redis.from_url(redis_url, decode_responses=True)
    stop_event = Event()

    def _on_signal(signum: int, _frame: Any) -> None:
        processor.logger.warning("Signal %s received; finishing in-flight job and shutting down", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    processor.logger.info("Worker online (metrics=:%d, queue=%s)", metrics_port, queue_key)
    while not stop_event.is_set():
        processor.stats.last_heartbeat_epoch = time.time()
        item = client.brpop(queue_key, timeout=2)
        if not item:
            continue
        _, job_id = item
        raw = client.get(f"cloudpulse:job:{job_id}")
        if not raw:
            continue
        result = processor.process_job(json.loads(raw))
        client.set(f"cloudpulse:job:{job_id}", json.dumps(result), ex=86400)
        if result.get("status") == "dead_lettered":
            client.lpush(dlq_key, json.dumps(result))


if __name__ == "__main__":
    run_worker_loop()
