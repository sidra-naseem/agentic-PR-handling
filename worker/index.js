// Cloudflare Worker: read endpoints (columns, versions, customers, routes); the rest is not implemented yet.
export const COLS = ["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "FlightType", "RequestedFlightType",
  "DayOfWeek", "ReturnDays", "MinAdvanceDays", "MaxAdvanceDays", "IncludeSemiDeferredFares",
  "IncludeAlternateRoutes", "IncludeCorporateFares", "IncludeBaggageOnlyFares",
  "IncludeInstantTicketingFares", "PassengerCountAdult", "PassengerCountYouth", "PassengerCountChild",
  "PassengerCountInfant", "IncludeAdditionalFareTypesNDCAPBL", "IncludeRestrictiveFareTypesNDCAPBL",
  "IncludeFlexibleFareTypesNDCAPBL", "IncludeDeferredFares", "GdsIds", "InstantSearchEnabled"];

const json = (body, status = 200) => Response.json(body, { status });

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

async function versions(env) {
  const r = await rows(env, "versions", "SELECT DISTINCT SourceSet FROM Routes");
  return r ? json(r.map((x) => x.SourceSet)) : unavailable();
}

async function customers(env) {
  const r = await rows(env, "customers", "SELECT * FROM Customers ORDER BY CustomerCache");
  return r ? json(r) : unavailable();
}

async function routes(env, params) {
  const cid = params.get("customer_id");
  const version = params.get("version");
  if (!cid || !version) return json({ error: "customer_id and version are required" }, 400);
  const r = await rows(env, "routes",
    "SELECT * FROM Routes WHERE CustomerID=? AND SourceSet=? ORDER BY RouteID", [cid, version]);
  return r ? json(r) : unavailable();
}

export default {
  async fetch(request, env) {
    const { pathname, searchParams } = new URL(request.url);
    if (request.method === "GET" && pathname === "/api/columns") return json(COLS);
    if (request.method === "GET" && pathname === "/api/versions") return versions(env);
    if (request.method === "GET" && pathname === "/api/customers") return customers(env);
    if (request.method === "GET" && pathname === "/api/routes") return routes(env, searchParams);
    return json({ error: "not implemented" }, 501);
  },
};
