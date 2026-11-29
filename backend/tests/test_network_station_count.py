"""Station total returned by GET /analytics/network.

The network page's Total Flights card prints overview.uniqueStations
(frontend/app/analytics/page.tsx). That figure must be the number of distinct
non-empty airports that appear as a departure (origin) or an arrival
(destination) on passenger_list documents in the same date window, after the
same origin, flight-number, and destination filters the request already
applies to passenger lists.

These tests fail while the overview counts distinct departure airports on the
flights collection only. They pass once uniqueStations is that passenger-list
union.

Run (MongoDB listening on the URI below):

    MONGODB_URI=mongodb://127.0.0.1:27017 PYTHONPATH=. pytest backend/tests/test_network_station_count.py -q
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

# Set before importing the app. load_dotenv() does not override an existing
# variable (python-dotenv DotEnv.set_as_environment_variables), so this stays
# pointed at the local test server.
os.environ["MONGODB_URI"] = os.environ.get(
    "MONGODB_URI", "mongodb://127.0.0.1:27017"
)
if not os.environ["MONGODB_URI"].startswith("mongodb://127.0.0.1"):
    raise RuntimeError("Refusing to run station-count tests against a non-local MongoDB")

import backend.api.database as api_db
import backend.feeder.storage as feeder_storage

TEST_DB_NAME = "falconeye_station_count_tests"
api_db.DB_NAME = TEST_DB_NAME
feeder_storage.DB_NAME = TEST_DB_NAME

from backend.api.main import app  # noqa: E402
from backend.feeder.converter import convert_passenger_list  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

WINDOW_FROM = "2026-04-01"
WINDOW_TO = "2026-04-02"
AIRLINE = "GF"

# Passenger lists the product would store for this window, plus one flight
# whose only record is a flights-collection row (no passenger list).
# Two lists for flight 9101 keep an older arrival (KWI) that is not the
# latest snapshot and is not an origin of any other flight.
_PASSENGER_LISTS = [
    ("9101", "BAH", "2026-04-01", "KWI", "2026-04-01T00:00:00Z"),
    ("9101", "BAH", "2026-04-01", "LHR", "2026-04-01T01:00:00Z"),
    ("9102", "BAH", "2026-04-01", "MCT", "2026-04-01T00:00:00Z"),
    ("9103", "LHR", "2026-04-02", "CDG", "2026-04-02T00:00:00Z"),
    ("9105", "BAH", "2026-04-01", "", "2026-04-01T00:00:00Z"),
    ("9106", "DXB", "2026-04-01", "BAH", "2026-04-01T00:00:00Z"),
    ("9104", "RUH", "2026-03-01", "CAI", "2026-03-01T00:00:00Z"),
]
_FLIGHT_ONLY = ("9107", "AUH", "2026-04-01")


def _stations(date_from, date_to, origin=None, flight_number=None, destination=None):
    """Distinct non-empty origin and destination values on matching lists.

    Mirrors the passenger-list match the network endpoint builds: inclusive
    departureDate bounds, and optional origin, flight number, and destination.
    A blank destination is not an airport. A flight that has no passenger
    list contributes nothing.
    """
    airports = set()
    for flight_number_value, origin_value, departure_date, destination_value, _fetched_at in _PASSENGER_LISTS:
        if departure_date < date_from or departure_date > date_to:
            continue
        if origin is not None and origin_value != origin:
            continue
        if flight_number is not None and flight_number_value != flight_number:
            continue
        if destination is not None and destination_value != destination:
            continue
        for code in (origin_value, destination_value):
            if isinstance(code, str) and code.strip():
                airports.add(code)
    return airports


def _seed():
    for flight_number, origin, departure_date, destination, fetched_at in _PASSENGER_LISTS:
        raw = {
            "ItineraryInfo": {
                "Itinerary": {"Destination": destination, "AircraftType": "32N"},
            },
        }
        document = convert_passenger_list(
            raw, AIRLINE, flight_number, departure_date, origin,
        )
        document["fetchedAt"] = fetched_at
        feeder_storage.store_passenger_list(document)
        feeder_storage.update_flight_state(
            AIRLINE, flight_number, origin, departure_date,
            snapshot_id=f"snap-{flight_number}-{fetched_at}",
            snapshot_type="passenger_list",
        )

    flight_number, origin, departure_date = _FLIGHT_ONLY
    feeder_storage.update_flight_state(
        AIRLINE, flight_number, origin, departure_date,
        snapshot_id="snap-9107",
        snapshot_type="flight_status",
    )


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        db = api_db.get_db()
        assert db.name == TEST_DB_NAME
        for name in ("flights", "passenger_list", "reservations", "changes"):
            db[name].delete_many({})
        _seed()
        yield test_client
        api_db.close_db()
        feeder_storage.close()
    api_db.MongoClient(os.environ["MONGODB_URI"]).drop_database(TEST_DB_NAME)


def _overview(client, date_from, date_to, **filters):
    """Call the network overview the way the page does: no credentials."""
    params = {"date_from": date_from, "date_to": date_to}
    for key, value in filters.items():
        if value is not None:
            params[key] = value
    response = client.get("/analytics/network", params=params, headers={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert "overview" in body
    return body["overview"]


def _assert_station_count(overview, expected, date_from, date_to, **filters):
    query = {"departureDate": {"$gte": date_from, "$lte": date_to}}
    if filters.get("origin") is not None:
        query["origin"] = filters["origin"]
    if filters.get("flight_number") is not None:
        query["flightNumber"] = filters["flight_number"]
    origin_codes = sorted({
        doc.get("origin")
        for doc in api_db.get_db()["flights"].find(query)
        if doc.get("origin")
    })
    assert overview["uniqueStations"] == len(expected), (
        f"uniqueStations={overview['uniqueStations']} "
        f"expected {len(expected)} airports {sorted(expected)}; "
        f"flights-collection origins in the date window are {origin_codes}. "
        f"filters={filters or '{}'}"
    )


def test_unauthenticated_network_overview_counts_arrival_only_stations(client):
    expected = _stations(WINDOW_FROM, WINDOW_TO)
    overview = _overview(client, WINDOW_FROM, WINDOW_TO)
    # KWI and MCT are arrivals only. CDG is an arrival on the window's last day.
    # AUH exists only as a flights-collection origin and is not a station.
    assert {"KWI", "MCT", "CDG", "BAH", "LHR", "DXB"} == expected
    assert "AUH" not in expected
    assert "CAI" not in expected
    assert "" not in expected
    _assert_station_count(overview, expected, WINDOW_FROM, WINDOW_TO)


def test_every_passenger_list_snapshot_in_the_window_contributes_its_airports(client):
    expected = _stations(WINDOW_FROM, WINDOW_TO, flight_number="9101")
    overview = _overview(client, WINDOW_FROM, WINDOW_TO, flight_number="9101")
    # Older arrival KWI and later arrival LHR both count, together with BAH.
    assert expected == {"BAH", "KWI", "LHR"}
    _assert_station_count(
        overview, expected, WINDOW_FROM, WINDOW_TO, flight_number="9101",
    )


def test_origin_filter_keeps_arrivals_for_that_departure(client):
    expected = _stations(WINDOW_FROM, WINDOW_TO, origin="DXB")
    overview = _overview(client, WINDOW_FROM, WINDOW_TO, origin="DXB")
    assert expected == {"DXB", "BAH"}
    _assert_station_count(
        overview, expected, WINDOW_FROM, WINDOW_TO, origin="DXB",
    )


def test_destination_filter_limits_stations_to_matching_passenger_lists(client):
    expected = _stations(WINDOW_FROM, WINDOW_TO, destination="MCT")
    overview = _overview(client, WINDOW_FROM, WINDOW_TO, destination="MCT")
    assert expected == {"BAH", "MCT"}
    _assert_station_count(
        overview, expected, WINDOW_FROM, WINDOW_TO, destination="MCT",
    )


def test_origin_and_destination_filters_apply_together(client):
    expected = _stations(WINDOW_FROM, WINDOW_TO, origin="BAH", destination="MCT")
    overview = _overview(
        client, WINDOW_FROM, WINDOW_TO, origin="BAH", destination="MCT",
    )
    assert expected == {"BAH", "MCT"}
    _assert_station_count(
        overview, expected, WINDOW_FROM, WINDOW_TO,
        origin="BAH", destination="MCT",
    )


def test_date_window_includes_the_end_date(client):
    expected = _stations(WINDOW_TO, WINDOW_TO)
    overview = _overview(client, WINDOW_TO, WINDOW_TO)
    assert expected == {"LHR", "CDG"}
    _assert_station_count(overview, expected, WINDOW_TO, WINDOW_TO)


def test_date_window_includes_the_start_date(client):
    expected = _stations(WINDOW_FROM, WINDOW_FROM)
    overview = _overview(client, WINDOW_FROM, WINDOW_FROM)
    assert "CDG" not in expected
    assert "MCT" in expected
    _assert_station_count(overview, expected, WINDOW_FROM, WINDOW_FROM)


def test_date_window_excludes_flights_outside_it(client):
    expected = _stations("2026-03-01", "2026-03-01")
    overview = _overview(client, "2026-03-01", "2026-03-01")
    assert expected == {"RUH", "CAI"}
    _assert_station_count(overview, expected, "2026-03-01", "2026-03-01")


def test_flight_with_no_passenger_list_adds_no_station(client):
    expected = _stations(WINDOW_FROM, WINDOW_TO, flight_number="9107")
    overview = _overview(client, WINDOW_FROM, WINDOW_TO, flight_number="9107")
    assert expected == set()
    _assert_station_count(
        overview, expected, WINDOW_FROM, WINDOW_TO, flight_number="9107",
    )


def test_empty_window_reports_zero_stations(client):
    expected = _stations("2026-01-01", "2026-01-02")
    overview = _overview(client, "2026-01-01", "2026-01-02")
    assert expected == set()
    _assert_station_count(overview, expected, "2026-01-01", "2026-01-02")
