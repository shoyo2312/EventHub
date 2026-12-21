// How many queue polls per second the app can answer. RATE is the target at the end of the ramp.
import http from "k6/http";
import { check } from "k6";
const BASE = __ENV.BASE || "http://nginx/api/v1";
const HOST = __ENV.HOST || "api.example.com";
const data = JSON.parse(open("/data/seed.json"));
const RATE = Number(__ENV.RATE || 5000);
export const options = {
  setupTimeout: "2m",
  scenarios: { poll: {
    executor: "ramping-arrival-rate", startRate: 200, timeUnit: "1s", preAllocatedVUs: 200, maxVUs: 800,
    stages: [{ target: RATE, duration: "30s" }, { target: RATE, duration: "10s" }],
  } },
};
const headers = (t) => ({ Host: HOST, Authorization: `Bearer ${t}` });
export function setup() {
  return data.tokens.map((t) => [t, http.post(`${BASE}/shows/${data.show}/queue`, null, { headers: headers(t) }).json("queue_token")]);
}
export default function (joined) {
  const [token, queue] = joined[Math.floor(Math.random() * joined.length)];
  check(http.get(`${BASE}/queue/${queue}`, { headers: headers(token), tags: { name: "poll" } }), { 200: (r) => r.status === 200 });
}
