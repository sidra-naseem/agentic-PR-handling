import test from "node:test";
import assert from "node:assert/strict";
import worker, { COLS, MAX_BODY, MAX_ROUTES_PER_CUSTOMER, MAX_TEXT } from "../../worker/index.js";
import { makeSession } from "../../worker/auth.js";
import { users, withUsers } from "./helpers.js";

// These tests run as a logged-in admin; auth.test.js covers login, the guard and per-customer limits.
const SECRET = "test-only-session-secret-0123456789";
const ADMIN = { Origin: "http://x", Cookie: `session=${await makeSession(SECRET, { uid: 1, email: "a@x.com", admin: 1, cid: null })}` };
const authed = (env) => withUsers({ SESSION_SECRET: SECRET, ...env });

const fakeDB = (rows, fail) => ({
  sql: null,
  prepare(sql) {
    const audit = /AuthEvents/.test(sql); // the audit row must not hide the query under test
    if (!audit) this.sql = sql;
    const stmt = {
      bind: (...args) => {
        if (!audit) this.args = args;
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

test("a path outside /api that reaches the Worker answers 404, not a login prompt", async () => {
  const res = await worker.fetch(new Request("http://x/no-such-page"), authed({}));
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "not found" });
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
  for (const path of ["/api/nope"]) {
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
// quota answers the route add's "customer known, rows so far" lookup; it is not recorded in calls.
const writeDB = ({ fail, changes = 1, lastId = 5, quota = { known: 1, n: 0 } } = {}) => {
  const db = { calls: [], batches: [], lookups: [] };
  const check = () => { if (fail) throw fail; };
  db.prepare = (sql) => {
    const stmt = { sql, args: [] };
    stmt.bind = (...args) => {
      stmt.args = args;
      return stmt;
    };
    stmt.all = async () => {
      check();
      db.lookups.push(stmt);
      return { results: [quota] };
    };
    stmt.run = async () => {
      check();
      if (!/AuthEvents/.test(sql)) db.calls.push(stmt); // audit rows are covered by audit.test.js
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

const TEXT = ["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "DayOfWeek", "ReturnDays", "GdsIds"];
const routeBody = (extra = {}) => {
  const b = {};
  for (const c of COLS) b[c] = TEXT.includes(c) ? "x" : "3";
  return { ...b, CustomerID: 7, SourceSet: "V1", ...extra };
};
const userCookie = async (cid) => (users.set(2, { Email: "u@x.com", IsAdmin: 0, CustomerID: cid, SessionsRevokedAt: 0 }),
  { Origin: "http://x", Cookie: `session=${await makeSession(SECRET, { uid: 2, email: "u@x.com", admin: 0, cid })}` });
const postRoute = (body, db, headers = ADMIN) => worker.fetch(new Request("http://x/api/routes", {
  method: "POST", headers, body: typeof body === "string" ? body : JSON.stringify(body),
}), authed({ DB: db }));

test("POST /api/routes inserts with bound params, ui source and int-cast numbers", async () => {
  const db = writeDB();
  const res = await postRoute(routeBody({ MinAdvanceDays: "5", Origin: "LHR'; DROP" }), db);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true });
  const { sql, args } = db.calls[0];
  assert.match(sql, /^INSERT INTO Routes \(Origin,.*,CustomerID,SourceSet,SourceFile,SourceRow\) VALUES/);
  assert.equal((sql.match(/\?/g) || []).length, COLS.length + 4);
  assert.ok(!sql.includes("DROP"));
  assert.equal(args[0], "LHR'; DROP");
  assert.equal(args[COLS.indexOf("MinAdvanceDays")], 5);
  assert.deepEqual(args.slice(-4), [7, "V1", "ui", 0]);
});

test("POST /api/routes rejects a bad body with 400 and no write", async () => {
  const without = (k) => { const b = routeBody(); delete b[k]; return b; };
  const bodies = ["not json", "[]", "null", {}, without("CustomerID"), without("SourceSet"), without("Origin"),
    routeBody({ MinAdvanceDays: "abc" }), routeBody({ MinAdvanceDays: 1.5 }), routeBody({ MinAdvanceDays: null }),
    routeBody({ Origin: 5 }), routeBody({ SourceSet: 5 })];
  for (const body of bodies) {
    const db = writeDB();
    const res = await postRoute(body, db);
    assert.equal(res.status, 400, JSON.stringify(body));
    assert.equal(typeof (await res.json()).error, "string");
    assert.equal(db.calls.length, 0);
  }
});

test("POST /api/routes rejects a SourceSet that is empty, long, or has other characters", async () => {
  for (const SourceSet of ["", "  ", "x".repeat(33), "V 1", "V1;--", "V​1", "Ｖ１"]) {
    const db = writeDB();
    const res = await postRoute(routeBody({ SourceSet }), db);
    assert.equal(res.status, 400, JSON.stringify(SourceSet));
    assert.deepEqual(await res.json(), { error: "SourceSet is invalid" });
    assert.equal(db.calls.length, 0);
  }
  for (const SourceSet of ["V1", "V2", "updated", "set-1_a.b", "x".repeat(32)]) {
    assert.equal((await postRoute(routeBody({ SourceSet }), writeDB())).status, 200, SourceSet);
  }
});

test("customer user can add to their own customer", async () => {
  const db = writeDB();
  const res = await postRoute(routeBody(), db, await userCookie(7));
  assert.equal(res.status, 200);
  assert.equal(db.calls.length, 1);
});

test("customer user B cannot add a route to customer A", async () => {
  for (const cid of [8, null]) {
    const db = writeDB();
    const res = await postRoute(routeBody({ CustomerID: 7 }), db, await userCookie(cid));
    assert.equal(res.status, 404);
    assert.deepEqual(await res.json(), { error: "not found" });
    assert.equal(db.calls.length, 0);
  }
});

test("POST /api/routes maps a DB failure to 503", async () => {
  const res = await postRoute(routeBody(), writeDB({ fail: new Error("boom") }));
  assert.equal(res.status, 503);
  assert.deepEqual(await res.json(), { error: "database unavailable" });
});

const putRoute = (id, body, db, headers = ADMIN) => worker.fetch(new Request(`http://x/api/routes/${id}`, {
  method: "PUT", headers, body: typeof body === "string" ? body : JSON.stringify(body),
}), authed({ DB: db }));
const delRoute = (id, db, headers = ADMIN) => worker.fetch(new Request(`http://x/api/routes/${id}`, {
  method: "DELETE", headers,
}), authed({ DB: db }));

test("PUT /api/routes/<id> updates route columns only with bound params", async () => {
  const db = writeDB();
  const res = await putRoute(12, routeBody({ MinAdvanceDays: "5", Origin: "LHR'; DROP" }), db);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true });
  const { sql, args } = db.calls[0];
  assert.match(sql, /^UPDATE Routes SET Origin=\?,.*InstantSearchEnabled=\? WHERE RouteID=\?$/);
  assert.ok(!sql.includes("CustomerID") && !sql.includes("DROP"));
  assert.equal(args.length, COLS.length + 1);
  assert.equal(args[0], "LHR'; DROP");
  assert.equal(args[COLS.indexOf("MinAdvanceDays")], 5);
  assert.equal(args.at(-1), 12);
});

test("PUT /api/routes/<id> rejects a bad id or body with 400 and no write", async () => {
  const without = (k) => { const b = routeBody(); delete b[k]; return b; };
  const cases = [["abc", routeBody()], ["0", routeBody()], ["1.5", routeBody()], [3, "not json"], [3, "[]"],
    [3, "null"], [3, {}], [3, without("Origin")], [3, routeBody({ MinAdvanceDays: "abc" })],
    [3, routeBody({ MinAdvanceDays: 1.5 })], [3, routeBody({ Origin: 5 })]];
  for (const [id, body] of cases) {
    const db = writeDB();
    const res = await putRoute(id, body, db);
    assert.equal(res.status, 400, `${id} ${JSON.stringify(body)}`);
    assert.equal(typeof (await res.json()).error, "string");
    assert.equal(db.calls.length, 0);
  }
});

test("DELETE /api/routes/<id> rejects a bad id with 400 and no write", async () => {
  const db = writeDB();
  assert.equal((await delRoute("abc", db)).status, 400);
  assert.equal(db.calls.length, 0);
});

test("PUT and DELETE of an unknown route return 404 not found", async () => {
  for (const call of [(db) => putRoute(99, routeBody(), db), (db) => delRoute(99, db)]) {
    const res = await call(writeDB({ changes: 0 }));
    assert.equal(res.status, 404);
    assert.deepEqual(await res.json(), { error: "not found" });
  }
});

test("customer user can update and delete their own route, scoped by CustomerID", async () => {
  const put = writeDB();
  assert.equal((await putRoute(12, routeBody(), put, await userCookie(7))).status, 200);
  assert.match(put.calls[0].sql, /WHERE RouteID=\? AND CustomerID=\?$/);
  assert.deepEqual(put.calls[0].args.slice(-2), [12, 7]);
  const del = writeDB();
  assert.equal((await delRoute(12, del, await userCookie(7))).status, 200);
  assert.deepEqual(del.calls[0].args, [12, 7]);
});

test("customer user B cannot update or delete customer A's route (same 404 as unknown)", async () => {
  for (const cid of [8, null]) {
    const headers = await userCookie(cid);
    const put = writeDB({ changes: 0 });
    const putRes = await putRoute(12, routeBody(), put, headers);
    assert.equal(putRes.status, 404);
    assert.deepEqual(await putRes.json(), { error: "not found" });
    const del = writeDB({ changes: 0 });
    const delRes = await delRoute(12, del, headers);
    assert.equal(delRes.status, 404);
    assert.deepEqual(await delRes.json(), { error: "not found" });
    if (cid === null) assert.equal(put.calls.length + del.calls.length, 0);
  }
});

test("admin DELETE binds only the route id", async () => {
  const db = writeDB();
  const res = await delRoute(12, db);
  assert.deepEqual(await res.json(), { ok: true });
  assert.equal(db.calls[0].sql, "DELETE FROM Routes WHERE RouteID=?");
  assert.deepEqual(db.calls[0].args, [12]);
});

test("route PUT and DELETE map a DB failure to 503", async () => {
  const put = await putRoute(12, routeBody(), writeDB({ fail: new Error("boom") }));
  assert.equal(put.status, 503);
  const del = await delRoute(12, writeDB({ fail: new Error("boom") }));
  assert.equal(del.status, 503);
  assert.deepEqual(await del.json(), { error: "database unavailable" });
});

const bulk = (body, db, headers = ADMIN) => worker.fetch(new Request("http://x/api/routes/bulk_delete", {
  method: "POST", headers, body: typeof body === "string" ? body : JSON.stringify(body),
}), authed({ DB: db }));

test("admin bulk_delete binds one placeholder per distinct id", async () => {
  const db = writeDB();
  const res = await bulk({ ids: [3, 4, 4] }, db);
  assert.deepEqual(await res.json(), { ok: true });
  assert.equal(db.calls[0].sql, "DELETE FROM Routes WHERE RouteID IN (?,?)");
  assert.deepEqual(db.calls[0].args, [3, 4]);
});

test("bulk_delete rejects invalid bodies with 400 and no write", async () => {
  const big = Array.from({ length: 1001 }, (_, i) => i + 1);
  const bodies = ["nope", "[]", "null", {}, { ids: [] }, { ids: "1" }, { ids: [1, "2"] }, { ids: [1.5] },
    { ids: [0] }, { ids: [-1] }, { ids: [null] }, { ids: big }];
  for (const b of bodies) {
    const db = writeDB();
    const res = await bulk(b, db);
    assert.equal(res.status, 400, JSON.stringify(b).slice(0, 40));
    assert.ok((await res.json()).error);
    assert.equal(db.calls.length, 0);
  }
});

test("bulk_delete accepts exactly 1000 ids", async () => {
  const db = writeDB();
  const res = await bulk({ ids: Array.from({ length: 1000 }, (_, i) => i + 1) }, db);
  assert.equal(res.status, 200);
  assert.equal(db.calls[0].args.length, 1000);
});

test("customer bulk_delete is one all-or-nothing statement scoped to their customer", async () => {
  const db = writeDB();
  const res = await bulk({ ids: [3, 4, 4] }, db, await userCookie(7));
  assert.equal(res.status, 200);
  assert.equal(db.calls.length, 1);
  assert.equal(db.calls[0].sql, "DELETE FROM Routes WHERE RouteID IN (?,?) AND " +
    "(SELECT COUNT(*) FROM Routes WHERE CustomerID=? AND RouteID IN (?,?))=?");
  assert.deepEqual(db.calls[0].args, [3, 4, 7, 3, 4, 2]);
});

test("customer B cannot bulk delete customer A's routes: 404, same as unknown", async () => {
  for (const cid of [8, null]) {
    const db = writeDB({ changes: 0 });
    const res = await bulk({ ids: [3, 4] }, db, await userCookie(cid));
    assert.equal(res.status, 404);
    assert.deepEqual(await res.json(), { error: "not found" });
    if (cid === null) assert.equal(db.calls.length, 0);
  }
});

test("bulk_delete maps a DB failure to 503", async () => {
  const res = await bulk({ ids: [1] }, writeDB({ fail: new Error("boom") }));
  assert.equal(res.status, 503);
});

const exportRows = [
  { RouteID: 1, Origin: "A,B", Destination: 'say "hi"', Airlines: "=SUM(1)", Cabins: "+1", FareTypes: "-x", FlightType: "@a" },
  { RouteID: 2, Origin: "line\nbreak", Destination: null, Airlines: "ok", FlightType: 3 },
];
const exp = (q, db, headers = ADMIN) =>
  worker.fetch(new Request("http://x/api/export" + q, { headers }), authed({ DB: db }));

test("export returns CSV attachment with COLS header and escaped, formula-safe rows", async () => {
  const db = fakeDB(exportRows);
  const res = await exp("?customer_id=7&version=V1", db);
  assert.equal(res.status, 200);
  assert.match(res.headers.get("Content-Type"), /^text\/csv/);
  assert.equal(res.headers.get("Content-Disposition"), "attachment; filename=routes.csv");
  const text = await res.text();
  assert.ok(text.startsWith(COLS.join(",") + "\r\n"));
  assert.ok(text.includes(`"A,B","say ""hi""",'=SUM(1),'+1,'-x,`));
  assert.ok(text.includes(`"line\nbreak",,ok,`));
  assert.deepEqual(db.args, ["7", "V1"]);
  assert.match(db.sql, /WHERE CustomerID=\? AND SourceSet=\? ORDER BY RouteID/);
});

test("export requires customer_id and version", async () => {
  for (const q of ["", "?customer_id=7", "?version=V1"]) {
    const res = await exp(q, fakeDB([]));
    assert.equal(res.status, 400);
    assert.ok((await res.json()).error);
  }
});

test("export refuses another customer with 404 and no query", async () => {
  const db = fakeDB(exportRows);
  const res = await exp("?customer_id=7&version=V1", db, await userCookie(8));
  assert.equal(res.status, 404);
  assert.equal(db.sql, null);
});

test("export lets a customer export their own and maps DB failure to 503", async () => {
  assert.equal((await exp("?customer_id=8&version=V1", fakeDB([]), await userCookie(8))).status, 200);
  assert.equal((await exp("?customer_id=8&version=V1", fakeDB([], true), await userCookie(8))).status, 503);
});

const HIDDEN = ["a​b", "a‮b", "a⁠b", "a﻿b", "a\u0000b", "a\tb", "a\nb", "a b", "ab"];

test("customer names with hidden characters are rejected, lookalikes stored in NFKC form", async () => {
  for (const name of HIDDEN) {
    const db = writeDB();
    assert.equal((await send("POST", "/api/customers", { name }, { DB: db })).status, 400);
    assert.equal(db.calls.length, 0);
  }
  const db = writeDB();
  assert.equal((await send("POST", "/api/customers", { name: "ＡＣＭＥ" }, { DB: db })).status, 200);
  assert.deepEqual(db.calls[0].args, ["ACME"]);
});

test("route text with hidden characters is rejected, lookalikes stored in NFKC form", async () => {
  for (const bad of HIDDEN) {
    const db = writeDB();
    assert.equal((await postRoute(routeBody({ Airlines: bad }), db)).status, 400);
    assert.equal(db.calls.length, 0);
    const res = await worker.fetch(new Request("http://x/api/routes/1", {
      method: "PUT", headers: ADMIN, body: JSON.stringify(routeBody({ GdsIds: bad })) }), authed({ DB: db }));
    assert.equal(res.status, 400);
  }
  const db = writeDB();
  assert.equal((await postRoute(routeBody({ Origin: "ＬＨＲ" }), db)).status, 200);
  assert.equal(db.calls[0].args[0], "LHR");
});

test("a route for a customer that does not exist is refused with 404 and no write", async () => {
  const db = writeDB({ quota: { known: 0, n: 0 } });
  const res = await postRoute(routeBody({ CustomerID: 999 }), db);
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "customer not found" });
  assert.equal(db.calls.length, 0);
  assert.deepEqual(db.lookups[0].args, [999, 999]);
});

test("a customer at the route limit gets 409 and no write", async () => {
  const db = writeDB({ quota: { known: 1, n: MAX_ROUTES_PER_CUSTOMER } });
  const res = await postRoute(routeBody(), db);
  assert.equal(res.status, 409);
  assert.match((await res.json()).error, /route limit/);
  assert.equal(db.calls.length, 0);
});

test("route text longer than MAX_TEXT is refused on add and update", async () => {
  const long = routeBody({ Origin: "L".repeat(MAX_TEXT + 1) });
  const db = writeDB();
  assert.equal((await postRoute(long, db)).status, 400);
  const put = await worker.fetch(new Request("http://x/api/routes/3", { method: "PUT", headers: ADMIN, body: JSON.stringify(long) }),
    authed({ DB: db }));
  assert.equal(put.status, 400);
  assert.equal(db.calls.length, 0);
  assert.equal((await postRoute(routeBody({ Origin: "L".repeat(MAX_TEXT) }), writeDB())).status, 200);
});

test("a write body over MAX_BODY is refused with 413 before any D1 call", async () => {
  const db = writeDB();
  const res = await postRoute(routeBody({ Airlines: "A".repeat(MAX_BODY) }), db);
  assert.equal(res.status, 413);
  assert.deepEqual(await res.json(), { error: "request too large" });
  assert.equal(db.calls.length + db.lookups.length, 0);
  const lying = await worker.fetch(new Request("http://x/api/routes", { method: "POST",
    headers: { ...ADMIN, "Content-Length": String(MAX_BODY + 1) }, body: "{}" }), authed({ DB: writeDB() }));
  assert.equal(lying.status, 413);
});
