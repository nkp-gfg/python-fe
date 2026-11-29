"""Seated-child marker lost when Trip Search reservations are converted.

Sabre nameType is only I (infant) or S (standard). A seated child on the
committed GF2057 Trip Search response is nameType S with referenceNumber C02.
These tests require that reference number to be stored and returned, and
require isChild to be true only when nameType is S and referenceNumber starts
with C.

They fail until that contract is implemented. The reservations table is
covered by frontend/components/dashboard/reservation-view.child.test.mjs,
which renders the real component and expects the Type cell to read CHD.

Run from the repository root:

    python3 -m pip install -r requirements.txt pytest
    python3 -m pytest backend/tests/test_reservation_child_marker.py

    cd frontend
    npm ci
    npm install --no-save --ignore-scripts esbuild happy-dom
    node --test --test-force-exit components/dashboard/reservation-view.child.test.mjs
"""

import json
import os
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes import reservations as reservations_route
from backend.feeder.converter import convert_passenger_list, convert_reservations
from backend.sabre.client import SabreClient

_REPO = Path(__file__).resolve().parents[2]
_TRIP_SEARCH = (
    _REPO
    / "sample_data"
    / "sample_xmlfiles"
    / "Trip_SearchRS_GF2057_BOM_2026-03-19.xml"
)
_PASSENGER_LIST = (
    _REPO
    / "sample_data"
    / "sample_xmlfiles"
    / "GetPassengerListRS_GF2057_BOM_2026-03-19.xml"
)

_AIRLINE = "GF"
_FLIGHT = "2057"
_ORIGIN = "BOM"
_DATE = "2026-03-19"


