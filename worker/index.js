// Cloudflare Worker: login, then read endpoints (columns, versions, customers, routes) and customer writes.
// Every /api route except login, logout and me needs a session. A user sees only their own customer; admin sees all.
import { readSession } from "./auth.js";
import { WRITE_LIMIT, WRITE_WINDOW, auditChange, currentUser, login, logout, rateWait, who } from "./login.js";
import { EDGE_PERIOD, overEdgeLimit } from "./edgelimit.js";
import { clean } from "./textsafe.js";
export const COLS = ["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "FlightType", "RequestedFlightType",
  "DayOfWeek", "ReturnDays", "MinAdvanceDays", "MaxAdvanceDays", "IncludeSemiDeferredFares",
  "IncludeAlternateRoutes", "IncludeCorporateFares", "IncludeBaggageOnlyFares",
  "IncludeInstantTicketingFares", "PassengerCountAdult", "PassengerCountYouth", "PassengerCountChild",
  "PassengerCountInfant", "IncludeAdditionalFareTypesNDCAPBL", "IncludeRestrictiveFareTypesNDCAPBL",
  "IncludeFlexibleFareTypesNDCAPBL", "IncludeDeferredFares", "GdsIds", "InstantSearchEnabled"];

const json = (body, status = 200, headers = {}) => Response.json(body, { status, headers });

async function rows(env, name, sql, params = []) {
  try {
    const { results } = await env.DB.prepare(sql).bind(...params).all();
    return results;
  } catch (err) {
    console.error(`${name} query failed:`, err.message);
    return null;
  }
}

const unavailable = () => json({ error: "database unavailable" }, 503);

export const MAX_BODY = 1_000_000; // bytes, same as Flask's MAX_CONTENT_LENGTH
export const MAX_TEXT = 200; // per route text column, same as app.py
export const MAX_ROUTES_PER_CUSTOMER = 50_000; // same as app.py

// A write body over MAX_BODY is refused before any parsing or D1 call.
async function tooLarge(request) {
  if (Number(request.headers.get("Content-Length") || 0) > MAX_BODY) return true;
  if (!request.body) return false;
  return (await request.clone().arrayBuffer()).byteLength > MAX_BODY;
}

const owns = (s, cid) => !!s.admin || (s.cid != null && String(cid) === String(s.cid));
const own = (s, sql, tail = "") => (s.admin ? [sql + tail, []] : [`${sql} WHERE CustomerID=?${tail}`, [s.cid]]);  // sql-ok: sql and tail are code constants at every call site

async function versions(env, s) {
  const [sql, args] = own(s, "SELECT DISTINCT SourceSet FROM Routes");
  const r = await rows(env, "versions", sql, args);
  return r ? json(r.map((x) => x.SourceSet)) : unavailable();
}

async function customers(env, s) {
  const [sql, args] = own(s, "SELECT * FROM Customers", " ORDER BY CustomerCache");
  const r = await rows(env, "customers", sql, args);
  return r ? json(r) : unavailable();
}

async function routes(env, params, s) {
  const cid = params.get("customer_id");
  const version = params.get("version");
  if (!cid || !version) return json({ error: "customer_id and version are required" }, 400);
  if (!owns(s, cid)) return json({ error: "not found" }, 404);
  const r = await rows(env, "routes",
    "SELECT * FROM Routes WHERE CustomerID=? AND SourceSet=? ORDER BY RouteID", [cid, version]);
  return r ? json(r) : unavailable();
}

