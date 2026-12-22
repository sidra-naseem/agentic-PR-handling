// Login, logout, rate limit and audit for the Worker. Mirrors the Flask app (app.py, auth.py).
import { clean } from "./textsafe.js";
import { SESSION_SECONDS, hashPassword, makeSession, verifyPassword } from "./auth.js";

const MAX_FAILS = 5;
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
    if (rows.length >= MAX_FAILS) wait = Math.max(wait, Math.ceil(rows[0].At + WINDOW - now));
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
  const [user] = await all(env, "SELECT UserID, Email, PasswordHash, IsAdmin, CustomerID FROM Users WHERE Email=?", [name]);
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
    const claims = { uid: user.UserID, email: user.Email, admin: user.IsAdmin ? 1 : 0, cid: user.CustomerID };
    const token = await makeSession(env.SESSION_SECRET, claims);
    return json(who(claims), 200, { "Set-Cookie": cookie(token, SESSION_SECONDS) });
  } catch (err) {
    console.error("login failed:", err.message);
    return json({ error: "database unavailable" }, 503);
  }
}

export async function logout(request, env, session) {
  if (!(request.headers.get("content-type") || "").includes("application/json")) return json({ error: "JSON content type is required" }, 415);
  await audit(env, "logout", "ok", session && session.email, request.headers.get("CF-Connecting-IP") || "unknown");
  return json({ ok: true }, 200, { "Set-Cookie": cookie("", 0) });
}
