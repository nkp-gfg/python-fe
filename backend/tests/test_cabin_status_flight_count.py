"""Cabin status comparison must count each origin of a shared flight number.

These tests fail while passenger_status_distribution drops the departure
airport before it rolls up byCabin.flights. They pass once each cabin's
flights figure is the number of distinct flight-number and origin pairs
that have passengers in that cabin.

The documents are produced by the same converter and storage helpers the
feeder uses, then read through the aggregation and the unauthenticated
comparison route.
"""

import os
import sys

os.environ.setdefault("MONGODB_URI", "mongodb://127.0.0.1:27017")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from fastapi.testclient import TestClient

from backend.api.main import app
from backend.feeder.aggregations import (
    change_type_summary,
    passenger_status_distribution,
)
from backend.feeder.converter import convert_passenger_list
from backend.feeder import storage
from backend.feeder.storage import get_db, store_changes, store_passenger_list

DATE = "2099-07-15"
OTHER_DATE = "2099-07-16"
CHANGE_DATE = "2099-07-17"


def _raw_manifest(passengers, destination):
    """Sabre-shaped GetPassengerList body the converter already accepts."""
    infos = []
    for index, passenger in enumerate(passengers):
        indicators = ["Revenue"] if passenger.get("revenue") else []
        infos.append({
            "Name_Details": {
                "LastName": passenger["lastName"],
                "FirstName": passenger["firstName"],
            },
            "PNRLocator": {"#text": passenger["pnr"], "@nameAssociationID": "1"},
            "PassengerID": f"P{index}",
            "Cabin": passenger["cabin"],
            "CheckIn_Info": {
                "CheckInStatus": "true" if passenger.get("checked_in") else "false",
            },
            "Boarding_Info": {
                "BoardStatus": "true" if passenger.get("boarded") else "false",
            },
            "Indicators": {"Indicator": indicators},
            "PassengerType": "F",
        })
    return {
        "ItineraryInfo": {
            "Itinerary": {"Destination": destination, "AircraftType": "32N"},
        },
        "PassengerInfoList": {"PassengerInfo": infos},
    }


def _store_manifest(flight_number, origin, departure_date, fetched_at, passengers,
                    destination):
    doc = convert_passenger_list(
        _raw_manifest(passengers, destination),
        "GF",
        flight_number,
        departure_date,
        origin,
    )
    # fetchedAt is second-resolution; pin it so the newest manifest is deterministic.
    doc["fetchedAt"] = fetched_at
    store_passenger_list(doc)
    return doc


def _db():
    """Return a live feeder database.

    The API lifespan closes the client it injected into the feeder. A later
    test has to drop that closed handle before storage.get_db opens another.
    """
    if storage._db is not None:
        try:
            storage._db.command("ping")
        except Exception:
            storage._db = None
            storage._client = None
            storage._owns_connection = False
    return get_db()


def _clear(departure_date):
    db = _db()
    db["passenger_list"].delete_many({"departureDate": departure_date})
    db["changes"].delete_many({"departureDate": departure_date})


