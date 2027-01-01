import test, { mock } from "node:test";
import assert from "node:assert/strict";
import worker from "../../worker/index.js";
import { hashPassword, verifyPassword, makeSession, readSession } from "../../worker/auth.js";

const SECRET = "test-only-session-secret-0123456789";
const PW = "made-up user passphrase";
const VECTOR = "pbkdf2-sha256$100000$AAECAwQFBgcICQoLDA0ODw==$7zl1a6SQ28v518T4u5HpCbZqJkbBnXsxQRgmH5HnIpc=";
const FAST = async (pw) => hashPassword(pw, new Uint8Array(16), 1000);
const ROUTES = [{ RouteID: 1, CustomerID: 1, SourceSet: "updated" }, { RouteID: 3, CustomerID: 2, SourceSet: "other" }];
const CUSTOMERS = [{ CustomerID: 1, CustomerCache: "Acme" }, { CustomerID: 2, CustomerCache: "Beta" }];

// A fake D1 that understands just the statements the Worker's auth code uses.
function fakeDB({ users = [], failAudit = false } = {}) {
  const db = { users, failures: [], events: [], queries: [] };
  const pick = (sql, a) => {
    if (/FROM Users WHERE UserID=/.test(sql)) return users.filter((u) => u.UserID === a[0]).map((u) => ({ ...u, SessionsRevokedAt: u.SessionsRevokedAt ?? 0 }));
    if (/FROM Users WHERE Email=/.test(sql)) return users.filter((u) => u.Email.toLowerCase() === String(a[0]).toLowerCase());
    if (/FROM LoginFailures/.test(sql)) return db.failures.filter((f) => f.Key === a[0] && f.At > a[1]).sort((x, y) => x.At - y.At);
    if (/SELECT DISTINCT SourceSet/.test(sql)) return [...new Set(ROUTES.filter((r) => !a.length || r.CustomerID === a[0]).map((r) => ({ SourceSet: r.SourceSet })))];
    if (/FROM Customers/.test(sql)) return CUSTOMERS.filter((c) => !a.length || c.CustomerID === a[0]);
    if (/FROM Routes/.test(sql)) return ROUTES.filter((r) => r.CustomerID === Number(a[0]) && r.SourceSet === a[1]);
    return [];
  };
  const exec = (sql, a) => {
    if (/DELETE FROM LoginFailures WHERE At<=/.test(sql)) db.failures = db.failures.filter((f) => f.At > a[0]);
    else if (/INSERT INTO LoginFailures/.test(sql)) db.failures.push({ Key: a[0], At: a[1] });
    else if (/DELETE FROM LoginFailures WHERE Key=/.test(sql)) db.failures = db.failures.filter((f) => f.Key !== a[0]);
    else if (/INSERT INTO AuthEvents/.test(sql)) {
      if (failAudit) throw new Error("no such table: AuthEvents");
      db.events.push({ Email: a[0], IP: a[1], Event: a[2], Outcome: a[3] });
    }
  };
  db.prepare = (sql) => {
    const stmt = { sql, args: [] };
    stmt.bind = (...a) => { stmt.args = a; db.queries.push(stmt); return stmt; };
    stmt.all = async () => ({ results: pick(sql, stmt.args) });
    stmt.run = async () => { exec(sql, stmt.args); return { meta: { changes: 1, last_row_id: 1 } }; };
    return stmt;
  };
  return db;
}

const ann = async () => ({ UserID: 1, Email: "ann@example.com", PasswordHash: await FAST(PW), IsAdmin: 0, CustomerID: 1 });
const boss = async () => ({ UserID: 2, Email: "boss@example.com", PasswordHash: await FAST(PW), IsAdmin: 1, CustomerID: null });
const setup = async () => ({ DB: fakeDB({ users: [await ann(), await boss()] }), SESSION_SECRET: SECRET });

