"""Unit tests for CloudPulse Gateway API business logic, readiness drain & Prometheus metrics."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import GatewayService, InMemoryQueueBackend  # noqa: E402


class FailingQueueBackend(InMemoryQueueBackend):
    def ping(self) -> bool:
        return False


class TestGatewayService(unittest.TestCase):
    def test_healthz_and_readyz_happy_path(self) -> None:
        svc = GatewayService(InMemoryQueueBackend())
        code, body = svc.healthz()
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "alive")

        rcode, rbody = svc.readyz()
        self.assertEqual(rcode, 200)
        self.assertEqual(rbody["status"], "ready")
        self.assertTrue(rbody["queue_connected"])

    def test_readyz_returns_503_when_draining_or_redis_down(self) -> None:
        svc = GatewayService(InMemoryQueueBackend())
        svc.is_draining = True
        code, body = svc.readyz()
        self.assertEqual(code, 503)
        self.assertEqual(body["status"], "draining")

        degraded = GatewayService(FailingQueueBackend())
        dcode, dbody = degraded.readyz()
        self.assertEqual(dcode, 503)
        self.assertEqual(dbody["status"], "degraded")

    def test_create_and_fetch_job_updates_queue_and_metrics(self) -> None:
        svc = GatewayService(InMemoryQueueBackend())
        code, job = svc.create_job("invoice_render", {"invoice_id": "INV-1001", "amount": 250})
        self.assertEqual(code, 202)
        self.assertEqual(job["status"], "queued")

        gcode, fetched = svc.get_job(job["job_id"])
        self.assertEqual(gcode, 200)
        self.assertEqual(fetched["job_id"], job["job_id"])

        svc.metrics.observe_request("POST", "/api/v1/jobs", 202, 0.042)
        prom = svc.render_metrics()
        self.assertIn('cloudpulse_jobs_enqueued_total{job_type="invoice_render"} 1', prom)
        self.assertIn("cloudpulse_queue_depth 1", prom)
        self.assertIn('cloudpulse_http_requests_total{method="POST",path="/api/v1/jobs",status="202"} 1', prom)
        self.assertIn("cloudpulse_gateway_ready 1", prom)

    def test_rejects_unsupported_job_type_and_missing_job(self) -> None:
        svc = GatewayService(InMemoryQueueBackend())
        code, err = svc.create_job("unknown_job", {})
        self.assertEqual(code, 400)
        self.assertIn("Unsupported job_type", err["error"])

        ncode, nerr = svc.get_job("job_missing")
        self.assertEqual(ncode, 404)
        self.assertEqual(nerr["error"], "job not found")


if __name__ == "__main__":
    unittest.main()
