import test from "node:test";
import { createHmac } from "node:crypto";
import assert from "node:assert/strict";
import worker from "../../worker/index.js";
import { makeSession, readSession } from "../../worker/auth.js";

const SECRET = "test-only-session-secret-0123456789";
const NOW = 4_000_000_000; // seconds, far in the future so the cookies never expire in a test run
const row = (o = {}) => ({ UserID: 1, Email: "ann@example.com", IsAdmin: 0, CustomerID: 1, SessionsRevokedAt: 0, ...o });

// A fake D1 that knows the Users table by UserID and records every statement.
function fakeDB(users, { fail = false } = {}) {
  const db = { users, sql: [], audit: [] };
  db.prepare = (sql) => {
    const stmt = { args: [] };
    stmt.bind = (...a) => { stmt.args = a; db.sql.push({ sql, args: a }); return stmt; };
    stmt.all = async () => {
      if (fail) throw new Error("D1 down");
      if (/FROM Users WHERE UserID=/.test(sql)) return { results: db.users.filter((u) => u.UserID === stmt.args[0]) };
      if (/FROM Customers/.test(sql)) return { results: [{ CustomerID: 1, CustomerCache: "Acme" }] };
      return { results: [] };
    };
    stmt.run = async () => {
      if (fail) throw new Error("D1 down");
      if (/UPDATE Users SET SessionsRevokedAt=\? WHERE UserID=\?/.test(sql)) {
        for (const u of db.users) if (u.UserID === stmt.args[1]) u.SessionsRevokedAt = stmt.args[0];
      }
      if (/INSERT INTO AuthEvents/.test(sql)) db.audit.push(stmt.args);
      return { meta: { changes: 1 } };
    };
    return stmt;
  };
  return db;
}

const cookieFor = async (claims, now = NOW) => `session=${await makeSession(SECRET, claims, 3600, now)}`;
const call = (db, method, path, cookie, body) => worker.fetch(new Request("http://x" + path, {
  method, headers: { Origin: "http://x", Cookie: cookie, "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
}), { DB: db, SESSION_SECRET: SECRET });
const claims = (o = {}) => ({ uid: 1, email: "ann@example.com", admin: 0, cid: 1, ...o });
// makeSession is given seconds; its iat claim is in milliseconds.
const iatMs = NOW * 1000;

test("a session records when it was issued, in milliseconds", async () => {
  const token = await makeSession(SECRET, claims(), 3600, NOW);
  assert.equal((await readSession(SECRET, token, NOW)).iat, iatMs);
});

test("a session for an existing user passes", async () => {
  const res = await call(fakeDB([row()]), "GET", "/api/me", await cookieFor(claims()));
  assert.equal(res.status, 200);
});

test("a deleted user's cookie stops working at once", async () => {
  const res = await call(fakeDB([]), "GET", "/api/me", await cookieFor(claims()));
  assert.equal(res.status, 401);
});

test("role and customer come from the database, not from the cookie", async () => {
  const db = fakeDB([row({ IsAdmin: 0, CustomerID: 2 })]);
  const cookie = await cookieFor(claims({ admin: 1, cid: null }));
  assert.deepEqual(await (await call(db, "GET", "/api/me", cookie)).json(), { email: "ann@example.com", isAdmin: false, customerId: 2 });
  assert.equal((await call(db, "POST", "/api/customers", cookie, { name: "x" })).status, 403);
});

test("a cookie issued before the user's revocation time is refused, a later one passes", async () => {
  const db = fakeDB([row({ SessionsRevokedAt: iatMs })]);
  assert.equal((await call(db, "GET", "/api/me", await cookieFor(claims()))).status, 401);
  assert.equal((await call(db, "GET", "/api/me", await cookieFor(claims(), NOW + 1))).status, 200);
});

test("an old cookie without an issue time passes only while nothing was ever revoked", async () => {
  const noIat = async (revokedAt) => {
    const body = Buffer.from(JSON.stringify({ ...claims(), exp: NOW + 3600 })).toString("base64url");
    const mac = createHmac("sha256", SECRET).update(body).digest("base64url");
    return call(fakeDB([row({ SessionsRevokedAt: revokedAt })]), "GET", "/api/me", `session=${body}.${mac}`);
  };
  assert.equal((await noIat(0)).status, 200);
  assert.equal((await noIat(5)).status, 401);
});

test("logout revokes every session of that user, and the same cookie is then refused", async () => {
  const db = fakeDB([row(), row({ UserID: 2, Email: "bob@example.com" })]);
  const cookie = await cookieFor(claims(), Math.floor(Date.now() / 1000) - 5);
  const out = await call(db, "POST", "/api/logout", cookie, {});
  assert.equal(out.status, 200);
  assert.match(out.headers.get("set-cookie"), /Max-Age=0/);
  assert.ok(db.users[0].SessionsRevokedAt > 0 && db.users[1].SessionsRevokedAt === 0);
  assert.equal((await call(db, "GET", "/api/me", cookie)).status, 401);
});

test("logout without a session is still 200 and revokes nothing", async () => {
  const db = fakeDB([row()]);
  const res = await call(db, "POST", "/api/logout", "session=garbage", {});
  assert.equal(res.status, 200);
  assert.ok(!db.sql.some((s) => /UPDATE Users/.test(s.sql)));
});

test("if the revocation cannot be saved, logout says so and still clears the cookie", async () => {
  const db = fakeDB([row()]);
  const good = await cookieFor(claims(), Math.floor(Date.now() / 1000));
  db.prepare = ((orig) => (sql) => {
    const s = orig(sql);
    if (/UPDATE Users/.test(sql)) s.run = async () => { throw new Error("D1 down"); };
    return s;
  })(db.prepare);
  const res = await call(db, "POST", "/api/logout", good, {});
  assert.equal(res.status, 503);
  assert.match(res.headers.get("set-cookie"), /Max-Age=0/);
});

test("a database failure while checking the session is 503, never an open door", async () => {
  const res = await call(fakeDB([row()], { fail: true }), "GET", "/api/me", await cookieFor(claims()));
  assert.equal(res.status, 503);
  assert.deepEqual(await res.json(), { error: "database unavailable" });
});

test("the check uses a bound parameter and asks only for the columns it needs", async () => {
  const db = fakeDB([row()]);
  await call(db, "GET", "/api/me", await cookieFor(claims()));
  const q = db.sql.find((s) => /FROM Users/.test(s.sql));
  assert.deepEqual(q.args, [1]);
  assert.ok(!/PasswordHash/.test(q.sql));
});