def test_cabin_flights_count_each_origin_of_a_shared_flight_number():
    """Two sectors of GF2057 plus a third flight must not collapse to two Y flights.

    An older BAH manifest is stored first. Passenger totals must follow the
    newest manifest per origin, and flights must still count both origins.
    A sector with no passengers does not add a flight, because the rollup
    only sees groups that still have passengers after the per-sector unwind.
    """
    _clear(DATE)
    try:
        _store_manifest(
            "2057", "BAH", DATE, "2099-07-15T08:00:00Z",
            [
                {"pnr": "OLD001", "lastName": "OLD", "firstName": "A",
                 "cabin": "Y", "checked_in": True, "boarded": True, "revenue": True},
                {"pnr": "OLD002", "lastName": "OLD", "firstName": "B",
                 "cabin": "Y", "checked_in": True, "boarded": False, "revenue": True},
                {"pnr": "OLD003", "lastName": "OLD", "firstName": "C",
                 "cabin": "Y", "checked_in": False, "boarded": False, "revenue": False},
                {"pnr": "OLD004", "lastName": "OLD", "firstName": "D",
                 "cabin": "Y", "checked_in": False, "boarded": False, "revenue": False},
                {"pnr": "OLD005", "lastName": "OLD", "firstName": "E",
                 "cabin": "Y", "checked_in": False, "boarded": False, "revenue": False},
            ],
            destination="LHR",
        )
        _store_manifest(
            "2057", "BAH", DATE, "2099-07-15T12:00:00Z",
            [
                {"pnr": "BAH001", "lastName": "KHAN", "firstName": "A",
                 "cabin": "Y", "checked_in": True, "boarded": True, "revenue": True},
                {"pnr": "BAH002", "lastName": "ALI", "firstName": "B",
                 "cabin": "Y", "checked_in": False, "boarded": False, "revenue": False},
            ],
            destination="LHR",
        )
        _store_manifest(
            "2057", "LHR", DATE, "2099-07-15T12:05:00Z",
            [
                {"pnr": "LHR001", "lastName": "SMITH", "firstName": "C",
                 "cabin": "Y", "checked_in": True, "boarded": True, "revenue": True},
                {"pnr": "LHR002", "lastName": "JONES", "firstName": "D",
                 "cabin": "Y", "checked_in": True, "boarded": False, "revenue": False},
                {"pnr": "LHR003", "lastName": "BROWN", "firstName": "E",
                 "cabin": "Y", "checked_in": False, "boarded": False, "revenue": False},
                {"pnr": "LHR004", "lastName": "GREEN", "firstName": "F",
                 "cabin": "J", "checked_in": True, "boarded": True, "revenue": True},
            ],
            destination="BAH",
        )
        _store_manifest(
            "0888", "BAH", DATE, "2099-07-15T09:00:00Z",
            [
                {"pnr": "OTH001", "lastName": "NOOR", "firstName": "G",
                 "cabin": "Y", "checked_in": True, "boarded": False, "revenue": True},
            ],
            destination="DXB",
        )
        _store_manifest(
            "2057", "MCT", DATE, "2099-07-15T10:00:00Z",
            [],
            destination="DOH",
        )

        result = passenger_status_distribution(DATE)

        economy = result["byCabin"]["Y"]
        business = result["byCabin"]["J"]
        # Newest BAH Y (2) + LHR Y (3) + GF0888 Y (1). The stale BAH five are excluded.
        assert economy["total"] == 6
        assert economy["checkedIn"] == 4
        assert economy["boarded"] == 2
        assert economy["revenue"] == 3
        assert business["total"] == 1
        assert business["checkedIn"] == 1
        assert business["boarded"] == 1
        assert business["revenue"] == 1
        assert result["grandTotal"] == 7
        # GF2057 departs BAH and LHR, and GF0888 departs BAH. Three Y sectors.
        assert economy["flights"] == 3
        # Only the LHR sector carries a J passenger.
        assert business["flights"] == 1
        assert "MCT" not in str(result["byCabin"])
    finally:
        _clear(DATE)


def test_one_sector_with_two_cabins_counts_as_one_flight_in_each_cabin():
    """A single departure that books Y and J is one flight in each cabin."""
    _clear(OTHER_DATE)
    try:
        _store_manifest(
            "3001", "BAH", OTHER_DATE, "2099-07-16T11:00:00Z",
            [
                {"pnr": "MIX001", "lastName": "SAID", "firstName": "A",
                 "cabin": "Y", "checked_in": True, "boarded": False, "revenue": True},
                {"pnr": "MIX002", "lastName": "SAID", "firstName": "B",
                 "cabin": "Y", "checked_in": False, "boarded": False, "revenue": True},
                {"pnr": "MIX003", "lastName": "SAID", "firstName": "C",
                 "cabin": "J", "checked_in": True, "boarded": True, "revenue": True},
            ],
            destination="LHR",
        )
        result = passenger_status_distribution(OTHER_DATE)
        assert result["byCabin"]["Y"]["total"] == 2
        assert result["byCabin"]["Y"]["flights"] == 1
        assert result["byCabin"]["J"]["total"] == 1
        assert result["byCabin"]["J"]["flights"] == 1
        assert result["grandTotal"] == 3
    finally:
        _clear(OTHER_DATE)


