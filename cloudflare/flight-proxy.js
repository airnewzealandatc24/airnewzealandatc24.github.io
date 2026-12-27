const JSONBIN_BIN_ID = "6ae1812eac6210605a581731";
const JSONBIN_URL = `https://api.jsonbin.io/v3/b/${JSONBIN_BIN_ID}/latest`;
const ALLOWED_ORIGINS = new Set([
  "https://airnewzealandatc24.github.io",
  "http://127.0.0.1:8765",
  "http://localhost:8765",
]);
const PUBLIC_STATUSES = {
  available: "Available",
  claimed: "Claimed",
  pending: "Pending verification",
  completed: "Completed",
  approved: "Completed",
};

function responseHeaders(origin) {
  const headers = {
    "Cache-Control": "no-store",
    Vary: "Origin",
  };
  if (ALLOWED_ORIGINS.has(origin)) {
    headers["Access-Control-Allow-Origin"] = origin;
    headers["Access-Control-Allow-Methods"] = "GET, OPTIONS";
  }
  return headers;
}

function shortRoute(route) {
  const parts = String(route || "")
    .toUpperCase()
    .replace(/->|\u2192|-/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0]} \u2192 ${parts[parts.length - 1]}`;
  }
  return parts[0] || "Unknown route";
}

function jsonResponse(payload, status, headers) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      ...headers,
      "Content-Type": "application/json; charset=utf-8",
    },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const headers = responseHeaders(request.headers.get("Origin"));

    if (url.pathname !== "/api/flights") {
      return jsonResponse({ error: "Not found" }, 404, headers);
    }
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers });
    }
    if (request.method !== "GET") {
      return jsonResponse({ error: "Method not allowed" }, 405, headers);
    }
    if (!env.JSONBIN_ACCESS_KEY) {
      return jsonResponse({ error: "Flight data is not configured" }, 503, headers);
    }

    let response;
    try {
      response = await fetch(JSONBIN_URL, {
        headers: { "X-Access-Key": env.JSONBIN_ACCESS_KEY },
      });
    } catch (error) {
      console.error("JSONBin request failed:", error);
      return jsonResponse({ error: "Flight data is temporarily unavailable" }, 502, headers);
    }
    if (!response.ok) {
      console.error(`JSONBin returned HTTP ${response.status}`);
      return jsonResponse({ error: "Flight data is temporarily unavailable" }, 502, headers);
    }

    let record;
    try {
      const payload = await response.json();
      record = payload.record;
    } catch (error) {
      console.error("JSONBin returned invalid JSON:", error);
      return jsonResponse({ error: "Flight data is temporarily unavailable" }, 502, headers);
    }
    if (!record || typeof record.flights !== "object" || record.flights === null || Array.isArray(record.flights)) {
      return jsonResponse({ error: "Flight data has an invalid format" }, 502, headers);
    }

    const flights = [];
    for (const [flightId, flight] of Object.entries(record.flights)) {
      if (!flight || typeof flight !== "object") {
        continue;
      }
      const status = PUBLIC_STATUSES[String(flight.status || "available").toLowerCase()];
      if (!status) {
        continue;
      }
      flights.push({
        flight: String(flightId),
        route: shortRoute(flight.route),
        aircraft: String(flight.aircraft || "Unknown"),
        status,
      });
    }

    return jsonResponse(
      { flights, updatedAt: new Date().toISOString() },
      200,
      headers,
    );
  },
};
