import test from "node:test";
import assert from "node:assert/strict";
import worker from "../../worker/index.js";
import { withUsers } from "./helpers.js";

// Fake Rate Limiting binding: records each key and refuses once `allow` calls were made.
const limiter = (allow = Infinity) => {
  const keys = [];
  return { keys, limit: async ({ key }) => { keys.push(key); return { success: keys.length <= allow }; } };
};
const noDb = () => ({ prepare() { throw new Error("D1 must not be touched"); } });
const get = (path, e, ip = "1.2.3.4") =>
  worker.fetch(new Request(`http://x${path}`, { headers: { "CF-Connecting-IP": ip } }), e);
const login = (e, ip = "1.2.3.4") => worker.fetch(new Request("http://x/api/login", {
  method: "POST", headers: { Origin: "http://x", "CF-Connecting-IP": ip }, body: "{}" }), e);

test("a request over the edge limit gets 429 before D1 is touched", async () => {
  const e = { SESSION_SECRET: "s", DB: noDb(), EDGE_LIMITER: limiter(0) };
  const res = await get("/api/columns", e);
  assert.equal(res.status, 429);
  assert.equal(res.headers.get("retry-after"), "60");
  assert.deepEqual(await res.json(), { error: "too many requests, try again later" });
});

test("the edge limit is keyed by client IP", async () => {
  const edge = limiter();
  await get("/api/columns", withUsers({ EDGE_LIMITER: edge }), "9.9.9.9");
  assert.deepEqual(edge.keys, ["ip:9.9.9.9"]);
});

test("login over its stricter edge limit gets 429 before D1 is touched", async () => {
  const e = { SESSION_SECRET: "s", DB: noDb(), EDGE_LIMITER: limiter(), LOGIN_LIMITER: limiter(0) };
  assert.equal((await login(e)).status, 429);
});

test("only login uses the login limiter", async () => {
  const edge = limiter(), lg = limiter();
  await get("/api/columns", withUsers({ EDGE_LIMITER: edge, LOGIN_LIMITER: lg }));
  assert.equal(lg.keys.length, 0);
});

test("without the bindings requests are not limited", async () => {
  assert.equal((await get("/api/columns", withUsers({}))).status, 401);
});

test("a limiter that throws does not block the request", async () => {
  const broken = { limit: async () => { throw new Error("limiter down"); } };
  assert.equal((await get("/api/columns", withUsers({ EDGE_LIMITER: broken }))).status, 401);
});