function csvCell(v) {
  if (v == null) return "";
  let t = String(v);
  if (typeof v === "string" && /^[=+\-@]/.test(t)) t = "'" + t;
  return /[",\r\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t;
}

async function exportRoutes(env, params, s) {
  const cid = params.get("customer_id");
  const version = params.get("version");
  if (!cid || !version) return json({ error: "customer_id and version are required" }, 400);
  if (!owns(s, cid)) return json({ error: "not found" }, 404);
  const r = await rows(env, "export",
    "SELECT * FROM Routes WHERE CustomerID=? AND SourceSet=? ORDER BY RouteID", [cid, version]);
  if (!r) return unavailable();
  const lines = [COLS.join(","), ...r.map((x) => COLS.map((c) => csvCell(x[c])).join(","))];
  return new Response(lines.join("\r\n") + "\r\n", {
    headers: { "Content-Type": "text/csv", "Content-Disposition": "attachment; filename=routes.csv" },
  });
}

const bad = (msg) => json({ error: msg }, 400);

async function parseName(request) {
  let body;
  try {
    body = await request.json();
  } catch {
    return { err: bad("body must be JSON") };
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) return { err: bad("body must be an object") };
  const name = (clean(body.name) ?? "").trim();
  if (!name || name.length > 100) return { err: bad("name must be 1-100 characters") };
  return { name };
}

// Runs a customer write; maps duplicate names to 409 and other failures to 503.
async function write(fn) {
  try {
    return await fn();
  } catch (err) {
    if (/UNIQUE constraint failed/.test(err.message)) return json({ error: "customer already exists" }, 409);
    console.error("customer write failed:", err.message);
    return unavailable();
  }
}

const notFound = () => json({ error: "customer not found" }, 404);

async function addCustomer(request, env) {
  const { name, err } = await parseName(request);
  if (err) return err;
  return write(async () => {
    const r = await env.DB.prepare("INSERT INTO Customers (CustomerCache) VALUES (?)").bind(name).run();
    return json({ id: r.meta.last_row_id });
  });
}

async function renameCustomer(request, env, id) {
  const { name, err } = await parseName(request);
  if (err) return err;
  return write(async () => {
    const sql = "UPDATE Customers SET CustomerCache=? WHERE CustomerID=?";
    const r = await env.DB.prepare(sql).bind(name, id).run();
    return r.meta.changes ? json({ ok: true }) : notFound();
  });
}

async function deleteCustomer(env, id) {
  return write(async () => {
    const [, cust] = await env.DB.batch([
      env.DB.prepare("DELETE FROM Routes WHERE CustomerID=?").bind(id),
      env.DB.prepare("DELETE FROM Customers WHERE CustomerID=?").bind(id),
    ]);
    return cust.meta.changes ? json({ ok: true }) : notFound();
  });
}

const TEXT_COLS = new Set(["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "DayOfWeek", "ReturnDays",
  "GdsIds"]);
const SET_NAME = /^[A-Za-z0-9_.-]{1,32}$/; // same rule as app.py
const INSERT_ROUTE = `INSERT INTO Routes (${COLS.join(",")},CustomerID,SourceSet,SourceFile,SourceRow) ` +  // sql-ok: column names are constants
  `VALUES (${Array(COLS.length + 4).fill("?").join(",")})`;

// Route column values in COLS order, or a 400 naming the first invalid column (text: clean and at most MAX_TEXT).
function routeValues(d) {
  const vals = [];
  for (const c of COLS) {
    const v = TEXT_COLS.has(c) ? clean(d[c]) : toInt(d[c]);
    if (v == null || (TEXT_COLS.has(c) && (typeof v !== "string" || v.length > MAX_TEXT))) return { err: bad(`${c} is invalid`) };
    vals.push(v);
  }
  return { vals };
}

// Mirrors int(): integers and integer strings pass, anything else is null.
const toInt = (v) => {
  if (typeof v === "number") return Number.isSafeInteger(v) ? v : null;
  return typeof v === "string" && /^\s*[+-]?\d+\s*$/.test(v) ? Number(v) : null;
};

async function addRoute(request, env, s) {
  let d;
  try {
    d = await request.json();
  } catch {
    return bad("body must be JSON");
  }
  if (!d || typeof d !== "object" || Array.isArray(d)) return bad("body must be an object");
  if (d.CustomerID == null) return bad("CustomerID is required");
  if (d.SourceSet == null) return bad("SourceSet is required");
  if (typeof d.SourceSet !== "string" || !SET_NAME.test(d.SourceSet)) return bad("SourceSet is invalid");
  if (!owns(s, d.CustomerID)) return json({ error: "not found" }, 404);
  const { vals, err } = routeValues(d);
  if (err) return err;
  const cid = toInt(d.CustomerID);
  if (cid == null) return json({ error: "customer not found" }, 404);
  try {
    const [row] = await rows(env, "route quota",
      "SELECT (SELECT COUNT(*) FROM Customers WHERE CustomerID=?) AS known, (SELECT COUNT(*) FROM Routes WHERE CustomerID=?) AS n",
      [cid, cid]) ?? [];
    if (!row) return unavailable();
    if (!row.known) return json({ error: "customer not found" }, 404);
    if (row.n >= MAX_ROUTES_PER_CUSTOMER) return json({ error: `route limit reached (${MAX_ROUTES_PER_CUSTOMER} per customer)` }, 409);
    await env.DB.prepare(INSERT_ROUTE).bind(...vals, cid, d.SourceSet, "ui", 0).run();
  } catch (err) {
    console.error("route insert failed:", err.message);
    return unavailable();
  }
  return json({ ok: true });
}

const UPDATE_ROUTE = `UPDATE Routes SET ${COLS.map((c) => `${c}=?`).join(",")} WHERE RouteID=?`;  // sql-ok: column names are constants
const notFoundRoute = () => json({ error: "not found" }, 404);

// Runs one ownership-scoped statement; zero changed rows means unknown or foreign id (same 404).
async function ownedRouteWrite(env, s, sql, args) {
  if (!s.admin) {
    if (s.cid == null) return notFoundRoute();
    sql += " AND CustomerID=?";
    args = [...args, s.cid];
  }
  try {
    const r = await env.DB.prepare(sql).bind(...args).run();
    return r.meta.changes ? json({ ok: true }) : notFoundRoute();
  } catch (err) {
    console.error("route write failed:", err.message);
    return unavailable();
  }
}

async function updateRoute(request, env, s, id) {
  let d;
  try {
    d = await request.json();
  } catch {
    return bad("body must be JSON");
  }
  if (!d || typeof d !== "object" || Array.isArray(d)) return bad("body must be an object");
  const { vals, err } = routeValues(d);
  if (err) return err;
  return ownedRouteWrite(env, s, UPDATE_ROUTE, [...vals, id]);
}

const MAX_BULK = 1000;

// Customer users delete only when every id is theirs: the count check and the delete are one statement.
async function bulkDelete(request, env, s) {
  let d;
  try {
    d = await request.json();
  } catch {
    return bad("body must be JSON");
  }
  if (!d || typeof d !== "object" || Array.isArray(d)) return bad("body must be an object");
  const { ids } = d;
  if (!Array.isArray(ids) || !ids.length || ids.length > MAX_BULK) return bad(`ids must be 1-${MAX_BULK} integers`);
  if (!ids.every((i) => Number.isSafeInteger(i) && i > 0)) return bad("ids must be positive integers");
  const uniq = [...new Set(ids)];
  const marks = uniq.map(() => "?").join(",");
  let sql = `DELETE FROM Routes WHERE RouteID IN (${marks})`;  // sql-ok: only ? placeholders
  let args = uniq;
  if (!s.admin) {
    if (s.cid == null) return notFoundRoute();
    sql += ` AND (SELECT COUNT(*) FROM Routes WHERE CustomerID=? AND RouteID IN (${marks}))=?`;  // sql-ok: only ? placeholders
    args = [...uniq, s.cid, ...uniq, uniq.length];
  }
  try {
    const r = await env.DB.prepare(sql).bind(...args).run();
    return r.meta.changes || s.admin ? json({ ok: true }) : notFoundRoute();
  } catch (err) {
    console.error("route bulk delete failed:", err.message);
    return unavailable();
  }
}

function cookieValue(request, name) {
  const m = (request.headers.get("Cookie") || "").match(new RegExp(`(?:^|;\\s*)${name}=([^;]*)`));
  return m ? m[1] : null;
}

const SECURITY_HEADERS = {
  "Content-Security-Policy": "default-src 'self'; script-src 'self'; " +
    "style-src 'self'; base-uri 'self'; form-action 'self'; object-src 'none'; frame-ancestors 'none'",
  "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
};

async function handle(request, env) {
  const { pathname, searchParams, origin } = new URL(request.url);
  for (const binding of pathname === "/api/login" ? ["EDGE_LIMITER", "LOGIN_LIMITER"] : ["EDGE_LIMITER"]) {
    if (await overEdgeLimit(env, binding, request)) {
      return json({ error: "too many requests, try again later" }, 429, { "Retry-After": String(EDGE_PERIOD) });
    }
  }
  if (["POST", "PUT", "DELETE"].includes(request.method) && (await tooLarge(request))) {
    return json({ error: "request too large" }, 413);
  }
  const sent = request.headers.get("Origin");
  if (["POST", "PUT", "DELETE"].includes(request.method)) {
    if (sent === null && cookieValue(request, "session") !== null) return json({ error: "origin header required" }, 403);
    if (sent !== null && sent !== origin) return json({ error: "cross-origin request refused" }, 403);
  }
  if (!pathname.startsWith("/api/")) return json({ error: "not found" }, 404); // static files never reach here
  const key = `${request.method} ${pathname}`;
  if (key === "POST /api/login") return login(request, env);
  const claims = await readSession(env.SESSION_SECRET, cookieValue(request, "session"));
  if (key === "POST /api/logout") return logout(request, env, claims);
  let s = null;
  try {
    s = claims && (await currentUser(env, claims));
  } catch (err) {
    console.error("session check failed:", err.message);
    return unavailable();
  }
  if (!s) return json({ error: "login required" }, 401);
  if (key === "GET /api/me") return json(who(s));
  if (["POST", "PUT", "DELETE"].includes(request.method)) {
    try {
      const wait = await rateWait(env, `write:${claims.uid}`, WRITE_LIMIT, WRITE_WINDOW);
      if (wait) return json({ error: "too many requests, try again later" }, 429, { "Retry-After": String(wait) });
    } catch (err) {
      console.error("rate limiter unavailable:", err.message); // a limiter failure never blocks the write
    }
  }
  const copy = request.clone();
  const res = await dispatch(request, env, s, pathname, searchParams, key);
  if (res.status === 200) {
    const [event, detail] = await describe(copy, pathname, res.clone());
    if (event) await auditChange(env, s.email, event, detail, request.headers.get("CF-Connecting-IP") || "unknown");
  }
  return res;
}

// Which successful requests are audited, and the ids or counts that identify them (never row content).
async function describe(request, pathname, res) {
  const id = pathname.split("/")[3];
  const read = (r) => r.json().catch(() => ({}));
  const m = request.method;
  if (m === "POST" && pathname === "/api/customers") return ["customer_add", `id=${(await read(res)).id}`];
  if (m === "PUT" && pathname.startsWith("/api/customers/")) return ["customer_rename", `id=${id}`];
  if (m === "DELETE" && pathname.startsWith("/api/customers/")) return ["customer_delete", `id=${id}`];
  if (m === "POST" && pathname === "/api/routes") return ["route_add", `customer=${(await read(request)).CustomerID}`];
  if (m === "PUT" && pathname.startsWith("/api/routes/")) return ["route_update", `id=${id}`];
  if (m === "DELETE" && pathname.startsWith("/api/routes/")) return ["route_delete", `id=${id}`];
  if (m === "POST" && pathname === "/api/routes/bulk_delete") return ["route_bulk_delete", `count=${new Set((await read(request)).ids).size}`];
  if (m === "GET" && pathname === "/api/export") return ["export", `customer=${new URL(request.url).searchParams.get("customer_id")}`];
  return [null];
}

async function dispatch(request, env, s, pathname, searchParams, key) {
  const isCustomerWrite = pathname === "/api/customers" || /^\/api\/customers\/[^/]+$/.test(pathname);
  if (isCustomerWrite && request.method !== "GET" && !s.admin) return json({ error: "admin only" }, 403);
  if (request.method === "POST" && pathname === "/api/customers") return addCustomer(request, env);
  const m = pathname.match(/^\/api\/customers\/([^/]+)$/);
  if (m && ["PUT", "DELETE"].includes(request.method)) {
    if (!/^[1-9]\d*$/.test(m[1])) return bad("id must be a positive integer");
    const id = Number(m[1]);
    return request.method === "PUT" ? renameCustomer(request, env, id) : deleteCustomer(env, id);
  }
  if (request.method === "GET" && pathname === "/api/columns") return json(COLS);
  if (request.method === "GET" && pathname === "/api/versions") return versions(env, s);
  if (request.method === "GET" && pathname === "/api/customers") return customers(env, s);
  if (request.method === "GET" && pathname === "/api/routes") return routes(env, searchParams, s);
  if (request.method === "GET" && pathname === "/api/export") return exportRoutes(env, searchParams, s);
  if (key === "POST /api/routes") return addRoute(request, env, s);
  if (key === "POST /api/routes/bulk_delete") return bulkDelete(request, env, s);
  const rm = pathname.match(/^\/api\/routes\/([^/]+)$/);
  if (rm && ["PUT", "DELETE"].includes(request.method)) {
    if (!/^[1-9]\d*$/.test(rm[1])) return bad("id must be a positive integer");
    const id = Number(rm[1]);
    if (request.method === "PUT") return updateRoute(request, env, s, id);
    return ownedRouteWrite(env, s, "DELETE FROM Routes WHERE RouteID=?", [id]);
  }
  return json({ error: "not implemented" }, 501);
}

export default {
  async fetch(request, env) {
    // Server-generated: a client-sent id would be untrusted text in the logs.
    const id = crypto.randomUUID().replaceAll("-", "");
    let res;
    try {
      res = await handle(request, env);
    } catch (err) {
      console.error(JSON.stringify({ event: "unhandled", id, error: String(err?.message) }));
      res = json({ error: "internal error" }, 500);
    }
    const out = new Response(res.body, res);
    for (const [k, v] of Object.entries(SECURITY_HEADERS)) out.headers.set(k, v);
    out.headers.set("X-Request-ID", id);
    console.log(JSON.stringify({ method: request.method, path: new URL(request.url).pathname, status: out.status, id }));
    return out;
  },
};
