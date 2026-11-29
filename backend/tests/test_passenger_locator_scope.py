"""Passenger-by-locator must return the departure the caller named.

Two stored manifests can share a flight number, a departure date, and a
record locator while differing by airport or airline. The locator routes
currently load the newest of those manifests. These tests call the real
route handlers against documents produced by the ingestion converters and
stored with the feeder's insert path.

They fail while that lookup stays unscoped. A fix has to require date,
origin, and airline on each locator route below and apply all three to
the manifest query before sorting by fetch time:

- GET /flights/{flight_number}/passengers/{pnr}
- GET /flights/{flight_number}/passengers/{pnr}/detail
- GET /flights/{flight_number}/reservations/{pnr}

`origin` is the airport parameter the passenger-list route already uses.
On reservations it filters `departureAirport`. `airline` filters the
stored `airline` field.

Not covered here: change history (`GET /flights/{flight}/changes/passenger/{pnr}`)
and the passenger timeline. Those read the changes or snapshots
collections, and the timeline applies `origin` when the caller supplies it.
The list, summary, standby, and group routes are also not locator lookups.
"""

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pymongo import MongoClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.api.routes import passengers as passengers_routes
from backend.api.routes import reservations as reservations_routes
from backend.feeder.converter import convert_passenger_list, convert_reservations
from backend.feeder import storage as feeder_storage

MONGO_URI = "mongodb://127.0.0.1:27017"
FLIGHT = "4401"
DATE = "2026-04-02"
PNR = "KLMN9P"

OLDER_FETCHED_AT = "2026-04-02T06:00:00Z"
NEWER_FETCHED_AT = "2026-04-02T09:00:00Z"

# Traveler on the departure the caller asks for.
ASKED_LAST = "NADIR"
ASKED_FIRST = "LEILA"
ASKED_SEAT = "14C"
ASKED_TICKET = "1760000000001"

# Traveler on the other departure that was stored later.
OTHER_LAST = "VESPER"
OTHER_FIRST = "OMAR"
OTHER_SEAT = "31F"
OTHER_TICKET = "1760000000002"


def _passenger_list_raw(last_name, first_name, seat, ticket):
    """Minimal GetPassengerListRS body, the shape convert_passenger_list reads."""
    return {
        "ItineraryInfo": {
            "Itinerary": {"Destination": "LHR"},
        },
        "PassengerInfoList": {
            "PassengerInfo": [
                {
                    "Name_Details": {
                        "LastName": last_name,
                        "FirstName": first_name,
                    },
                    "PNRLocator": {"#text": PNR, "@nameAssociationID": "1"},
                    "PassengerID": "1",
                    "LineNumber": "1",
                    "Seat": seat,
                    "VCR_Info": {
                        "VCR_Data": {
                            "@type": "E",
                            "SerialNumber": ticket,
                        }
                    },
                },
                {
                    "Name_Details": {"LastName": "DECOY", "FirstName": "PAX"},
                    "PNRLocator": {"#text": "ZZZZZZ"},
                    "PassengerID": "2",
                    "LineNumber": "2",
                    "Seat": "1A",
                    "VCR_Info": {
                        "VCR_Data": {"SerialNumber": "1760000000099"}
                    },
                },
            ]
        },
    }


def _reservation_raw(last_name, first_name, ticket):
    """Minimal Trip_SearchRS body, the shape convert_reservations reads."""
    return {
        "ReservationsList": {
            "@NumberResults": "1",
            "Reservations": {
                "Reservation": {
                    "@Locator": PNR,
                    "GetReservationRS": {
                        "Reservation": {
                            "PassengerReservation": {
                                "Passengers": {
                                    "Passenger": {
                                        "LastName": last_name,
                                        "FirstName": first_name,
                                    }
                                },
                                "TicketingInfo": {
                                    "Ticketing": {
                                        "@RPH": "1",
                                        "@eTicketNumber": ticket,
                                    }
                                },
                            }
                        }
                    },
                }
            },
        }
    }


def _store_passenger_list(airline, origin, fetched_at, last_name, first_name, seat, ticket):
    doc = convert_passenger_list(
        _passenger_list_raw(last_name, first_name, seat, ticket),
        airline,
        FLIGHT,
        DATE,
        origin,
    )
    # Ingestion sets fetchedAt to the time Sabre was read. The second
    # departure is stored later, which is what the unscoped sort prefers.
    doc["fetchedAt"] = fetched_at
    feeder_storage.store_passenger_list(doc)
    return doc


def _store_reservations(airline, origin, fetched_at, last_name, first_name, ticket):
    doc = convert_reservations(
        _reservation_raw(last_name, first_name, ticket),
        airline,
        FLIGHT,
        origin,
        DATE,
    )
    doc["fetchedAt"] = fetched_at
    feeder_storage.store_reservations(doc)
    return doc


