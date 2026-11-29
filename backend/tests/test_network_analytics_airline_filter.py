"""Network analytics must scope a selected flight to that row's airline.

The analytics page selects a flight by number, origin, destination, and date.
Gulf Air and another carrier can share that number. These tests call
GET /analytics/network the way that page does, with no credentials, and
require every total built from flights, passenger_list, reservations, and
changes to include only the airline named on the request.

They fail while the endpoint ignores airline.
"""

import os
import sys
import unittest

os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"
os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/0"

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from fastapi.testclient import TestClient  # noqa: E402

from backend.api.database import close_db, get_db  # noqa: E402
from backend.api.main import app  # noqa: E402
from backend.feeder.differ import detect_changes  # noqa: E402

DAY = "2026-11-20"
FLIGHT_NUMBER = "2057"
ORIGIN = "BAH"
DESTINATION = "LHR"
OTHER_ORIGIN = "DXB"

# Counts that stay distinct after the passenger and reservation pipelines
# collapse same-day documents to the latest fetchedAt.
GF_PAX = 10
XX_PAX = 40
DXB_PAX = 7
GF_CHECKED_IN = 4


def _passengers(count, cabin, booking_class, checked_in):
    rows = []
    for index in range(count):
        rows.append({
            "cabin": cabin,
            "bookingClass": booking_class,
            "isCheckedIn": index < checked_in,
            "isBoarded": index < checked_in,
            "isRevenue": True,
            "isStandby": False,
        })
    return rows


def _passenger_list(airline, origin, total, checked_in, fetched_at):
    return {
        "airline": airline,
        "flightNumber": FLIGHT_NUMBER,
        "origin": origin,
        "destination": DESTINATION,
        "departureDate": DAY,
        "fetchedAt": fetched_at,
        "totalPassengers": total,
        "adultCount": total,
        "childCount": 0,
        "infantCount": 0,
        "totalSouls": total,
        "cabinSummary": [{
            "cabin": "Y",
            "count": total,
            "authorized": total * 2,
        }],
        "passengers": _passengers(total, "Y", "Y", checked_in),
    }


def _reservation(nationality, tier, meal, wheelchair, party, country, booked_on, fetched_at, airline, origin):
    return {
        "airline": airline,
        "flightNumber": FLIGHT_NUMBER,
        "departureAirport": origin,
        "departureDate": DAY,
        "fetchedAt": fetched_at,
        "reservations": [{
            "numberInParty": party,
            "pointOfSale": {"isoCountry": country},
            "passengers": [{
                "nationality": nationality,
                "frequentFlyerNumber": f"{airline}123",
                "ffTierLevel": tier,
                "specialMeal": meal,
                "wheelchairCode": wheelchair,
            }],
            "segments": [{"segmentBookedDate": booked_on}],
        }],
    }


def _flight(airline, origin):
    return {
        "airline": airline,
        "flightNumber": FLIGHT_NUMBER,
        "origin": origin,
        "departureDate": DAY,
    }


def _status_changes(airline, origin):
    info = {
        "airline": airline,
        "flightNumber": FLIGHT_NUMBER,
        "origin": origin,
        "departureDate": DAY,
    }
    before = {
        "snapshotId": f"{airline}-status-before",
        "data": {"status": "ON TIME", "gate": "A1", "terminal": "1"},
    }
    after = {
        "snapshotId": f"{airline}-status-after",
        "data": {"status": "DEPARTED", "gate": "A1", "terminal": "1"},
    }
    return detect_changes(before, after, "flight_status", info)


def _gate_changes(airline, origin):
    info = {
        "airline": airline,
        "flightNumber": FLIGHT_NUMBER,
        "origin": origin,
        "departureDate": DAY,
    }
    before = {
        "snapshotId": f"{airline}-gate-before",
        "data": {"status": "ON TIME", "gate": "A1", "terminal": "1"},
    }
    after = {
        "snapshotId": f"{airline}-gate-after",
        "data": {"status": "ON TIME", "gate": "B4", "terminal": "1"},
    }
    return detect_changes(before, after, "flight_status", info)


