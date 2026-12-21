import test from "node:test";
import assert from "node:assert/strict";
import worker from "../../worker/index.js";

const env = { SESSION_SECRET: "test-only-session-secret-0123456789" };
const call = (method, headers) =>
  worker.fetch(new Request("http://x/api/login", { method, headers }), env);

for (const method of ["POST", "PUT", "DELETE"]) {
  for (const origin of ["http://evil.example", "null", "https://x"]) {
    test(`${method} with Origin ${origin} is refused`, async () => {
      const r = await call(method, { Origin: origin });
      assert.equal(r.status, 403);
      assert.deepEqual(await r.json(), { error: "cross-origin request refused" });
    });
  }
}

test("same-origin and missing Origin without a cookie are not refused", async () => {
  assert.notEqual((await call("POST", { Origin: "http://x" })).status, 403);
  assert.notEqual((await call("POST", {})).status, 403);
});

test("a session cookie without Origin is refused on every write", async () => {
  for (const method of ["POST", "PUT", "DELETE"]) {
    const r = await call(method, { Cookie: "session=abc" });
    assert.equal(r.status, 403);
    assert.deepEqual(await r.json(), { error: "origin header required" });
  }
  assert.notEqual((await call("POST", { Cookie: "session=abc", Origin: "http://x" })).status, 403);
  assert.notEqual((await call("GET", { Cookie: "session=abc" })).status, 403);
});

test("GET ignores Origin", async () => {
  assert.notEqual((await call("GET", { Origin: "http://evil.example" })).status, 403);
});