def test_status_distribution_route_returns_per_origin_flight_counts_without_auth():
    """GET /compare/status-distribution has no credentials and returns byCabin.flights."""
    _clear(DATE)
    try:
        _store_manifest(
            "2057", "BAH", DATE, "2099-07-15T12:00:00Z",
            [
                {"pnr": "BAH001", "lastName": "KHAN", "firstName": "A",
                 "cabin": "Y", "checked_in": True, "boarded": True, "revenue": True},
            ],
            destination="LHR",
        )
        _store_manifest(
            "2057", "LHR", DATE, "2099-07-15T12:05:00Z",
            [
                {"pnr": "LHR001", "lastName": "SMITH", "firstName": "C",
                 "cabin": "Y", "checked_in": False, "boarded": False, "revenue": False},
                {"pnr": "LHR002", "lastName": "JONES", "firstName": "D",
                 "cabin": "J", "checked_in": True, "boarded": False, "revenue": True},
            ],
            destination="BAH",
        )

        with TestClient(app) as client:
            response = client.get(
                "/compare/status-distribution",
                params={"date": DATE},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["date"] == DATE
        assert body["grandTotal"] == 3
        assert body["byCabin"]["Y"]["total"] == 2
        assert body["byCabin"]["Y"]["flights"] == 2
        assert body["byCabin"]["J"]["flights"] == 1
        assert body["byCabin"]["J"]["total"] == 1
    finally:
        _clear(DATE)


def test_change_summary_counts_each_origin_of_a_shared_flight_number():
    """affectedFlights on /compare/change-summary uses the same flight-number key.

    Two sectors of one flight number that each recorded the same change type
    are two affected flights. The route that serves this summary is covered
    with the status-distribution route above; this calls the aggregation the
    route hands the date to.
    """
    _clear(CHANGE_DATE)
    try:
        stored = store_changes([
            {
                "flightNumber": "2057",
                "origin": "BAH",
                "departureDate": CHANGE_DATE,
                "changeType": "SEAT_CHANGE",
                "beforeSnapshotId": "before-bah",
                "afterSnapshotId": "after-bah",
                "detectedAt": "2099-07-17T12:00:00Z",
            },
            {
                "flightNumber": "2057",
                "origin": "LHR",
                "departureDate": CHANGE_DATE,
                "changeType": "SEAT_CHANGE",
                "beforeSnapshotId": "before-lhr",
                "afterSnapshotId": "after-lhr",
                "detectedAt": "2099-07-17T12:05:00Z",
            },
            {
                "flightNumber": "0888",
                "origin": "BAH",
                "departureDate": CHANGE_DATE,
                "changeType": "SEAT_CHANGE",
                "beforeSnapshotId": "before-888",
                "afterSnapshotId": "after-888",
                "detectedAt": "2099-07-17T12:06:00Z",
            },
        ])
        assert stored == 3

        result = change_type_summary(CHANGE_DATE)
        seat_changes = next(
            row for row in result["byType"] if row["changeType"] == "SEAT_CHANGE")
        assert seat_changes["count"] == 3
        assert seat_changes["affectedFlights"] == 3
        assert result["totalChanges"] == 3

        with TestClient(app) as client:
            response = client.get(
                "/compare/change-summary",
                params={"date": CHANGE_DATE},
            )
        assert response.status_code == 200
        body = response.json()
        seat_changes = next(
            row for row in body["byType"] if row["changeType"] == "SEAT_CHANGE")
        assert seat_changes["affectedFlights"] == 3
    finally:
        _clear(CHANGE_DATE)