const call = (env, method, path, { body, cookie, ip = "1.1.1.1", type = "application/json" } = {}) => {
  const headers = { "CF-Connecting-IP": ip, Origin: "http://x" };
  if (cookie) headers.Cookie = cookie;
  const init = { method, headers };
  if (body !== undefined) { init.body = typeof body === "string" ? body : JSON.stringify(body); headers["Content-Type"] = type; }
  return worker.fetch(new Request("http://x" + path, init), env);
};
const login = (env, email = "ann@example.com", password = PW, opts = {}) => call(env, "POST", "/api/login", { body: { email, password }, ...opts });
const cookieOf = (res) => res.headers.get("set-cookie").split(";")[0];

test("password hash is salted, hides the password and verifies", async () => {
  const a = await hashPassword(PW), b = await hashPassword(PW);
  assert.notEqual(a, b);
  assert.ok(!a.includes(PW) && a.startsWith("pbkdf2-sha256$100000$"));
  assert.equal(await verifyPassword(a, PW), true);
  assert.equal(await verifyPassword(a, PW + "x"), false);
});

test("a hash made by the Python side verifies (shared test vector)", async () => {
  assert.equal(await verifyPassword(VECTOR, "made-up vector passphrase"), true);
  assert.equal(await verifyPassword(VECTOR, "wrong"), false);
});

test("malformed or oversized-cost hashes never verify", async () => {
  for (const bad of ["", "nope", "pbkdf2-sha256$1$x", "pbkdf2-sha256$999999999$AAAA$AAAA", "scrypt:32768:8:1$a$b", null, undefined])
    assert.equal(await verifyPassword(bad, PW), false);
});

test("sessions verify, expire, and reject tampering or another secret", async () => {
  const t = await makeSession(SECRET, { uid: 1 }, 100, 1000);
  assert.equal((await readSession(SECRET, t, 1050)).uid, 1);
  assert.equal(await readSession(SECRET, t, 1101), null);
  assert.equal(await readSession("another-secret", t, 1050), null);
  const [body, mac] = t.split(".");
  const forged = Buffer.from(JSON.stringify({ uid: 1, admin: 1, exp: 9e9 })).toString("base64url");
  for (const bad of [`${forged}.${mac}`, `${body}.AAAA`, "garbage", "", `${t}.x`, null]) assert.equal(await readSession(SECRET, bad, 1050), null);
});

test("good login returns the user, sets a safe cookie and never returns secrets", async () => {
  const env = await setup();
  const res = await login(env, "ANN@example.com");
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { email: "ann@example.com", isAdmin: false, customerId: 1 });
  const c = res.headers.get("set-cookie");
  for (const part of ["HttpOnly", "Secure", "SameSite=Lax", "Path=/", "Max-Age=28800"]) assert.ok(c.includes(part), part);
  assert.ok(!c.includes(PW));
  const me = await call(env, "GET", "/api/me", { cookie: cookieOf(res) });
  assert.deepEqual(await me.json(), { email: "ann@example.com", isAdmin: false, customerId: 1 });
});

test("wrong password and unknown email look identical", async () => {
  const env = await setup();
  const a = await login(env, "ann@example.com", "wrong passphrase!"), b = await login(env, "nobody@example.com");
  assert.equal(a.status, 401);
  assert.equal(b.status, 401);
  assert.equal(await a.text(), await b.text());
});

test("SQL in the email is only ever a bound parameter", async () => {
  const env = await setup();
  const payload = "x'); DROP TABLE Users;--";
  assert.equal((await login(env, payload)).status, 401);
  const q = env.DB.queries.find((s) => /FROM Users/.test(s.sql));
  assert.ok(!q.sql.includes("DROP") && q.args[0] === payload);
});

test("odd bodies and passwords are refused", async () => {
  const env = await setup();
  for (const body of ["not json", "[1]", "null"]) assert.equal((await call(env, "POST", "/api/login", { body })).status, 400);
  for (const pw of [null, 123456789012, "", "x".repeat(5000), ["a"]]) assert.equal((await login(env, "ann@example.com", pw)).status, 401);
});

test("login says unavailable when the session secret is not configured", async () => {
  const env = await setup();
  delete env.SESSION_SECRET;
  assert.equal((await login(env)).status, 503);
});

