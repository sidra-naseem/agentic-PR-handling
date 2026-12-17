// Cloudflare Worker skeleton: /api/columns and /api/versions; the rest is not implemented yet.
export const COLS = ["Origin", "Destination", "Airlines", "Cabins", "FareTypes", "FlightType", "RequestedFlightType",
  "DayOfWeek", "ReturnDays", "MinAdvanceDays", "MaxAdvanceDays", "IncludeSemiDeferredFares",
  "IncludeAlternateRoutes", "IncludeCorporateFares", "IncludeBaggageOnlyFares",
  "IncludeInstantTicketingFares", "PassengerCountAdult", "PassengerCountYouth", "PassengerCountChild",
  "PassengerCountInfant", "IncludeAdditionalFareTypesNDCAPBL", "IncludeRestrictiveFareTypesNDCAPBL",
  "IncludeFlexibleFareTypesNDCAPBL", "IncludeDeferredFares", "GdsIds", "InstantSearchEnabled"];

const json = (body, status = 200) => Response.json(body, { status });

async function versions(env) {
  try {
    const { results } = await env.DB.prepare("SELECT DISTINCT SourceSet FROM Routes").all();
    return json(results.map((r) => r.SourceSet));
  } catch (err) {
    console.error("versions query failed:", err.message);
    return json({ error: "database unavailable" }, 503);
  }
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    if (request.method === "GET" && pathname === "/api/columns") return json(COLS);
    if (request.method === "GET" && pathname === "/api/versions") return versions(env);
    return json({ error: "not implemented" }, 501);
  },
};