def _store_two_passenger_departures(asked_airline, asked_origin, other_airline, other_origin):
    _store_passenger_list(
        asked_airline, asked_origin, OLDER_FETCHED_AT,
        ASKED_LAST, ASKED_FIRST, ASKED_SEAT, ASKED_TICKET,
    )
    _store_passenger_list(
        other_airline, other_origin, NEWER_FETCHED_AT,
        OTHER_LAST, OTHER_FIRST, OTHER_SEAT, OTHER_TICKET,
    )


def _store_two_reservation_departures(asked_airline, asked_origin, other_airline, other_origin):
    _store_reservations(
        asked_airline, asked_origin, OLDER_FETCHED_AT,
        ASKED_LAST, ASKED_FIRST, ASKED_TICKET,
    )
    _store_reservations(
        other_airline, other_origin, NEWER_FETCHED_AT,
        OTHER_LAST, OTHER_FIRST, OTHER_TICKET,
    )


@pytest.fixture
def db():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
    client.admin.command("ping")
    database = client["falconeye_locator_scope_test"]
    database["passenger_list"].delete_many({})
    database["reservations"].delete_many({})
    feeder_storage.init_db(database)
    yield database
    database["passenger_list"].delete_many({})
    database["reservations"].delete_many({})
    client.close()


@pytest.fixture
def api(db, monkeypatch):
    monkeypatch.setattr(passengers_routes, "get_db", lambda: db)
    monkeypatch.setattr(reservations_routes, "get_db", lambda: db)
    app = FastAPI()
    app.include_router(passengers_routes.router)
    app.include_router(reservations_routes.router)
    return TestClient(app)


def _assert_no_other_traveler(text):
    for leaked in (OTHER_LAST, OTHER_FIRST, OTHER_SEAT, OTHER_TICKET):
        assert leaked not in text


def _assert_required_scope_rejected(response):
    assert response.status_code in (400, 422), response.text
    _assert_no_other_traveler(response.text)
    assert ASKED_TICKET not in response.text
    assert ASKED_SEAT not in response.text


