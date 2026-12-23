// One virtual user is one customer on the day tickets go on sale:
// browse, queue, hold, check out, pay (simulated SePay webhook), wait for the tickets.
import http from "k6/http";
import crypto from "k6/crypto";
import exec from "k6/execution";
import { SharedArray } from "k6/data";
import { check, sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const BASE = __ENV.BASE || "http://nginx/api/v1";
const HOST = __ENV.HOST || "api.example.com";
const VUS = Number(__ENV.VUS || 1000);
// One copy for every VU: with a plain JSON.parse, 10,000 VUs would each hold all 10,000 tokens.
const tokens = new SharedArray("tokens", () => JSON.parse(open("/data/seed.json")).tokens);
const [show, event] = new SharedArray("ids", () => {
  const seed = JSON.parse(open("/data/seed.json"));
  return [seed.show, seed.event];
});

const bought = new Counter("orders_paid");
const seatTaken = new Counter("seat_taken_409");
const toTicket = new Trend("seconds_from_transfer_to_ticket");

export const options = {
  // No url tag: at 10,000 customers, one time series per queue token and order costs k6 gigabytes.
  systemTags: ["status", "method", "name", "check", "error", "error_code", "scenario", "expected_response"],
  scenarios: {
    on_sale: { executor: "per-vu-iterations", vus: VUS, iterations: 1, maxDuration: __ENV.MAX || "5m" },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
    "http_req_duration{name:poll}": ["p(95)<500"],
    "http_req_duration{name:seats}": ["p(95)<500"],
    "http_req_duration{name:hold}": ["p(95)<500"],
    "http_req_duration{name:order}": ["p(95)<500"],
    "http_req_duration{name:webhook}": ["p(95)<500"],
  },
};

// A seat someone else took first is the product working, not a failed request.
const holdStatuses = http.expectedStatuses(201, 409);

export default function () {
  const n = exec.vu.idInTest - 1;
  const ip = `10.${(n >> 16) & 255}.${(n >> 8) & 255}.${n & 255}`;
  const headers = { Host: HOST, "CF-Connecting-IP": ip, "Content-Type": "application/json" };
  const auth = { ...headers, Authorization: `Bearer ${tokens[n]}` };
  const get = (path, name, h = auth) => http.get(BASE + path, { headers: h, tags: { name } });
  const post = (path, body, name, extra = {}, params = {}) =>
    http.post(BASE + path, JSON.stringify(body), { headers: { ...auth, ...extra }, tags: { name }, ...params });

  // Nobody clicks at exactly the same millisecond: SPREAD seconds over which customers arrive.
  sleep(Math.random() * Number(__ENV.SPREAD || 5));
  check(get("/shows", "shows", headers), { "shows 200": (r) => r.status === 200 });
  check(get(`/events/${event}`, "event", headers), { "event 200": (r) => r.status === 200 });

  const joined = post(`/shows/${show}/queue`, null, "join");
  if (!check(joined, { "joined the queue": (r) => r.status === 200 })) return;
  let status;
  do {
    const r = get(`/queue/${joined.json("queue_token")}`, "poll");
    if (!check(r, { "poll 200": (x) => x.status === 200 })) return;
    status = r.json();
    if (status.status === "WAITING") sleep(status.poll_after_ms / 1000);
  } while (status.status === "WAITING");

  let hold;
  for (let attempt = 0; attempt < 5; attempt++) {
    const map = get(`/shows/${show}/seats`, "seats", headers);
    if (!check(map, { "seat map 200": (r) => r.status === 200 })) return;
    const free = map.json("sections.#.rows.#.seats.#(status==AVAILABLE)#.seat_id").flat(2);
    sleep(1 + Math.random() * 4); // choosing
    const at = Math.floor(Math.random() * Math.max(1, free.length - 1));
    hold = post("/holds", { show_id: show, seat_ids: free.slice(at, at + 2) }, "hold",
      { "Idempotency-Key": `h-${n}-${attempt}`, "Admission-Token": status.admission_token },
      { responseCallback: holdStatuses });
    if (hold.status !== 409) break;
    seatTaken.add(1);
  }
  if (!check(hold, { "seats held": (r) => r.status === 201 })) return;

  const order = post("/orders", { hold_id: hold.json("id") }, "order", { "Idempotency-Key": `o-${n}` });
  if (!check(order, { "order created": (r) => r.status === 201 })) return;
  sleep(2 + Math.random() * 5); // opening the bank app

  const transfer = JSON.stringify({
    // Unique across runs: SePay IDs already recorded are ignored as repeats.
    id: `LT${show}-${n}`, transferType: "in", transferAmount: order.json("total"),
    accountNumber: __ENV.ACCOUNT, content: `${order.json("payment.reference")} ck`,
    transactionDate: new Date().toISOString(), referenceCode: `LT${show}${n}`,
  });
  const ts = Math.floor(Date.now() / 1000);
  const signature = crypto.hmac("sha256", __ENV.WEBHOOK_SECRET, `${ts}.${transfer}`, "hex");
  const paidAt = Date.now();
  check(http.post(`${BASE}/payments/sepay/webhook`, transfer, {
    headers: { ...headers, "X-SePay-Timestamp": String(ts), "X-SePay-Signature": `sha256=${signature}` },
    tags: { name: "webhook" },
  }), { "webhook 200": (r) => r.status === 200 });

  for (let i = 0; i < 30; i++) {
    const r = get(`/orders/${order.json("id")}`, "order_status");
    if (r.status === 200 && r.json("status") === "PAID" && r.json("tickets").length === 2) {
      bought.add(1);
      toTicket.add((Date.now() - paidAt) / 1000);
      return;
    }
    sleep(2);
  }
  check(null, { "tickets issued within a minute": () => false });
}
