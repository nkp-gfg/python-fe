"""Fare-banner contract for Trip Search booking headers.

Sabre BookingDetails may contain one or more Header values (the branded fare,
such as BLUE FALCON). Ingestion must store every header as one string, and
both reservation reads must return that string so the reservation card can
print it.

These tests fail while ReservationRecord omits bookingHeader, and while
repeated Header elements are stored as a list.
"""

import copy
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes import reservations as reservations_route
from backend.feeder.converter import convert_reservations
from backend.sabre.client import SabreClient


# Repeated Header elements become one badge string, in document order.
HEADER_SEPARATOR = " "


TRIP_SEARCH_XML = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <Trip_SearchRS TimeStamp="2026-03-18T02:54:37" Version="4.5.0">
      <Success>Success</Success>
      <ReservationsList NumberResults="3" NumberPages="1" TotalResults="3">
        <Reservations>
          <Reservation Locator="AAA111">
            <stl19:GetReservationRS xmlns:stl19="http://webservices.sabre.com/pnrbuilder/v1_19" Version="1.19.0">
              <stl19:Reservation numberInParty="1" numberOfInfants="0">
                <stl19:BookingDetails>
                  <stl19:Header>BLUE FALCON</stl19:Header>
                  <stl19:RecordLocator>AAA111</stl19:RecordLocator>
                </stl19:BookingDetails>
              </stl19:Reservation>
            </stl19:GetReservationRS>
          </Reservation>
          <Reservation Locator="BBB222">
            <stl19:GetReservationRS xmlns:stl19="http://webservices.sabre.com/pnrbuilder/v1_19" Version="1.19.0">
              <stl19:Reservation numberInParty="2" numberOfInfants="0">
                <stl19:BookingDetails>
                  <stl19:Header>SILVER FALCON</stl19:Header>
                  <stl19:Header>BLUE FALCON</stl19:Header>
                  <stl19:RecordLocator>BBB222</stl19:RecordLocator>
                </stl19:BookingDetails>
              </stl19:Reservation>
            </stl19:GetReservationRS>
          </Reservation>
          <Reservation Locator="CCC333">
            <stl19:GetReservationRS xmlns:stl19="http://webservices.sabre.com/pnrbuilder/v1_19" Version="1.19.0">
              <stl19:Reservation numberInParty="1" numberOfInfants="0">
                <stl19:BookingDetails>
                  <stl19:RecordLocator>CCC333</stl19:RecordLocator>
                </stl19:BookingDetails>
              </stl19:Reservation>
            </stl19:GetReservationRS>
          </Reservation>
        </Reservations>
      </ReservationsList>
    </Trip_SearchRS>
  </soap-env:Body>
</soap-env:Envelope>
"""


def _trip_search_body(xml_text):
    """Run the same parse and SOAP-body extract the Sabre client uses."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(
        object.__new__(SabreClient), parsed, "Trip_SearchRS"
    )


def converted_reservations():
    """Document ingestion would store for flight GF2057."""
    return convert_reservations(
        _trip_search_body(TRIP_SEARCH_XML),
        "GF",
        "2057",
        "BOM",
        "2026-03-18",
    )


def _matches(doc, query):
    for key, expected in query.items():
        actual = doc.get(key)
        if isinstance(expected, dict) and "$lte" in expected:
            if actual is None or actual > expected["$lte"]:
                return False
        elif actual != expected:
            return False
    return True


class _Collection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        self.docs.append(copy.deepcopy(doc))
        return doc

    def find_one(self, query, sort=None, projection=None):
        matches = [doc for doc in self.docs if _matches(doc, query)]
        if sort:
            for key, direction in reversed(list(sort)):
                matches.sort(
                    key=lambda doc, field=key: (
                        doc.get(field) is None,
                        doc.get(field),
                    ),
                    reverse=direction < 0,
                )
        if not matches:
            return None
        return copy.deepcopy(matches[0])


class _Database:
    def __init__(self):
        self._collections = {}

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = _Collection()
        return self._collections[name]


def _headers_by_pnr(reservations):
    return {row["pnr"]: row.get("bookingHeader", None) for row in reservations}


def _assert_fare_banners(reservations):
    headers = _headers_by_pnr(reservations)
    assert headers["AAA111"] == "BLUE FALCON"
    assert headers["BBB222"] == HEADER_SEPARATOR.join(
        ["SILVER FALCON", "BLUE FALCON"]
    )
    assert isinstance(headers["BBB222"], str)
    assert headers["CCC333"] == ""


def test_converter_joins_every_booking_header():
    """Storage keeps every Header, including a repeated pair, as one string."""
    doc = converted_reservations()
    _assert_fare_banners(doc["reservations"])


@pytest.fixture
def client(monkeypatch):
    database = _Database()
    monkeypatch.setattr(reservations_route, "get_db", lambda: database)
    app = FastAPI()
    app.include_router(reservations_route.router)
    return TestClient(app), database


def test_current_reservations_response_keeps_booking_header(client):
    """GET /flights/{flight}/reservations returns the stored fare banner."""
    http, database = client
    older = converted_reservations()
    older["fetchedAt"] = "2026-03-18T00:00:00Z"
    for row in older["reservations"]:
        row["bookingHeader"] = "STALE FARE"
    current = converted_reservations()
    current["fetchedAt"] = "2026-03-18T02:54:37Z"
    database["reservations"].insert_one(older)
    database["reservations"].insert_one(current)

    response = http.get(
        "/flights/2057/reservations",
        params={"origin": "BOM", "date": "2026-03-18"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["flightNumber"] == "2057"
    _assert_fare_banners(body["reservations"])


def test_snapshot_reservations_response_keeps_booking_header(client):
    """The historical reservation read uses the same response model."""
    http, database = client
    older = converted_reservations()
    for row in older["reservations"]:
        row["bookingHeader"] = "OLD PRODUCT"
    current = converted_reservations()
    newer = converted_reservations()
    for row in newer["reservations"]:
        row["bookingHeader"] = "FUTURE PRODUCT"

    def _snapshot(sequence, data, captured_at):
        return {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-18",
            "snapshotType": "reservations",
            "sequenceNumber": sequence,
            "capturedAt": captured_at,
            "data": data,
        }

    database["snapshots"].insert_one(
        _snapshot(1, older, "2026-03-17T00:00:00Z")
    )
    database["snapshots"].insert_one(
        _snapshot(4, current, "2026-03-18T02:54:37Z")
    )
    database["snapshots"].insert_one(
        _snapshot(9, newer, "2026-03-19T00:00:00Z")
    )

    response = http.get(
        "/flights/2057/reservations",
        params={"origin": "BOM", "date": "2026-03-18", "snapshot_sequence": 4},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    _assert_fare_banners(body["reservations"])
