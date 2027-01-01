import test from "node:test";
import assert from "node:assert/strict";
import worker, { COLS } from "../../worker/index.js";
import { makeSession } from "../../worker/auth.js";
import { withUsers } from "./helpers.js";

const SECRET = "test-only-session-secret-0123456789";
const cookie = `session=${await makeSession(SECRET, { uid: 1, email: "a@x.com", admin: 1, cid: null })}`;
const TEXT = new Set(["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "DayOfWeek", "ReturnDays", "GdsIds"]);
const route = () => ({ ...Object.fromEntries(COLS.map((c) => [c, TEXT.has(c) ? "x" : 1])), CustomerID: 1, SourceSet: "V1" });

function fake({ changes = 1, failAudit = false } = {}) {
  const db = { events: [] };
  const stmt = (sql) => ({
    args: [],
    bind(...a) { this.args = a; return this; },
    async all() { return { results: /COUNT\(\*\)/.test(sql) ? [{ known: 1, n: 0 }] : [] }; },
    async run() {
      if (/INSERT INTO AuthEvents/.test(sql)) {
        if (failAudit) throw new Error("no such table");
        db.events.push({ Email: this.args[0], Event: this.args[2], Outcome: this.args[3] });
      }
      return { meta: { changes, last_row_id: 9 } };
    },
  });
  db.prepare = stmt;
  db.batch = async (s) => s.map(() => ({ meta: { changes, last_row_id: 9 } }));
  return db;
}
const send = (db, method, path, body) => worker.fetch(new Request("http://x" + path, {
  method, headers: { Origin: "http://x", Cookie: cookie }, body: body === undefined ? undefined : JSON.stringify(body),
}), withUsers({ SESSION_SECRET: SECRET, DB: db }));

const CASES = [
  ["POST", "/api/customers", { name: "n" }, "customer_add", "ok id=9"],
  ["PUT", "/api/customers/3", { name: "n" }, "customer_rename", "ok id=3"],
  ["DELETE", "/api/customers/3", undefined, "customer_delete", "ok id=3"],
  ["POST", "/api/routes", route(), "route_add", "ok customer=1"],
  ["PUT", "/api/routes/4", route(), "route_update", "ok id=4"],
  ["DELETE", "/api/routes/4", undefined, "route_delete", "ok id=4"],
  ["POST", "/api/routes/bulk_delete", { ids: [1, 2] }, "route_bulk_delete", "ok count=2"],
];

for (const [method, path, body, event, outcome] of CASES) {
  test(`${method} ${path} writes one audit row: ${event}`, async () => {
    const db = fake();
    assert.equal((await send(db, method, path, body)).status, 200);
    assert.deepEqual(db.events, [{ Email: "a@x.com", Event: event, Outcome: outcome }]);
  });
}

test("a failed or refused write leaves no audit row", async () => {
  const db = fake({ changes: 0 });
  assert.equal((await send(db, "DELETE", "/api/routes/4")).status, 404);
  assert.equal((await send(db, "POST", "/api/customers", { name: "" })).status, 400);
  assert.deepEqual(db.events, []);
});

test("an audit write failure never breaks the change", async () => {
  assert.equal((await send(fake({ failAudit: true }), "DELETE", "/api/routes/4")).status, 200);
});

test("the audit row never holds row content", async () => {
  const db = fake();
  await send(db, "POST", "/api/routes", { ...route(), Origin: "SECRET-ORIGIN" });
  assert.ok(!JSON.stringify(db.events).includes("SECRET-ORIGIN"));
});
