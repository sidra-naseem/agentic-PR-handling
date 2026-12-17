import test from "node:test";
import assert from "node:assert/strict";
import worker, { COLS } from "../../worker/index.js";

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

const get = (path, env = {}) => worker.fetch(new Request("http://x" + path), env);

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
  const res = await worker.fetch(new Request("http://x/api/columns", { method: "POST" }), {});
  assert.equal(res.status, 501);
});
