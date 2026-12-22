import test from "node:test";
import assert from "node:assert/strict";
import { withUsers } from "./helpers.js";
import worker from "../../worker/index.js";
import { makeSession } from "../../worker/auth.js";

const SECRET = "test-only-session-secret-0123456789";
const cookie = `session=${await makeSession(SECRET, { uid: 1, email: "a@x.com", admin: 1, cid: null })}`;
const env = (extra = {}) => withUsers({ SESSION_SECRET: SECRET, ...extra });
const call = (path, headers = {}, e = env()) => worker.fetch(new Request("http://x" + path, { headers }), e);
const failingDB = { prepare: () => ({ bind: () => ({ all: async () => { throw new Error("boom"); } }) }) };
const NAMES = ["content-security-policy", "strict-transport-security", "x-content-type-options",
  "referrer-policy", "permissions-policy"];

test("security headers on 200, 503, 401 and 501 responses", async () => {
  const responses = [
    await call("/api/columns", { Cookie: cookie }),
    await call("/api/versions", { Cookie: cookie }, env({ DB: failingDB })),
    await call("/api/columns"),
    await call("/api/nope", { Cookie: cookie }),
  ];
  assert.deepEqual(responses.map((r) => r.status), [200, 503, 401, 501]);
  for (const r of responses) for (const n of NAMES) assert.ok(r.headers.get(n), `${n} missing`);
});

test("security header values", async () => {
  const h = (await call("/api/columns", { Cookie: cookie })).headers;
  assert.equal(h.get("x-content-type-options"), "nosniff");
  assert.match(h.get("content-security-policy"), /frame-ancestors 'none'/);
  assert.match(h.get("strict-transport-security"), /max-age=/);
  assert.equal(h.get("referrer-policy"), "no-referrer");
});

test("CSP allows no inline script or style", async () => {
  const csp = (await call("/api/columns", { Cookie: cookie })).headers.get("content-security-policy");
  assert.ok(!csp.includes("unsafe-inline") && !csp.includes("unsafe-eval"));
  for (const d of ["script-src 'self'", "style-src 'self'", "base-uri 'self'", "form-action 'self'", "object-src 'none'"]) {
    assert.ok(csp.includes(d), d);
  }
});