test("logout needs a JSON content type and clears the cookie", async () => {
  const env = await setup();
  assert.equal((await call(env, "POST", "/api/logout", { body: "x=1", type: "text/plain" })).status, 415);
  const res = await call(env, "POST", "/api/logout", { body: {} });
  assert.equal(res.status, 200);
  assert.ok(res.headers.get("set-cookie").includes("Max-Age=0"));
});

test("every other API route is 401 without a session, with a bad one, or when expired", async () => {
  const env = await setup();
  const old = await makeSession(SECRET, { uid: 1, admin: 1 }, 10, 1000);
  const routes = [["GET", "/api/columns"], ["GET", "/api/versions"], ["GET", "/api/customers"], ["GET", "/api/routes?customer_id=1&version=updated"],
    ["POST", "/api/customers"], ["PUT", "/api/customers/1"], ["DELETE", "/api/customers/1"], ["POST", "/api/routes"], ["GET", "/api/nothing"]];
  for (const [m, p] of routes) for (const cookie of [undefined, "session=junk", `session=${old}`]) {
    const res = await call(env, m, p, { cookie, body: m === "GET" ? undefined : {} });
    assert.equal(res.status, 401, `${m} ${p}`);
    assert.deepEqual(await res.json(), { error: "login required" });
  }
});

const as = async (env, who = "ann@example.com") => cookieOf(await login(env, who, PW, { ip: "9.9.9.9" }));

test("a user sees only their own customer and sets", async () => {
  const env = await setup();
  const c = await as(env);
  assert.deepEqual((await (await call(env, "GET", "/api/customers", { cookie: c })).json()).map((x) => x.CustomerID), [1]);
  assert.deepEqual(await (await call(env, "GET", "/api/versions", { cookie: c })).json(), ["updated"]);
  const admin = await as(env, "boss@example.com");
  assert.equal((await (await call(env, "GET", "/api/customers", { cookie: admin })).json()).length, 2);
  assert.equal((await (await call(env, "GET", "/api/versions", { cookie: admin })).json()).length, 2);
});

test("a user reads their own routes; foreign and unknown customers give the same 404", async () => {
  const env = await setup();
  const c = await as(env);
  assert.equal((await call(env, "GET", "/api/routes?customer_id=1&version=updated", { cookie: c })).status, 200);
  const a = await call(env, "GET", "/api/routes?customer_id=2&version=other", { cookie: c });
  const b = await call(env, "GET", "/api/routes?customer_id=999&version=other", { cookie: c });
  assert.equal(a.status, 404);
  assert.equal(b.status, 404);
  assert.equal(await a.text(), await b.text());
  for (const id of ["01", "1 ", "1.0", "-1", "1 OR 1=1"])
    assert.notEqual((await call(env, "GET", `/api/routes?customer_id=${encodeURIComponent(id)}&version=updated`, { cookie: c })).status, 200, id);
  const admin = await as(env, "boss@example.com");
  assert.equal((await call(env, "GET", "/api/routes?customer_id=2&version=other", { cookie: admin })).status, 200);
});

test("customer writes are admin only", async () => {
  const env = await setup();
  const c = await as(env);
  for (const [m, p] of [["POST", "/api/customers"], ["PUT", "/api/customers/1"], ["DELETE", "/api/customers/1"]])
    assert.equal((await call(env, m, p, { cookie: c, body: { name: "x" } })).status, 403, `${m} ${p}`);
});

test("five failures block that IP even with the right password, not the user elsewhere, then clear after the window", async () => {
  const env = await setup();
  let now = 2_000_000_000_000;
  const t = mock.method(Date, "now", () => now);
  try {
    for (let i = 0; i < 5; i++) assert.equal((await login(env, "ann@example.com", "wrong passphrase!", { ip: "5.5.5.5" })).status, 401);
    const blocked = await login(env, "ann@example.com", PW, { ip: "5.5.5.5" });
    assert.equal(blocked.status, 429);
    assert.ok(Number(blocked.headers.get("retry-after")) > 0 && Number(blocked.headers.get("retry-after")) <= 900);
    assert.equal((await login(env, "boss@example.com", PW, { ip: "5.5.5.5" })).status, 429);
    assert.equal((await login(env, "boss@example.com", PW, { ip: "6.6.6.6" })).status, 200);
    assert.equal((await login(env, "ann@example.com", PW, { ip: "6.6.6.6" })).status, 200);
    now += 901_000;
    assert.equal((await login(env, "ann@example.com", PW, { ip: "5.5.5.5" })).status, 200);
  } finally { t.mock.restore(); }
});