def test_locator_returns_named_airport_not_newer_manifest(api):
    """Same airline and date, different airports. The later file must not win."""
    _store_two_passenger_departures("GF", "BAH", "GF", "BOM")

    response = api.get(
        f"/flights/{FLIGHT}/passengers/{PNR}",
        params={"date": DATE, "origin": "BAH", "airline": "GF"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["origin"] == "BAH"
    assert body["departureDate"] == DATE
    assert len(body["passengers"]) == 1
    passenger = body["passengers"][0]
    assert passenger["lastName"] == ASKED_LAST
    assert passenger["firstName"] == ASKED_FIRST
    assert passenger["seat"] == ASKED_SEAT
    assert passenger["ticketNumber"] == ASKED_TICKET
    assert passenger["pnr"] == PNR
    _assert_no_other_traveler(response.text)


def test_locator_returns_named_airline_not_newer_manifest(api):
    """Same airport and date, different airlines. The later file must not win."""
    _store_two_passenger_departures("XX", "BAH", "GF", "BAH")

    response = api.get(
        f"/flights/{FLIGHT}/passengers/{PNR}",
        params={"date": DATE, "origin": "BAH", "airline": "XX"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["origin"] == "BAH"
    passenger = body["passengers"][0]
    assert passenger["lastName"] == ASKED_LAST
    assert passenger["seat"] == ASKED_SEAT
    assert passenger["ticketNumber"] == ASKED_TICKET
    _assert_no_other_traveler(response.text)


def test_locator_unknown_airport_does_not_return_another_departure(api):
    _store_two_passenger_departures("GF", "BAH", "GF", "BOM")

    response = api.get(
        f"/flights/{FLIGHT}/passengers/{PNR}",
        params={"date": DATE, "origin": "DOH", "airline": "GF"},
    )

    assert response.status_code == 404, response.text
    _assert_no_other_traveler(response.text)
    assert ASKED_LAST not in response.text
    assert ASKED_TICKET not in response.text


@pytest.mark.parametrize("params", [
    {},
    {"origin": "BAH", "airline": "GF"},
    {"date": DATE, "airline": "GF"},
    {"date": DATE, "origin": "BAH"},
])
def test_locator_requires_date_origin_and_airline(api, params):
    _store_two_passenger_departures("GF", "BAH", "GF", "BOM")

    response = api.get(f"/flights/{FLIGHT}/passengers/{PNR}", params=params)

    _assert_required_scope_rejected(response)


class _RecordingSabre:
    """Stand-in for the SOAP client. Records the traveler the route selected.

    The route looks up the stored manifest before it constructs a client.
    This object only replaces the network call that follows that lookup.
    """

    calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get_passenger_data(self, airline, flight_number, departure_date, origin,
                           last_name, first_name=None, pnr=None):
        self.calls.append({
            "airline": airline,
            "flight_number": flight_number,
            "departure_date": departure_date,
            "origin": origin,
            "last_name": last_name,
            "first_name": first_name,
            "pnr": pnr,
        })
        return {}, "", {}


def test_detail_uses_last_name_from_named_departure(api, monkeypatch):
    _store_two_passenger_departures("GF", "BAH", "GF", "BOM")
    _RecordingSabre.calls = []
    monkeypatch.setattr(passengers_routes, "SabreClient", _RecordingSabre)

    response = api.get(
        f"/flights/{FLIGHT}/passengers/{PNR}/detail",
        params={"date": DATE, "origin": "BAH", "airline": "GF"},
    )

    assert response.status_code == 200, response.text
    assert len(_RecordingSabre.calls) == 1
    call = _RecordingSabre.calls[0]
    assert call["last_name"] == ASKED_LAST
    assert call["first_name"] == ASKED_FIRST
    assert call["origin"] == "BAH"
    assert call["airline"] == "GF"
    assert call["departure_date"] == DATE
    assert call["flight_number"] == FLIGHT
    assert call["pnr"] == PNR
    _assert_no_other_traveler(response.text)


def test_detail_uses_last_name_from_named_airline(api, monkeypatch):
    """A different airline at the same airport was stored later."""
    _store_two_passenger_departures("XX", "BAH", "GF", "BAH")
    _RecordingSabre.calls = []
    monkeypatch.setattr(passengers_routes, "SabreClient", _RecordingSabre)

    response = api.get(
        f"/flights/{FLIGHT}/passengers/{PNR}/detail",
        params={"date": DATE, "origin": "BAH", "airline": "XX"},
    )

    assert response.status_code == 200, response.text
    assert _RecordingSabre.calls
    assert _RecordingSabre.calls[0]["last_name"] == ASKED_LAST
    assert _RecordingSabre.calls[0]["airline"] == "XX"
    assert OTHER_LAST not in {call["last_name"] for call in _RecordingSabre.calls}


def test_detail_missing_scoped_manifest_does_not_call_sabre(api, monkeypatch):
    _store_two_passenger_departures("GF", "BAH", "GF", "BOM")
    _RecordingSabre.calls = []
    monkeypatch.setattr(passengers_routes, "SabreClient", _RecordingSabre)

    response = api.get(
        f"/flights/{FLIGHT}/passengers/{PNR}/detail",
        params={"date": DATE, "origin": "DOH", "airline": "GF"},
    )

    assert response.status_code == 404, response.text
    assert _RecordingSabre.calls == []
    _assert_no_other_traveler(response.text)


def test_reservation_locator_returns_named_departure(api):
    _store_two_reservation_departures("GF", "BAH", "GF", "BOM")

    response = api.get(
        f"/flights/{FLIGHT}/reservations/{PNR}",
        params={"date": DATE, "origin": "BAH", "airline": "GF"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["departureAirport"] == "BAH"
    assert body["departureDate"] == DATE
    assert len(body["reservations"]) == 1
    reservation = body["reservations"][0]
    assert reservation["pnr"] == PNR
    assert reservation["passengers"][0]["lastName"] == ASKED_LAST
    assert reservation["passengers"][0]["firstName"] == ASKED_FIRST
    assert reservation["tickets"][0]["eTicket"] == ASKED_TICKET
    _assert_no_other_traveler(response.text)


def test_reservation_locator_returns_named_airline(api):
    _store_two_reservation_departures("XX", "BAH", "GF", "BAH")

    response = api.get(
        f"/flights/{FLIGHT}/reservations/{PNR}",
        params={"date": DATE, "origin": "BAH", "airline": "XX"},
    )

    assert response.status_code == 200, response.text
    reservation = response.json()["reservations"][0]
    assert reservation["passengers"][0]["lastName"] == ASKED_LAST
    assert reservation["tickets"][0]["eTicket"] == ASKED_TICKET
    _assert_no_other_traveler(response.text)


@pytest.mark.parametrize("params", [
    {},
    {"origin": "BAH", "airline": "GF"},
    {"date": DATE, "airline": "GF"},
    {"date": DATE, "origin": "BAH"},
])
def test_reservation_locator_requires_date_origin_and_airline(api, params):
    _store_two_reservation_departures("GF", "BAH", "GF", "BOM")

    response = api.get(f"/flights/{FLIGHT}/reservations/{PNR}", params=params)

    _assert_required_scope_rejected(response)
