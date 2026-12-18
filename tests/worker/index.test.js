import test from "node:test";
import assert from "node:assert/strict";
import worker, { COLS } from "../../worker/index.js";
import { makeSession } from "../../worker/auth.js";

// These tests run as a logged-in admin; auth.test.js covers login, the guard and per-customer limits.
const SECRET = "test-only-session-secret-0123456789";
const ADMIN = { Cookie: `session=${await makeSession(SECRET, { uid: 1, email: "a@x.com", admin: 1, cid: null })}` };
const authed = (env) => ({ SESSION_SECRET: SECRET, ...env });

const fakeDB = (rows, fail) => ({
  sql: null,
  prepare(sql) {
    this.sql = sql;
    const stmt = {
      bind: (...args) => {
        this.args = args;
        return stmt;
      },
      all: async () => {
        if (fail) throw new Error("boom");
        return { results: rows };
      },
    };
    return stmt;
  },
});

const get = (path, env = {}) => worker.fetch(new Request("http://x" + path, { headers: ADMIN }), authed(env));

test("GET /api/columns returns COLS", async () => {
  const res = await get("/api/columns");
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), COLS);
  assert.equal(COLS.length, 26);
});

test("GET /api/versions returns distinct SourceSet values", async () => {
  const db = fakeDB([{ SourceSet: "v1" }, { SourceSet: "v2" }]);
  const env = { DB: db };
  const res = await get("/api/versions", env);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), ["v1", "v2"]);
  assert.match(db.sql, /SELECT DISTINCT SourceSet FROM Routes/);
});

test("GET /api/versions with empty table returns []", async () => {
  const res = await get("/api/versions", { DB: fakeDB([]) });
  assert.deepEqual(await res.json(), []);
});

test("GET /api/versions maps a DB failure to 503", async () => {
  const res = await get("/api/versions", { DB: fakeDB([], true) });
  assert.equal(res.status, 503);
  assert.deepEqual(await res.json(), { error: "database unavailable" });
});

test("GET /api/customers returns rows ordered by CustomerCache", async () => {
  const rows = [{ CustomerID: 1, CustomerCache: "a" }];
  const db = fakeDB(rows);
  const res = await get("/api/customers", { DB: db });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), rows);
  assert.match(db.sql, /FROM Customers ORDER BY CustomerCache/);
});

test("GET /api/customers maps a DB failure to 503", async () => {
  const res = await get("/api/customers", { DB: fakeDB([], true) });
  assert.equal(res.status, 503);
  assert.deepEqual(await res.json(), { error: "database unavailable" });
});

test("GET /api/routes binds customer_id and version", async () => {
  const rows = [{ RouteID: 1 }];
  const db = fakeDB(rows);
  const res = await get("/api/routes?customer_id=7&version=v1%27%3B--", { DB: db });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), rows);
  assert.match(db.sql, /WHERE CustomerID=\? AND SourceSet=\? ORDER BY RouteID/);
  assert.deepEqual(db.args, ["7", "v1';--"]);
  assert.ok(!db.sql.includes("';--"), "payload must never reach the SQL text");
});

test("GET /api/routes without customer_id or version returns 400", async () => {
  for (const q of ["", "?customer_id=7", "?version=v1", "?customer_id=&version=v1"]) {
    const res = await get("/api/routes" + q, { DB: fakeDB([]) });
    assert.equal(res.status, 400);
    assert.equal(typeof (await res.json()).error, "string");
  }
});

test("GET /api/routes maps a DB failure to 503", async () => {
  const res = await get("/api/routes?customer_id=7&version=v1", { DB: fakeDB([], true) });
  assert.equal(res.status, 503);
  assert.deepEqual(await res.json(), { error: "database unavailable" });
});

test("other /api/ paths return 501", async () => {
  for (const path of ["/api/nope", "/api/export"]) {
    const res = await get(path);
    assert.equal(res.status, 501);
    assert.deepEqual(await res.json(), { error: "not implemented" });
  }
});

test("POST /api/columns returns 501", async () => {
  const res = await worker.fetch(new Request("http://x/api/columns", { method: "POST", headers: ADMIN }), authed({}));
  assert.equal(res.status, 501);
});

// Write endpoints. opts: fail (Error to throw), changes (rows affected), lastId.
const writeDB = ({ fail, changes = 1, lastId = 5 } = {}) => {
  const db = { calls: [], batches: [] };
  const check = () => { if (fail) throw fail; };
  db.prepare = (sql) => {
    const stmt = { sql, args: [] };
    stmt.bind = (...args) => {
      stmt.args = args;
      return stmt;
    };
    stmt.run = async () => {
      check();
      db.calls.push(stmt);
      return { meta: { changes, last_row_id: lastId } };
    };
    return stmt;
  };
  db.batch = async (stmts) => {
    check();
    db.batches.push(stmts);
    return stmts.map(() => ({ meta: { changes, last_row_id: lastId } }));
  };
  return db;
};

