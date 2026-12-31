// Edge rate limiting with Cloudflare's Rate Limiting bindings (wrangler.jsonc "ratelimits"). It runs before the
// session check and before any D1 query. Counters are per Cloudflare location and approximate, so the D1 limits in
// login.js stay as the exact backstop. A missing or failing binding never blocks a request.
export const EDGE_PERIOD = 60; // seconds; the binding's period in wrangler.jsonc (10 or 60 are the only allowed values)

// Returns true when the request is over the limit of the named binding.
export async function overEdgeLimit(env, binding, request) {
  const limiter = env[binding];
  if (!limiter) return false;
  try {
    const { success } = await limiter.limit({ key: `ip:${request.headers.get("CF-Connecting-IP") || "unknown"}` });
    return !success;
  } catch (err) {
    console.error("edge limiter unavailable:", err.message);
    return false;
  }
}
