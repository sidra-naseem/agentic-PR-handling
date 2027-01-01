// Login, logout, rate limit and audit for the Worker. Mirrors the Flask app (app.py, auth.py).
import { clean } from "./textsafe.js";
import { SESSION_SECONDS, hashPassword, makeSession, verifyPassword } from "./auth.js";

const MAX_FAILS = 5; // per IP
const EMAIL_MAX_FAILS = 50; // per email from any IP: stops spread-out guessing, but 5 bad tries cannot lock a user out
const WINDOW = 15 * 60;
const MAX_PASSWORD = 128;
const json = (body, status = 200, headers = {}) => Response.json(body, { status, headers });
const cookie = (value, age) => `session=${value}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${age}`;
const all = async (env, sql, args = []) => (await env.DB.prepare(sql).bind(...args).all()).results;
const run = (env, sql, args = []) => env.DB.prepare(sql).bind(...args).run();
let dummy; // hashed once, so an unknown email costs the same as a wrong password

export const who = (c) => ({ email: c.email, isAdmin: !!c.admin, customerId: c.cid ?? null });

async function audit(env, event, outcome, email, ip) {
  console.log(`auth event=${event} outcome=${outcome} ip=${ip}`);
  try {
    await run(env, "INSERT INTO AuthEvents(Email, IP, Event, Outcome) VALUES (?, ?, ?, ?)",
      [typeof email === "string" ? email.trim().slice(0, 254) : null, ip, event, outcome]);
  } catch (err) {
    console.error("auth audit write failed:", err.message);
  }
}

async function blockedFor(env, keys) {
  const now = Date.now() / 1000;
  let wait = 0;
  for (const key of keys) {
    const rows = await all(env, "SELECT At FROM LoginFailures WHERE Key=? AND At>? ORDER BY At", [key, now - WINDOW]);
    const limit = key.startsWith("email:") ? EMAIL_MAX_FAILS : MAX_FAILS;
    if (rows.length >= limit) wait = Math.max(wait, Math.ceil(rows[rows.length - limit].At + WINDOW - now));
  }
  return wait;
}

async function recordFailure(env, keys) {
  const now = Date.now() / 1000;
  await run(env, "DELETE FROM LoginFailures WHERE At<=?", [now - WINDOW]);
  for (const key of keys) await run(env, "INSERT INTO LoginFailures(Key, At) VALUES (?, ?)", [key, now]);
}

async function checkPassword(env, email, password) {
  const name = clean(email);
  if (name === null || typeof password !== "string" || password.length > MAX_PASSWORD) return null;
  const [user] = await all(env, "SELECT UserID, Email, PasswordHash, IsAdmin, CustomerID, SessionsRevokedAt FROM Users WHERE Email=?", [name]);
  dummy ??= await hashPassword("dummy password for equal timing");
  const good = await verifyPassword(user ? user.PasswordHash : dummy, password);
  return user && good ? user : null;
}

export async function login(request, env) {
  if (!env.SESSION_SECRET) return json({ error: "login unavailable" }, 503);
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object" || Array.isArray(body)) return json({ error: "JSON object body is required" }, 400);
  const { email, password } = body;
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const keys = [`ip:${ip}`, ...(typeof email === "string" ? [`email:${(clean(email) ?? email).trim().toLowerCase().slice(0, 254)}`] : [])];
  try {
    const wait = await blockedFor(env, keys);
    if (wait) {
      await audit(env, "login", "blocked", email, ip);
      return json({ error: "too many attempts, try again later" }, 429, { "Retry-After": String(wait) });
    }
    const user = await checkPassword(env, email, password);
    if (!user) {
      await recordFailure(env, keys);
      await audit(env, "login", "failed", email, ip);
      return json({ error: "invalid email or password" }, 401);
    }
    await run(env, "DELETE FROM LoginFailures WHERE Key=?", keys.slice(1));
    await audit(env, "login", "ok", user.Email, ip);
    // Issued after the last revocation, even within the same millisecond as a logout.
    const iat = Math.max(Date.now(), (user.SessionsRevokedAt || 0) + 1);
    const claims = { uid: user.UserID, email: user.Email, admin: user.IsAdmin ? 1 : 0, cid: user.CustomerID, iat };
    const token = await makeSession(env.SESSION_SECRET, claims);
    return json(who(claims), 200, { "Set-Cookie": cookie(token, SESSION_SECONDS) });
  } catch (err) {
    console.error("login failed:", err.message);
    return json({ error: "database unavailable" }, 503);
  }
}

export const WRITE_LIMIT = 120; // data changes per user per minute; mirrors auth.py
export const WRITE_WINDOW = 60;

// Counts one hit on key; seconds to wait if it already has `limit` hits in the last `window` seconds, else 0.
export async function rateWait(env, key, limit, window) {
  const now = Date.now() / 1000;
  await run(env, "DELETE FROM RateHits WHERE At<=?", [now - 3600]);
  const rows = await all(env, "SELECT At FROM RateHits WHERE Key=? AND At>? ORDER BY At", [key, now - window]);
  if (rows.length >= limit) return Math.ceil(rows[0].At + window - now);
  await run(env, "INSERT INTO RateHits(Key, At) VALUES (?, ?)", [key, now]);
  return 0;
}

// Re-reads the user on every request, so a deleted user, a changed role or a revoked session takes effect at once.
// Returns the session as the database sees it, or null. Throws if D1 is down (the caller answers 503).
export async function currentUser(env, claims) {
  if (!Number.isInteger(claims.uid)) return null;
  const [u] = await all(env, "SELECT Email, IsAdmin, CustomerID, SessionsRevokedAt FROM Users WHERE UserID=?", [claims.uid]);
  if (!u || (u.SessionsRevokedAt > 0 && (claims.iat ?? 0) <= u.SessionsRevokedAt)) return null;
  return { email: u.Email, admin: u.IsAdmin ? 1 : 0, cid: u.CustomerID };
}

// Logging out ends every session of that user: sessions issued up to now stop working.
// One AuthEvents row for a successful data change: who, and what was touched (ids and counts only, never row content).
export const auditChange = (env, email, event, detail, ip) => audit(env, event, `ok ${detail}`, email, ip);

export async function logout(request, env, claims) {
  if (!(request.headers.get("content-type") || "").includes("application/json")) return json({ error: "JSON content type is required" }, 415);
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (claims && Number.isInteger(claims.uid)) {
    try {
      await run(env, "UPDATE Users SET SessionsRevokedAt=? WHERE UserID=?", [Date.now(), claims.uid]);
    } catch (err) {
      console.error("logout revoke failed:", err.message);
      await audit(env, "logout", "failed", claims.email, ip);
      return json({ error: "logout could not be completed, try again" }, 503, { "Set-Cookie": cookie("", 0) });
    }
  }
  await audit(env, "logout", "ok", claims && claims.email, ip);
  return json({ ok: true }, 200, { "Set-Cookie": cookie("", 0) });
}
