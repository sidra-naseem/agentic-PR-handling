import test from "node:test";
import assert from "node:assert/strict";
import worker from "../../worker/index.js";
import { makeSession } from "../../worker/auth.js";
import { hits, withUsers } from "./helpers.js";
import { WRITE_LIMIT } from "../../worker/login.js";

const SECRET = "test-only-session-secret-0123456789";
const cookie = `session=${await makeSession(SECRET, { uid: 1, email: "a@x.com", admin: 1, cid: null })}`;
const db = () => ({ prepare: () => ({ bind: () => ({ run: async () => ({ meta: { changes: 1, last_row_id: 5 } }) }) }) });
const env = () => withUsers({ SESSION_SECRET: SECRET, DB: db() });
const post = (e, name = "n") => worker.fetch(new Request("http://x/api/customers", {
  method: "POST", headers: { Origin: "http://x", Cookie: cookie }, body: JSON.stringify({ name }) }), e);

test("writes over the per-user limit get 429 with Retry-After, reads do not", async () => {
  const e = env();
  for (let i = 0; i < WRITE_LIMIT; i++) assert.equal((await post(e)).status, 200);
  const res = await post(e);
  assert.equal(res.status, 429);
  assert.ok(Number(res.headers.get("retry-after")) > 0);
  assert.deepEqual(await res.json(), { error: "too many requests, try again later" });
  assert.equal((await worker.fetch(new Request("http://x/api/columns", { headers: { Cookie: cookie } }), e)).status, 200);
});

test("another user's writes are counted separately", async () => {
  const e = env();
  for (let i = 0; i < WRITE_LIMIT; i++) await post(e);
  hits.forEach((h) => { h.Key = "write:99"; });
  assert.equal((await post(e)).status, 200);
});

test("a limiter failure does not block the write", async () => {
  const e = env();
  const orig = e.DB.prepare;
  e.DB.prepare = function (sql) {
    if (/RateHits/.test(sql)) throw new Error("D1 down");
    return orig.call(this, sql);
  };
  assert.equal((await post(e)).status, 200);
});
