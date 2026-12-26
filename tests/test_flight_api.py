import unittest

from aiohttp.test_utils import TestClient, TestServer

from flight_api import create_flight_api_app


class FlightApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_public_flight_fields_and_cors_header(self):
        data = {
            "ANZ101": {
                "route": "NZAA SID1 FIX STAR NZWN",
                "aircraft": "Boeing 787-9",
                "status": "available",
                "pilot": 123456,
                "proof": "private-proof-url",
            },
            "ANZ102": {
                "route": "NZAA-NZWN",
                "aircraft": "A320neo",
                "status": "unknown",
            },
        }
        client = TestClient(
            TestServer(create_flight_api_app(lambda: data))
        )
        await client.start_server()
        self.addAsyncCleanup(client.close)

        response = await client.get(
            "/api/flights",
            headers={"Origin": "https://airnewzealandatc24.github.io"},
        )
        payload = await response.json()

        self.assertEqual(response.status, 200)
        self.assertEqual(
            response.headers["Access-Control-Allow-Origin"],
            "https://airnewzealandatc24.github.io",
        )
        self.assertEqual(len(payload["flights"]), 1)
        self.assertEqual(
            payload["flights"][0],
            {
                "flight": "ANZ101",
                "route": "NZAA → NZWN",
                "aircraft": "Boeing 787-9",
                "status": "Available",
            },
        )
        self.assertNotIn("pilot", payload["flights"][0])
        self.assertNotIn("proof", payload["flights"][0])
