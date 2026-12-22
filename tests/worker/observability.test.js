import test from "node:test";
import assert from "node:assert/strict";
import { withUsers } from "./helpers.js";
import worker from "../../worker/index.js";
import { makeSession } from "../../worker/auth.js";

const SECRET = "test-only-session-secret-0123456789";
const cookie = `session=${await makeSession(SECRET, { uid: 1, email: "a@x.com", admin: 1, cid: null })}`;
const call = (path, headers = {}, env = withUsers({ SESSION_SECRET: SECRET })) =>
  worker.fetch(new Request("http://x" + path, { headers }), env);

test("every response has a fresh request id and ignores the client one", async () => {
  const a = await call("/api/columns", { Cookie: cookie, "X-Request-ID": "attacker-chosen" });
  const b = await call("/api/columns", { Cookie: cookie });
  const ids = [a.headers.get("x-request-id"), b.headers.get("x-request-id")];
  assert.ok(ids.every((i) => /^[0-9a-f]{32}$/.test(i)));
  assert.notEqual(ids[0], ids[1]);
});

test("one log line per request: method, path, status, id; no query, cookie or body", (t) => {
  const lines = [];
  t.mock.method(console, "log", (l) => lines.push(l));
  return call("/api/columns?token=s3cret", { Cookie: cookie }).then((res) => {
    assert.equal(lines.length, 1);
    assert.deepEqual(JSON.parse(lines[0]),
      { method: "GET", path: "/api/columns", status: 200, id: res.headers.get("x-request-id") });
    assert.ok(!lines[0].includes("s3cret") && !lines[0].includes(cookie));
  });
});

test("an unexpected exception is a generic JSON 500, logged with the id, headers still set", async (t) => {
  const errors = [];
  t.mock.method(console, "error", (l) => errors.push(l));
  t.mock.method(console, "log", () => {});
  const env = { get SESSION_SECRET() { throw new Error("secret-detail"); } };
  const res = await call("/api/columns", { Cookie: cookie }, env);
  assert.equal(res.status, 500);
  assert.deepEqual(await res.json(), { error: "internal error" });
  assert.ok(res.headers.get("content-security-policy"));
  const id = res.headers.get("x-request-id");
  assert.ok(errors.length === 1 && errors[0].includes(id) && errors[0].includes("secret-detail"));
});
