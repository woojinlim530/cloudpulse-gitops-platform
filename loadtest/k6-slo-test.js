import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  stages: [
    { duration: "30s", target: 20 },
    { duration: "1m", target: 50 },
    { duration: "30s", target: 0 },
  ],
  thresholds: {
    // Enforce CloudPulse SLOs directly in load tests
    http_req_duration: ["p(95)<250", "p(99)<500"],
    http_req_failed: ["rate<0.005"],
  },
};

const BASE_URL = __ENV.BASE_URL || "http://localhost:8080";

export default function () {
  const payload = JSON.stringify({
    job_type: "invoice_render",
    payload: { tenant_id: "acme", amount_usd: 149.0 },
  });

  const res = http.post(`${BASE_URL}/api/v1/jobs`, payload, {
    headers: { "Content-Type": "application/json" },
  });

  check(res, {
    "status is 202 Accepted": (r) => r.status === 202,
    "returns job_id": (r) => JSON.parse(r.body).job_id !== undefined,
  });

  sleep(0.2);
}
