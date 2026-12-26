const menuToggle = document.querySelector(".menu-toggle");
const primaryNav = document.querySelector("#primary-nav");

menuToggle.addEventListener("click", () => {
  const isOpen = menuToggle.getAttribute("aria-expanded") === "true";
  menuToggle.setAttribute("aria-expanded", String(!isOpen));
  primaryNav.classList.toggle("is-open", !isOpen);
});

primaryNav.addEventListener("click", (event) => {
  if (event.target.closest("a")) {
    menuToggle.setAttribute("aria-expanded", "false");
    primaryNav.classList.remove("is-open");
  }
});

const nzTime = document.querySelector("#nz-time");
const updateNewZealandTime = () => {
  nzTime.textContent = new Intl.DateTimeFormat("en-NZ", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "Pacific/Auckland",
  }).format(new Date());
};

updateNewZealandTime();
setInterval(updateNewZealandTime, 60_000);

const flightBoards = document.querySelectorAll("[data-flight-board]");
const JSONBIN_BIN_ID = "6ae1812eac6210605a581731";
const JSONBIN_URL = `https://api.jsonbin.io/v3/b/${JSONBIN_BIN_ID}/latest`;
const FLIGHT_CACHE_KEY = "anz_flights_cache_v1";
const FLIGHT_POLL_INTERVAL_MS = 60_000;
const getFlightApiUrl = () =>
  document.querySelector('meta[name="flight-api-url"]')?.content.trim();

const createFlightRow = (flight) => {
  const row = document.createElement("article");
  row.className = "flight-row";

  const number = document.createElement("span");
  number.className = "flight-number";
  number.textContent = flight.flight;

  const route = document.createElement("span");
  route.className = "flight-route";
  const airports = flight.route.split("→").map((airport) => airport.trim());
  if (airports.length === 2) {
    const origin = document.createElement("strong");
    origin.textContent = airports[0];
    const arrow = document.createElement("i");
    arrow.setAttribute("aria-hidden", "true");
    const destination = document.createElement("strong");
    destination.textContent = airports[1];
    const details = document.createElement("small");
    details.textContent = flight.aircraft;
    route.append(origin, arrow, destination, details);
  } else {
    route.textContent = flight.route;
  }

  const status = document.createElement("span");
  status.className = "flight-time";
  status.textContent = flight.status;

  row.append(number, route, status);
  return row;
};

const updateFlightBoards = async () => {
  const flightApiUrl = getFlightApiUrl();
  if (flightBoards.length === 0) {
    return;
  }

  try {
    let data;
    let flights;

    if (flightApiUrl) {
      const response = await fetch(flightApiUrl, { cache: "no-store" });
      if (!response.ok) {
        throw new Error(`Flight API returned ${response.status}`);
      }
      data = await response.json();
      flights = data.flights;
    } else {
      const response = await fetch(JSONBIN_URL, { cache: "no-store" });
      if (!response.ok) {
        throw new Error(`JSONBin returned ${response.status}`);
      }
      data = await response.json();
      const flightRecord = data.record?.flights || {};
      flights = Object.entries(flightRecord).map(([flight, details]) => ({
        flight,
        route: details.route || "Unknown route",
        aircraft: details.aircraft || "Unknown",
        status: details.status
          ? details.status.charAt(0).toUpperCase() + details.status.slice(1)
          : "Available",
      }));
      localStorage.setItem(
        FLIGHT_CACHE_KEY,
        JSON.stringify({ flights, savedAt: Date.now() }),
      );
    }

    for (const board of flightBoards) {
      const rows = board.querySelector(".flight-board-rows");
      const status = board.querySelector(".flight-board-status");
      if (!Array.isArray(flights)) {
        throw new Error("Flight data did not contain a flights list");
      }
      rows.replaceChildren(...flights.map(createFlightRow));
      status.textContent = flights.length
        ? `Updated ${new Date(data.updatedAt || Date.now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", timeZone: "UTC", timeZoneName: "short" })}`
        : "No flights are listed right now.";
    }
  } catch (error) {
    console.error("Could not update the flight board:", error);
    const cachedRaw = localStorage.getItem(FLIGHT_CACHE_KEY);
    if (cachedRaw) {
      try {
        const cached = JSON.parse(cachedRaw);
        if (Array.isArray(cached.flights)) {
          for (const board of flightBoards) {
            const rows = board.querySelector(".flight-board-rows");
            const status = board.querySelector(".flight-board-status");
            rows.replaceChildren(...cached.flights.map(createFlightRow));
            status.textContent = "Showing cached flight data.";
          }
          return;
        }
      } catch (_) {}
    }
    for (const board of flightBoards) {
      board.querySelector(".flight-board-status").textContent =
        "Unable to load the live board. Check Discord for updates.";
    }
  }
};

if (flightBoards.length > 0) {
  updateFlightBoards();
  setInterval(updateFlightBoards, FLIGHT_POLL_INTERVAL_MS);
}