def _cabin_changes(airline, origin):
    info = {
        "airline": airline,
        "flightNumber": FLIGHT_NUMBER,
        "origin": origin,
        "departureDate": DAY,
    }
    passenger = {
        "pnr": "ABC123",
        "lastName": "SMITH",
        "firstName": "ANN",
        "isCheckedIn": False,
        "isBoarded": False,
        "bookingClass": "Y",
        "seat": "21A",
        "bagCount": 1,
        "passengerType": "F",
    }
    before = {
        "snapshotId": f"{airline}-pax-before",
        "data": {
            "passengers": [{**passenger, "cabin": "Y"}],
            "adultCount": 1,
            "childCount": 0,
            "infantCount": 0,
            "totalSouls": 1,
        },
    }
    after = {
        "snapshotId": f"{airline}-pax-after",
        "data": {
            "passengers": [{**passenger, "cabin": "J"}],
            "adultCount": 1,
            "childCount": 0,
            "infantCount": 0,
            "totalSouls": 1,
        },
    }
    return detect_changes(before, after, "passenger_list", info)


def _by_key(rows, key):
    return {row[key]: row for row in rows}


class NetworkAnalyticsAirlineFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        close_db()
        cls.client = TestClient(app)
        cls.db = get_db()

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        close_db()

    def setUp(self):
        for name in ("flights", "passenger_list", "reservations", "changes"):
            self.db[name].delete_many({})

        self.db.flights.insert_many([
            _flight("GF", ORIGIN),
            _flight("XX", ORIGIN),
            _flight("GF", OTHER_ORIGIN),
        ])
        # The other carrier is fetched later, so a same-day group that ignores
        # airline keeps XX rather than Gulf Air.
        self.db.passenger_list.insert_many([
            _passenger_list("GF", ORIGIN, GF_PAX, GF_CHECKED_IN, "2026-11-20T08:00:00Z"),
            _passenger_list("XX", ORIGIN, XX_PAX, 1, "2026-11-20T09:00:00Z"),
            _passenger_list("GF", OTHER_ORIGIN, DXB_PAX, 0, "2026-11-20T10:00:00Z"),
        ])
        self.db.reservations.insert_many([
            _reservation("BH", "1", "AVML", "WCHR", 2, "BH", "2026-11-10", "2026-11-20T08:00:00Z", "GF", ORIGIN),
            _reservation("US", "8", "KSML", "WCHS", 6, "US", "2026-01-01", "2026-11-20T09:00:00Z", "XX", ORIGIN),
            _reservation("EG", "2", "DBML", "WCHC", 3, "EG", "2026-11-19", "2026-11-20T10:00:00Z", "GF", OTHER_ORIGIN),
        ])
        self.db.changes.insert_many(
            _status_changes("GF", ORIGIN)
            + _cabin_changes("GF", ORIGIN)
            + _gate_changes("XX", ORIGIN)
            + _status_changes("GF", OTHER_ORIGIN)
        )

    def _get(self, airline=None, origin=ORIGIN):
        params = {
            "date_from": DAY,
            "date_to": DAY,
            "origin": origin,
            "destination": DESTINATION,
            "flight_number": FLIGHT_NUMBER,
        }
        if airline is not None:
            params["airline"] = airline
        response = self.client.get("/analytics/network", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("authorization", {key.lower() for key in response.request.headers})
        return response.json()

    def test_selected_airline_excludes_the_other_carrier_from_every_total(self):
        body = self._get(airline="GF")
        overview = body["overview"]

        self.assertEqual(overview["totalFlights"], 1)
        self.assertEqual(overview["totalPassengers"], GF_PAX)
        self.assertEqual(overview["totalSouls"], GF_PAX)
        self.assertEqual(overview["economyPassengers"], GF_PAX)
        self.assertEqual(overview["businessPassengers"], 0)
        self.assertEqual(overview["maxPassengersOnFlight"], GF_PAX)
        self.assertEqual(overview["avgLoadFactor"], 50.0)
        self.assertEqual(body["totalChanges"], 2)
        self.assertEqual(body["upgradeAnalytics"], {"cabinChanges": 1, "upgradesConfirmed": 0})

        self.assertEqual(
            [(row["origin"], row["totalPassengers"], row["flightCount"]) for row in body["routePerformance"]],
            [(ORIGIN, GF_PAX, 1)],
        )
        self.assertEqual(
            body["bookingClassDistribution"],
            [{"cabin": "Y", "bookingClass": "Y", "count": GF_PAX}],
        )
        self.assertEqual(body["nationalityDistribution"], [{"nationality": "BH", "count": 1}])
        self.assertEqual(
            [(row["tier"], row["count"]) for row in body["loyaltyDistribution"]],
            [("1", 1)],
        )
        self.assertEqual(body["mealDistribution"], [{"mealCode": "AVML", "count": 1}])
        self.assertEqual(body["wheelchairDistribution"], [{"code": "WCHR", "count": 1}])
        self.assertEqual(
            _by_key(body["changeDistribution"], "changeType").keys(),
            {"STATUS_CHANGE", "CABIN_CHANGE"},
        )
        self.assertEqual(body["partySizeDistribution"], [{"partySize": 2, "count": 1}])
        self.assertEqual(body["pointOfSaleDistribution"], [{"country": "BH", "count": 1}])
        self.assertEqual(body["operationalRates"]["totalPassengers"], GF_PAX)
        self.assertEqual(body["operationalRates"]["checkedIn"], GF_CHECKED_IN)
        self.assertEqual(body["operationalRates"]["boarded"], GF_CHECKED_IN)
        self.assertEqual(
            body["bookingLeadTime"],
            {"sameDay": 0, "within7d": 0, "within30d": 1, "within90d": 0, "over90d": 0},
        )
        self.assertEqual(len(body["dailyTrends"]), 1)
        self.assertEqual(body["dailyTrends"][0]["flights"], 1)
        self.assertEqual(body["dailyTrends"][0]["passengers"], GF_PAX)
        self.assertEqual(body["dailyTrends"][0]["changes"], 2)

    def test_other_airline_on_the_same_number_returns_only_that_carrier(self):
        body = self._get(airline="XX")
        self.assertEqual(body["overview"]["totalFlights"], 1)
        self.assertEqual(body["overview"]["totalPassengers"], XX_PAX)
        self.assertEqual(body["overview"]["economyPassengers"], XX_PAX)
        self.assertEqual(body["totalChanges"], 1)
        self.assertEqual(body["changeDistribution"], [{"changeType": "GATE_CHANGE", "count": 1}])
        self.assertEqual(body["upgradeAnalytics"]["cabinChanges"], 0)
        self.assertEqual(body["nationalityDistribution"], [{"nationality": "US", "count": 1}])
        self.assertEqual(body["mealDistribution"], [{"mealCode": "KSML", "count": 1}])
        self.assertEqual(body["wheelchairDistribution"], [{"code": "WCHS", "count": 1}])
        self.assertEqual(body["partySizeDistribution"], [{"partySize": 6, "count": 1}])
        self.assertEqual(body["pointOfSaleDistribution"], [{"country": "US", "count": 1}])
        self.assertEqual(body["bookingLeadTime"]["over90d"], 1)
        self.assertEqual(body["bookingLeadTime"]["within30d"], 0)
        self.assertEqual(body["operationalRates"]["totalPassengers"], XX_PAX)
        self.assertEqual(body["dailyTrends"][0]["flights"], 1)
        self.assertEqual(body["dailyTrends"][0]["passengers"], XX_PAX)
        self.assertEqual(body["dailyTrends"][0]["changes"], 1)
        self.assertEqual(body["routePerformance"][0]["totalPassengers"], XX_PAX)

    def test_network_view_without_an_airline_still_includes_every_carrier_at_the_origin(self):
        body = self._get(airline=None)
        self.assertEqual(body["overview"]["totalFlights"], 2)
        self.assertEqual(body["overview"]["totalPassengers"], XX_PAX)
        self.assertEqual(body["totalChanges"], 3)
        self.assertNotIn(OTHER_ORIGIN, [row["origin"] for row in body["routePerformance"]])


if __name__ == "__main__":
    unittest.main()
