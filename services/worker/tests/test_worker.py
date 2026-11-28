"""Unit tests for CloudPulse Worker retry/backoff, DLQ routing & Prometheus exposition."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.worker import JobProcessor  # noqa: E402


class TestJobProcessor(unittest.TestCase):
    def test_successful_job_completes_on_first_attempt(self) -> None:
        delays: list[float] = []
        processor = JobProcessor(max_retries=3, base_backoff_seconds=0.1, sleep_fn=delays.append)
        result = processor.process_job({"job_id": "job_ok", "job_type": "metrics_rollup", "payload": {}})

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(delays, [])
        self.assertEqual(processor.stats.processed_total, 1)
        self.assertEqual(processor.stats.dlq_total, 0)

    def test_transient_failure_retries_with_exponential_backoff_then_succeeds(self) -> None:
        delays: list[float] = []
        calls = {"count": 0}

        def flaky_handler(_job: dict) -> None:
            calls["count"] += 1
            if calls["count"] < 3:
                raise ConnectionError("transient redis timeout")

        processor = JobProcessor(max_retries=3, base_backoff_seconds=0.5, sleep_fn=delays.append)
        result = processor.process_job({"job_id": "job_flaky", "payload": {}}, handler=flaky_handler)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(delays, [0.5, 1.0])
        self.assertEqual(processor.stats.retried_total, 2)
        self.assertEqual(processor.stats.failed_total, 2)
        self.assertEqual(processor.stats.processed_total, 1)

    def test_persistent_failure_routes_job_to_dlq_and_exposes_metrics(self) -> None:
        delays: list[float] = []
        processor = JobProcessor(max_retries=3, base_backoff_seconds=0.2, sleep_fn=delays.append)
        result = processor.process_job({"job_id": "job_bad", "payload": {"force_fail": True}})

        self.assertEqual(result["status"], "dead_lettered")
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(len(processor.dlq), 1)
        self.assertEqual(processor.stats.dlq_total, 1)
        self.assertEqual(delays, [0.2, 0.4])

        prom = processor.stats.render_prometheus()
        self.assertIn("cloudpulse_worker_jobs_dlq_total 1", prom)
        self.assertIn("cloudpulse_worker_jobs_retried_total 2", prom)


if __name__ == "__main__":
    unittest.main()