const send = (method, path, body, env) => {
  const init = { method, headers: { ...ADMIN } };
  if (body !== undefined) init.body = typeof body === "string" ? body : JSON.stringify(body);
  return worker.fetch(new Request("http://x" + path, init), authed(env));
};
const unique = () => new Error("D1_ERROR: UNIQUE constraint failed: Customers.CustomerCache");

test("POST /api/customers inserts a trimmed name and returns the new id", async () => {
  const db = writeDB({ lastId: 9 });
  const res = await send("POST", "/api/customers", { name: "  acme  " }, { DB: db });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { id: 9 });
  assert.match(db.calls[0].sql, /INSERT INTO Customers \(CustomerCache\) VALUES \(\?\)/);
  assert.deepEqual(db.calls[0].args, ["acme"]);
});

test("customer writes reject a bad body with 400", async () => {
  const long = "x".repeat(101);
  const bodies = ["not json", "[]", "null", "5", {}, { name: 5 }, { name: "   " }, { name: long }];
  for (const method of ["POST", "PUT"]) {
    const path = method === "POST" ? "/api/customers" : "/api/customers/3";
    for (const body of bodies) {
      const db = writeDB();
      const res = await send(method, path, body, { DB: db });
      assert.equal(res.status, 400);
      assert.equal(typeof (await res.json()).error, "string");
      assert.equal(db.calls.length, 0);
    }
  }
  const ok = await send("POST", "/api/customers", { name: "x".repeat(100) }, { DB: writeDB() });
  assert.equal(ok.status, 200);
});

test("PUT and DELETE reject a bad id with 400", async () => {
  for (const method of ["PUT", "DELETE"]) {
    for (const id of ["0", "-1", "abc", "1.5", "1e2"]) {
      const db = writeDB();
      const res = await send(method, "/api/customers/" + id, { name: "a" }, { DB: db });
      assert.equal(res.status, 400);
      assert.equal(db.calls.length + db.batches.length, 0);
    }
  }
});

test("DELETE sends routes then customer in one batch", async () => {
  const db = writeDB();
  const res = await send("DELETE", "/api/customers/4", undefined, { DB: db });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true });
  assert.equal(db.batches.length, 1);
  const [routes, cust] = db.batches[0];
  assert.match(routes.sql, /DELETE FROM Routes WHERE CustomerID=\?/);
  assert.match(cust.sql, /DELETE FROM Customers WHERE CustomerID=\?/);
  assert.deepEqual(routes.args, [4]);
  assert.deepEqual(cust.args, [4]);
});

test("DELETE of a missing customer returns 404", async () => {
  const res = await send("DELETE", "/api/customers/4", undefined, { DB: writeDB({ changes: 0 }) });
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "customer not found" });
});

test("PUT /api/customers/<id> renames with bound params", async () => {
  const db = writeDB();
  const res = await send("PUT", "/api/customers/3", { name: "new" }, { DB: db });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true });
  assert.match(db.calls[0].sql, /UPDATE Customers SET CustomerCache=\? WHERE CustomerID=\?/);
  assert.deepEqual(db.calls[0].args, ["new", 3]);
});

test("PUT of a missing customer returns 404", async () => {
  const res = await send("PUT", "/api/customers/3", { name: "n" }, { DB: writeDB({ changes: 0 }) });
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "customer not found" });
});

test("POST and PUT with a duplicate name return 409", async () => {
  const cases = [["POST", "/api/customers"], ["PUT", "/api/customers/3"]];
  for (const [method, path] of cases) {
    const res = await send(method, path, { name: "dup" }, { DB: writeDB({ fail: unique() }) });
    assert.equal(res.status, 409);
    assert.deepEqual(await res.json(), { error: "customer already exists" });
  }
});

test("customer writes map other DB failures to 503", async () => {
  const cases = [["POST", "/api/customers"], ["PUT", "/api/customers/3"], ["DELETE", "/api/customers/3"]];
  for (const [method, path] of cases) {
    const env = { DB: writeDB({ fail: new Error("boom") }) };
    const res = await send(method, path, { name: "a" }, env);
    assert.equal(res.status, 503);
    assert.deepEqual(await res.json(), { error: "database unavailable" });
  }
});