def _soap_body(xml_text, response_key):
    """Parse SOAP with the same helpers SabreClient.get_reservations uses."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(None, parsed, response_key)


def _convert_trip_search(xml_text, flight_number=_FLIGHT):
    body = _soap_body(xml_text, "Trip_SearchRS")
    doc = convert_reservations(body, _AIRLINE, flight_number, _ORIGIN, _DATE)
    # The API strips the archived payload before responding. Keep it out of
    # assertions so a failure cannot dump that payload.
    doc.pop("_raw", None)
    return doc


def _marker(passenger):
    return {
        "nameId": passenger.get("nameId"),
        "nameType": passenger.get("nameType"),
        "referenceNumber": passenger.get("referenceNumber", "<missing>"),
        "isChild": passenger.get("isChild", "<missing>"),
    }


def _expected_child(name_type, reference_number):
    return name_type == "S" and str(reference_number).startswith("C")


def _index_passengers(doc):
    indexed = {}
    for reservation in doc.get("reservations", []):
        for passenger in reservation.get("passengers", []):
            indexed[(reservation.get("pnr"), passenger.get("nameId"))] = passenger
    return indexed


def _find(doc, pnr, name_id):
    passenger = _index_passengers(doc).get((pnr, name_id))
    assert passenger is not None, (pnr, name_id)
    return passenger


class _Collection:
    def __init__(self, docs):
        self.docs = list(docs)

    def find_one(self, query, sort=None):
        matches = [doc for doc in self.docs if _query_matches(doc, query)]
        if not matches:
            return None
        if sort:
            for field, direction in reversed(sort):
                matches.sort(key=lambda doc: doc.get(field) or "", reverse=direction < 0)
        return matches[0]


class _Database:
    def __init__(self, collections):
        self._collections = collections

    def __getitem__(self, name):
        return self._collections[name]


def _query_matches(doc, query):
    for key, expected in query.items():
        if isinstance(expected, dict) and set(expected) == {"$lte"}:
            value = doc.get(key)
            if value is None or value > expected["$lte"]:
                return False
            continue
        if "." in key:
            head, tail = key.split(".", 1)
            items = doc.get(head)
            if not isinstance(items, list):
                return False
            if not any(
                _query_matches(item, {tail: expected})
                for item in items
                if isinstance(item, dict)
            ):
                return False
            continue
        if doc.get(key) != expected:
            return False
    return True


def _client_for(database):
    app = FastAPI()
    app.include_router(reservations_route.router)
    return TestClient(app), database


@pytest.fixture(scope="module")
def gf2057_reservations():
    xml_text = _TRIP_SEARCH.read_text(encoding="utf-8")
    return _convert_trip_search(xml_text)


@pytest.fixture
def reservations_client(monkeypatch, gf2057_reservations):
    database = _Database(
        {
            "reservations": _Collection([gf2057_reservations]),
            "snapshots": _Collection(
                [
                    {
                        "flightNumber": _FLIGHT,
                        "snapshotType": "reservations",
                        "sequenceNumber": 3,
                        "origin": _ORIGIN,
                        "departureDate": _DATE,
                        "capturedAt": "2026-03-19T13:55:50Z",
                        "data": gf2057_reservations,
                    }
                ]
            ),
        }
    )
    monkeypatch.setattr(reservations_route, "get_db", lambda: database)
    client, _database = _client_for(database)
    return client


def test_route_declares_response_model_for_reservation_list():
    """The list endpoint filters through ReservationsResponse. The by-pnr
    endpoint returns the stored document with no response model.

    FastAPI 0.165 keeps included routers on app.routes as _IncludedRouter, so
    the response model is read from the APIRouter routes themselves.
    """
    by_path = {
        route.path: route
        for route in reservations_route.router.routes
        if isinstance(route, APIRoute)
    }
    listing = by_path["/flights/{flight_number}/reservations"]
    by_pnr = by_path["/flights/{flight_number}/reservations/{pnr}"]
    assert listing.response_model is reservations_route.ReservationsResponse
    assert by_pnr.response_model is None


def test_committed_trip_search_stores_reference_and_child_marker(gf2057_reservations):
    seated = _find(gf2057_reservations, "NDXQDR", "02.01")
    adult = _find(gf2057_reservations, "NDXQDR", "01.01")
    assert _marker(seated) == {
        "nameId": "02.01",
        "nameType": "S",
        "referenceNumber": "C02",
        "isChild": True,
    }
    assert _marker(adult) == {
        "nameId": "01.01",
        "nameType": "S",
        "referenceNumber": "A01",
        "isChild": False,
    }

    for (pnr, name_id), passenger in _index_passengers(gf2057_reservations).items():
        reference = passenger.get("referenceNumber", "<missing>")
        name_type = passenger.get("nameType")
        assert reference != "<missing>", (pnr, name_id)
        assert passenger.get("isChild") is _expected_child(name_type, reference)


def test_reference_rule_on_synthetic_trip_search_shapes():
    """Same parser and converter, including a one-passenger element (xmltodict
    emits a dict, not a list) and an infant whose reference starts with C."""
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <Trip_SearchRS>
      <ReservationsList NumberResults="2">
        <Reservations>
          <Reservation Locator="MANY01">
            <GetReservationRS>
              <Reservation numberInParty="5" numberOfInfants="1">
                <BookingDetails><RecordLocator>MANY01</RecordLocator></BookingDetails>
                <PassengerReservation>
                  <Passengers>
                    <Passenger nameId="01.01" nameType="S" referenceNumber="A01">
                      <LastName>ADULT</LastName><FirstName>ONE</FirstName>
                    </Passenger>
                    <Passenger nameId="02.01" nameType="S" referenceNumber="C02">
                      <LastName>CHILD</LastName><FirstName>TWO</FirstName>
                    </Passenger>
                    <Passenger nameId="03.01" nameType="S" referenceNumber="C">
                      <LastName>CHILD</LastName><FirstName>BARE</FirstName>
                    </Passenger>
                    <Passenger nameId="04.01" nameType="I" referenceNumber="C02">
                      <LastName>INFANT</LastName><FirstName>WITHC</FirstName>
                    </Passenger>
                    <Passenger nameId="05.01" nameType="I">
                      <LastName>INFANT</LastName><FirstName>PLAIN</FirstName>
                    </Passenger>
                    <Passenger nameId="06.01" nameType="S">
                      <LastName>ADULT</LastName><FirstName>NOREF</FirstName>
                    </Passenger>
                  </Passengers>
                </PassengerReservation>
              </Reservation>
            </GetReservationRS>
          </Reservation>
          <Reservation Locator="ONE001">
            <GetReservationRS>
              <Reservation numberInParty="1" numberOfInfants="0">
                <BookingDetails><RecordLocator>ONE001</RecordLocator></BookingDetails>
                <PassengerReservation>
                  <Passengers>
                    <Passenger nameId="01.01" nameType="S" referenceNumber="C07">
                      <LastName>ONLY</LastName><FirstName>CHILD</FirstName>
                    </Passenger>
                  </Passengers>
                </PassengerReservation>
              </Reservation>
            </GetReservationRS>
          </Reservation>
        </Reservations>
      </ReservationsList>
    </Trip_SearchRS>
  </soap-env:Body>
</soap-env:Envelope>
"""
    doc = _convert_trip_search(xml_text, flight_number="1")
    expected = {
        ("MANY01", "01.01"): ("S", "A01", False),
        ("MANY01", "02.01"): ("S", "C02", True),
        ("MANY01", "03.01"): ("S", "C", True),
        ("MANY01", "04.01"): ("I", "C02", False),
        ("MANY01", "05.01"): ("I", "", False),
        ("MANY01", "06.01"): ("S", "", False),
        ("ONE001", "01.01"): ("S", "C07", True),
    }
    assert set(_index_passengers(doc)) == set(expected)
    for key, (name_type, reference, is_child) in expected.items():
        assert _marker(_find(doc, *key)) == {
            "nameId": key[1],
            "nameType": name_type,
            "referenceNumber": reference,
            "isChild": is_child,
        }


