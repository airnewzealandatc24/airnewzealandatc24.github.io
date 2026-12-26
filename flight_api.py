import os
from datetime import datetime, timezone
from typing import Callable

from aiohttp import web


ALLOWED_ORIGINS = {
    origin.strip()
    for origin in os.getenv(
        "FLIGHT_API_ALLOWED_ORIGINS",
        "https://airnewzealandatc24.github.io,http://127.0.0.1:8765,http://localhost:8765",
    ).split(",")
    if origin.strip()
}

PUBLIC_STATUSES = {
    "available": "Available",
    "claimed": "Claimed",
    "pending": "Pending verification",
    "completed": "Completed",
    "approved": "Completed",
}


def _short_route(route: str) -> str:
    parts = (
        route.upper()
        .replace("->", " ")
        .replace("→", " ")
        .replace("-", " ")
        .split()
    )
    if len(parts) >= 2:
        return f"{parts[0]} → {parts[-1]}"
    return route.upper().strip() or "Unknown route"


def _cors_headers(origin: str | None) -> dict[str, str]:
    headers = {
        "Cache-Control": "no-store",
        "Vary": "Origin",
    }
    if origin in ALLOWED_ORIGINS:
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    return headers


def create_flight_api_app(get_flight_data: Callable[[], dict]) -> web.Application:
    async def list_flights(request: web.Request) -> web.Response:
        flights = []
        for flight_id, flight in get_flight_data().items():
            status = PUBLIC_STATUSES.get(flight.get("status"))
            if not status:
                continue

            flights.append(
                {
                    "flight": str(flight_id),
                    "route": _short_route(str(flight.get("route", ""))),
                    "aircraft": str(flight.get("aircraft", "Unknown")),
                    "status": status,
                }
            )

        return web.json_response(
            {
                "flights": flights,
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            },
            headers=_cors_headers(request.headers.get("Origin")),
        )

    async def options(request: web.Request) -> web.Response:
        return web.Response(headers=_cors_headers(request.headers.get("Origin")))

    app = web.Application()
    app.router.add_get("/api/flights", list_flights)
    app.router.add_options("/api/flights", options)
    return app
