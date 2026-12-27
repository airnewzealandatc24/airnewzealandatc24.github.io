const JSONBIN_BIN_ID = "6ae1812eac6210605a581731";
const JSONBIN_URL = `https://api.jsonbin.io/v3/b/${JSONBIN_BIN_ID}/latest`;
const FLIGHT_CACHE_TTL_SECONDS = 300;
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

function cacheRequest(request) {
  return new Request(new URL("/__flight-data-cache", request.url));
}

async function getCachedFlights(request) {
  try {
    const cached = await caches.default.match(cacheRequest(request));
    if (!cached) {
      return null;
    }

    const entry = await cached.json();
    if (
      Date.now() - entry.savedAt > FLIGHT_CACHE_TTL_SECONDS * 1000 ||
      !Array.isArray(entry.payload?.flights)
    ) {
      return null;
    }
    return entry.payload;
  } catch (error) {
    console.error("Could not read the flight cache:", error);
    return null;
  }
}

async function saveCachedFlights(request, payload) {
  try {
    await caches.default.put(
      cacheRequest(request),
      new Response(JSON.stringify({ savedAt: Date.now(), payload }), {
        headers: {
          "Cache-Control": `public, max-age=${FLIGHT_CACHE_TTL_SECONDS}`,
          "Content-Type": "application/json; charset=utf-8",
        },
      }),
    );
  } catch (error) {
    console.error("Could not save the flight cache:", error);
  }
}

function unavailableResponse(headers, cachedFlights) {
  if (cachedFlights) {
    return jsonResponse({ ...cachedFlights, stale: true }, 200, headers);
  }
  return jsonResponse(
    { error: "Flight data is temporarily unavailable" },
    502,
    headers,
  );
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

    const cachedFlights = await getCachedFlights(request);
    let response;
    try {
      response = await fetch(JSONBIN_URL, {
        headers: { "X-Access-Key": env.JSONBIN_ACCESS_KEY },
      });
    } catch (error) {
      console.error("JSONBin request failed:", error);
      return unavailableResponse(headers, cachedFlights);
    }
    if (!response.ok) {
      console.error(`JSONBin returned HTTP ${response.status}`);
      return unavailableResponse(headers, cachedFlights);
    }

    let record;
    try {
      const payload = await response.json();
      record = payload.record;
    } catch (error) {
      console.error("JSONBin returned invalid JSON:", error);
      return unavailableResponse(headers, cachedFlights);
    }
    if (!record || typeof record.flights !== "object" || record.flights === null || Array.isArray(record.flights)) {
      return unavailableResponse(headers, cachedFlights);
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

    const flightPayload = { flights, updatedAt: new Date().toISOString() };
    await saveCachedFlights(request, flightPayload);
    return jsonResponse(flightPayload, 200, headers);
  },
};
