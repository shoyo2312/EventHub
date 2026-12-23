// The waiting room of a big on-sale: every customer joins at a random moment around on-sale time
// (seed.py --sale-in), then polls exactly when the app says (poll_after_ms). Nobody buys here;
// run on_sale.js beside it for that. Each VU runs PER_VU customers in their own async loops:
// one VU per customer would need about 1 MB each, 100 GB for 100,000.
import http from "k6/http";
import exec from "k6/execution";
import { SharedArray } from "k6/data";
import { check } from "k6";
import { Counter } from "k6/metrics";

const BASE = __ENV.BASE || "http://nginx/api/v1";
const HOST = __ENV.HOST || "api.example.com";
const PER_VU = Number(__ENV.PER_VU || 100);
const tokens = new SharedArray("tokens", () => JSON.parse(open("/data/seed.json")).tokens);
const [show, saleAt] = new SharedArray("show", () => {
  const seed = JSON.parse(open("/data/seed.json"));
  return [seed.show, seed.sale_at * 1000];
});
// Join times are spread evenly from JOIN_BEFORE seconds before on-sale to JOIN_AFTER after it.
const FIRST_JOIN = saleAt - Number(__ENV.JOIN_BEFORE || 240) * 1000;
const JOIN_SPAN = (Number(__ENV.JOIN_BEFORE || 240) + Number(__ENV.JOIN_AFTER || 60)) * 1000;
const STOP = saleAt + Number(__ENV.AFTER || 180) * 1000;

const admitted = new Counter("admitted");
const later = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// The first 30 seconds after on-sale, when everyone who joined early polls at once.
const phase = () => (Date.now() < saleAt ? "before" : Date.now() < saleAt + 30000 ? "sale" : "after");

export const options = {
  // No url tag: one time series per queue token would cost k6 more memory than the customers.
  systemTags: ["status", "method", "name", "check", "error", "error_code", "scenario", "expected_response"],
  scenarios: {
    crowd: { executor: "per-vu-iterations", vus: Math.ceil(tokens.length / PER_VU), iterations: 1, maxDuration: "40m" },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    "http_req_duration{name:join}": ["p(95)<500"],
    "http_req_duration{name:poll,phase:before}": ["p(95)<200"],
    "http_req_duration{name:poll,phase:sale}": ["p(95)<200"],
    "http_req_duration{name:poll,phase:after}": ["p(95)<200"],
    "http_reqs{name:poll,phase:sale}": ["count>0"], // only to print how many came in those 30 seconds
  },
};

async function customer(n) {
  const params = (name) => ({
    headers: { Host: HOST, Authorization: `Bearer ${tokens[n]}` },
    tags: { name, phase: phase() },
  });
  await later(Math.max(0, FIRST_JOIN + Math.random() * JOIN_SPAN - Date.now()));
  const joined = await http.asyncRequest("POST", `${BASE}/shows/${show}/queue`, null, params("join"));
  if (!check(joined, { "joined the queue": (r) => r.status === 200 })) return;
  const url = `${BASE}/queue/${joined.json("queue_token")}`;
  while (Date.now() < STOP) {
    const r = await http.asyncRequest("GET", url, null, params("poll"));
    if (r.status !== 200) {
      await later(Number(r.headers["Retry-After"] || 2) * 1000); // busy: come back when told to
      continue;
    }
    const status = r.json();
    if (status.status !== "WAITING") {
      admitted.add(1); // leaves to buy, and stops polling
      return;
    }
    await later(status.poll_after_ms);
  }
}

export default async function () {
  const first = (exec.vu.idInTest - 1) * PER_VU;
  const mine = [];
  for (let n = first; n < Math.min(first + PER_VU, tokens.length); n++) mine.push(customer(n));
  await Promise.all(mine);
}
