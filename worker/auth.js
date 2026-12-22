// Passwords and sessions with Web Crypto only (Workers have no scrypt, so PBKDF2-SHA256 is used).
export const ITERATIONS = 100_000; // the most Workers allow
export const SESSION_SECONDS = 8 * 3600;
const enc = new TextEncoder();
const b64 = (bytes) => btoa(String.fromCharCode(...bytes));
const unb64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const b64u = (bytes) => b64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64u = (s) => unb64(s.replace(/-/g, "+").replace(/_/g, "/"));

async function derive(password, salt, iterations) {
  const key = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations }, key, 256));
}

export async function hashPassword(password, salt = crypto.getRandomValues(new Uint8Array(16)), iterations = ITERATIONS) {
  return ["pbkdf2-sha256", iterations, b64(salt), b64(await derive(password, salt, iterations))].join("$");
}

function same(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

// Format: pbkdf2-sha256$iterations$salt$hash. Anything malformed, or with a cost above the limit, is just false.
export async function verifyPassword(stored, password) {
  try {
    const [kind, count, salt, hash] = String(stored).split("$");
    const iterations = Number(count);
    if (kind !== "pbkdf2-sha256" || !Number.isInteger(iterations) || iterations < 1 || iterations > ITERATIONS) return false;
    return same(await derive(password, unb64(salt), iterations), unb64(hash));
  } catch {
    return false;
  }
}

const hmacKey = (secret, usage) =>
  crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [usage]);

// A session is base64url(claims JSON with iat in ms and exp in s).base64url(HMAC-SHA256). Claims are signed, not secret.
export async function makeSession(secret, claims, ttl = SESSION_SECONDS, now = Date.now() / 1000) {
  const body = b64u(enc.encode(JSON.stringify({ ...claims, iat: Math.floor(now * 1000), exp: Math.floor(now + ttl) })));
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", await hmacKey(secret, "sign"), enc.encode(body)));
  return `${body}.${b64u(mac)}`;
}

export async function readSession(secret, token, now = Date.now() / 1000) {
  try {
    if (!secret || typeof token !== "string") return null;
    const [body, mac, extra] = token.split(".");
    if (extra !== undefined) return null;
    if (!(await crypto.subtle.verify("HMAC", await hmacKey(secret, "verify"), unb64u(mac), enc.encode(body)))) return null;
    const claims = JSON.parse(new TextDecoder().decode(unb64u(body)));
    return claims.exp > now ? claims : null;
  } catch {
    return null;
  }
}