def _passenger_from_response(payload, pnr, name_id):
    reservations = payload.get("reservations") or []
    match = [item for item in reservations if item.get("pnr") == pnr]
    assert len(match) == 1
    found = [item for item in match[0].get("passengers") or [] if item.get("nameId") == name_id]
    assert len(found) == 1
    return found[0]


def test_reservations_list_returns_child_marker(reservations_client):
    response = reservations_client.get(
        f"/flights/{_FLIGHT}/reservations",
        params={"origin": _ORIGIN, "date": _DATE},
    )
    assert response.status_code == 200, response.status_code
    seated = _passenger_from_response(response.json(), "NDXQDR", "02.01")
    assert _marker(seated) == {
        "nameId": "02.01",
        "nameType": "S",
        "referenceNumber": "C02",
        "isChild": True,
    }


def test_reservations_as_of_snapshot_returns_child_marker(reservations_client):
    response = reservations_client.get(
        f"/flights/{_FLIGHT}/reservations",
        params={"origin": _ORIGIN, "date": _DATE, "snapshot_sequence": 3},
    )
    assert response.status_code == 200, response.status_code
    seated = _passenger_from_response(response.json(), "NDXQDR", "02.01")
    assert _marker(seated)["referenceNumber"] == "C02"
    assert _marker(seated)["isChild"] is True
    assert _marker(seated)["nameType"] == "S"


def test_reservation_by_pnr_returns_child_marker(reservations_client):
    response = reservations_client.get(
        f"/flights/{_FLIGHT}/reservations/NDXQDR",
        params={"date": _DATE},
    )
    assert response.status_code == 200, response.status_code
    seated = _passenger_from_response(response.json(), "NDXQDR", "02.01")
    adult = _passenger_from_response(response.json(), "NDXQDR", "01.01")
    assert _marker(seated)["referenceNumber"] == "C02"
    assert _marker(seated)["isChild"] is True
    assert _marker(adult)["referenceNumber"] == "A01"
    assert _marker(adult)["isChild"] is False


def test_passenger_list_keeps_chd_for_same_booking():
    """The manifest path already marks this traveler from edit code CHD.
    Reservation conversion is the path that drops the child marker."""
    xml_text = _PASSENGER_LIST.read_text(encoding="utf-8")
    body = _soap_body(xml_text, "GetPassengerListRS")
    doc = convert_passenger_list(body, _AIRLINE, _FLIGHT, _DATE, _ORIGIN)
    doc.pop("_raw", None)
    children = [
        passenger
        for passenger in doc["passengers"]
        if passenger.get("pnr") == "NDXQDR" and "CHD" in (passenger.get("editCodes") or [])
    ]
    assert len(children) == 1
    assert children[0]["isChild"] is True
    assert doc["childCount"] >= 1


def test_list_response_is_json_encoded_by_the_response_model(reservations_client):
    """A second lookup of the stored document must not be required for the
    marker to survive the response model. The bytes are the response body."""
    response = reservations_client.get(
        f"/flights/{_FLIGHT}/reservations",
        params={"origin": _ORIGIN, "date": _DATE},
    )
    assert response.status_code == 200, response.status_code
    payload = json.loads(response.content)
    seated = _passenger_from_response(payload, "NDXQDR", "02.01")
    assert _marker(seated) == {
        "nameId": "02.01",
        "nameType": "S",
        "referenceNumber": "C02",
        "isChild": True,
    }