test("fifty failures for one email spread over many IPs lock that email everywhere", async () => {
  const env = await setup();
  const t = mock.method(Date, "now", () => 2_000_000_000_000);
  try {
    for (let i = 0; i < 50; i++) {
      assert.equal((await login(env, "ann@example.com", "wrong passphrase!", { ip: `7.0.${Math.floor(i / 5)}.1` })).status, 401);
    }
    assert.equal((await login(env, "ann@example.com", PW, { ip: "8.8.8.8" })).status, 429);
    assert.equal((await login(env, "boss@example.com", PW, { ip: "8.8.8.8" })).status, 200);
  } finally { t.mock.restore(); }
});

test("success clears that email's counter but not the IP's", async () => {
  const env = await setup();
  for (let i = 0; i < 4; i++) await login(env, "ann@example.com", "wrong passphrase!", { ip: "7.7.7.7" });
  assert.equal((await login(env, "ann@example.com", PW, { ip: "8.8.8.8" })).status, 200);
  assert.ok(!env.DB.failures.some((f) => f.Key === "email:ann@example.com"));
  assert.equal(env.DB.failures.filter((f) => f.Key === "ip:7.7.7.7").length, 4);
});

test("audit rows are written without secrets, and an audit failure does not break login", async () => {
  const env = await setup();
  await login(env, "ann@example.com", "a distinctive secret guess 9137");
  await login(env);
  assert.deepEqual(env.DB.events.map((e) => [e.Event, e.Outcome, e.Email]), [["login", "failed", "ann@example.com"], ["login", "ok", "ann@example.com"]]);
  assert.ok(!JSON.stringify(env.DB.events).includes("secret guess") && !JSON.stringify(env.DB.events).includes("pbkdf2"));
  const broken = { DB: fakeDB({ users: [await ann()], failAudit: true }), SESSION_SECRET: SECRET };
  assert.equal((await login(broken)).status, 200);
});

test("a database failure on login is 503, not a login", async () => {
  const env = { DB: { prepare: () => { throw new Error("boom"); } }, SESSION_SECRET: SECRET };
  assert.equal((await login(env)).status, 503);
});

test("login treats a lookalike email as the same account", async () => {
  const env = await setup();
  const res = await login(env, "ａｎｎ@example.com");
  assert.equal(res.status, 200);
  assert.equal((await res.json()).email, "ann@example.com");
});

test("login refuses an email with hidden characters and still counts the failure", async () => {
  const env = await setup();
  for (const email of ["ann@example.com​", "ann@example.com‮", "ann\u0000@example.com"]) {
    assert.equal((await login(env, email)).status, 401);
  }
  assert.equal(env.DB.failures.length, 6); // ip and email key for each of the three
});

test("a login in the same millisecond as a logout gets a session issued after the revocation", async () => {
  const env = await setup();
  const t = mock.method(Date, "now", () => 2_000_000_000_000);
  try {
    const first = cookieOf(await login(env));
    assert.equal((await call(env, "POST", "/api/logout", { cookie: first, body: {} })).status, 200);
    const ann = env.DB.users.find((u) => u.Email === "ann@example.com");
    ann.SessionsRevokedAt = 2_000_000_000_000;
    const again = cookieOf(await login(env));
    assert.equal((await call(env, "GET", "/api/me", { cookie: again })).status, 200);
    assert.equal((await call(env, "GET", "/api/me", { cookie: first })).status, 401);
  } finally { t.mock.restore(); }
});
