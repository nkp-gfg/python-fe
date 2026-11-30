"""Marketing carrier name from Trip Search Air/Banner must survive ingestion.

Sabre defines Air/Banner as the marketing airline name. convert_reservations
stores the airline code and drops Banner, and ReservationsResponse has no
field for that name, so both reservation lookups omit it.

These tests fail until each stored air segment copies Banner to
marketingAirlineName and both lookup responses include that field next to
marketingAirline. They use the committed GF2057 Trip Search capture and the
same parse and extract methods as SabreClient.get_reservations.
"""

import copy
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes import reservations as reservation_routes
from backend.feeder import storage
from backend.feeder.converter import _ensure_list, _strip_ns, convert_reservations
from backend.sabre.client import SabreClient

SAMPLE = (
    os.path.join(os.path.dirname(__file__), "..", "..", "sample_data", "sample_xmlfiles")
    + "/Trip_SearchRS_GF2057_BOM_2026-03-18.xml"
)
AIR_INDIA_BANNER = "MARKETED BY AIR INDIA LTD."
GULF_AIR_BANNER = "MARKETED BY GULF AIR"
NAME_FIELD = "marketingAirlineName"


def _trip_search_body():
    """Parse the captured SOAP envelope the way get_reservations does."""
    client = SabreClient.__new__(SabreClient)
    with open(SAMPLE, encoding="utf-8") as handle:
        xml_text = handle.read()
    parsed = client._parse_xml(xml_text)
    return client._extract_body(parsed, "Trip_SearchRS")


def _expected_banners(body):
    """Air segments whose Banner the parser kept, keyed like stored segments."""
    data = _strip_ns(body)
    raw_reservations = _ensure_list(
        ((data.get("ReservationsList") or {}).get("Reservations") or {}).get("Reservation", [])
    )
    expected = []
    for reservation in raw_reservations:
        pnr = reservation.get("@Locator", "")
        inner = (reservation.get("GetReservationRS") or {}).get("Reservation") or {}
        passenger_reservation = inner.get("PassengerReservation") or {}
        raw_segments = _ensure_list(
            (passenger_reservation.get("Segments") or {}).get("Segment", [])
        )
        for segment in raw_segments:
            air = segment.get("Air") or {}
            if not isinstance(air, dict) or not air:
                continue
            banner = air.get("Banner")
            if not isinstance(banner, str) or not banner.strip():
                continue
            expected.append({
                "pnr": pnr,
                "marketingAirline": str(air.get("MarketingAirlineCode", "")),
                "flightNumber": str(air.get("FlightNumber", "")),
                "departureAirport": air.get("DepartureAirport", ""),
                "arrivalAirport": air.get("ArrivalAirport", ""),
                "departureDate": air.get("DepartureDateTime", ""),
                "banner": banner,
            })
    return expected


def _identity(segment):
    return (
        segment["pnr"],
        str(segment.get("marketingAirline", "")),
        str(segment.get("flightNumber", "")),
        segment.get("departureAirport", ""),
        segment.get("arrivalAirport", ""),
        segment.get("departureDate", ""),
    )


def _assert_unique(expected):
    keys = [_identity(item) for item in expected]
    assert len(keys) == len(set(keys))
    assert len(expected) > 0


def _assert_names(reservations, expected):
    found = {}
    for reservation in reservations:
        pnr = reservation.get("pnr", "")
        for segment in reservation.get("segments") or []:
            found[_identity({**segment, "pnr": pnr})] = segment
    missing = []
    for item in expected:
        segment = found.get(_identity(item))
        if segment is None:
            missing.append(_identity(item))
            continue
        assert segment.get("marketingAirline") == item["marketingAirline"]
        assert segment.get(NAME_FIELD) == item["banner"], (
            f"{item['pnr']} {item['marketingAirline']}{item['flightNumber']} "
            f"{item['departureAirport']}-{item['arrivalAirport']} "
            f"has {NAME_FIELD}={segment.get(NAME_FIELD)!r}, "
            f"Trip Search Banner was {item['banner']!r}"
        )
    assert not missing, f"stored segments missing for {missing[:5]}"


class _InsertResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _MemoryCollection:
    """In-process stand-in for the collection methods this path calls.

    insert_one keeps every field. find_one returns a copy of the stored
    document. Neither method renames or drops Banner.
    """

    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        stored = copy.deepcopy(doc)
        stored.setdefault("_id", f"mem-{len(self.docs)}")
        self.docs.append(stored)
        return _InsertResult(stored["_id"])

    def find_one(self, filter=None, *args, **kwargs):
        query = filter or {}
        matches = [doc for doc in self.docs if _query_matches(doc, query)]
        sort = kwargs.get("sort")
        if sort is None and args:
            sort = args[0] if isinstance(args[0], list) else None
        if sort:
            for field, direction in reversed(sort):
                matches.sort(
                    key=lambda doc, field=field: _sort_value(doc, field),
                    reverse=direction < 0,
                )
        if not matches:
            return None
        return copy.deepcopy(matches[0])


class _MemoryDB:
    def __init__(self):
        self._collections = {}

    def __getitem__(self, name):
        return self._collections.setdefault(name, _MemoryCollection())


def _sort_value(doc, field):
    value = doc.get(field)
    if value is None:
        return ""
    return value


def _query_matches(doc, query):
    for key, expected in query.items():
        if key == "reservations.pnr":
            reservations = doc.get("reservations") or []
            if not any(item.get("pnr") == expected for item in reservations):
                return False
            continue
        actual = doc.get(key)
        if isinstance(expected, dict) and "$lte" in expected:
            if actual is None or actual > expected["$lte"]:
                return False
            continue
        if actual != expected:
            return False
    return True


@pytest.fixture
def capture():
    body = _trip_search_body()
    expected = _expected_banners(body)
    _assert_unique(expected)
    return body, expected


@pytest.fixture
def client(capture):
    body, expected = capture
    converted = convert_reservations(body, "GF", "2057", "BOM", "2026-03-18")
    db = _MemoryDB()
    storage.init_db(db)
    storage.store_reservations(converted)
    storage.store_snapshot(
        request_id="req-marketing-banner",
        airline="GF",
        flight_number="2057",
        origin="BOM",
        departure_date="2026-03-18",
        snapshot_type="reservations",
        data=converted,
    )
    original_get_db = reservation_routes.get_db
    reservation_routes.get_db = lambda: db
    app = FastAPI()
    app.include_router(reservation_routes.router)
    test_client = TestClient(app)
    try:
        yield test_client, db, expected, converted
    finally:
        reservation_routes.get_db = original_get_db
        storage.init_db(None)


def test_capture_parses_marketing_banners(capture):
    _, expected = capture
    banners = {item["banner"] for item in expected}
    assert AIR_INDIA_BANNER in banners
    assert GULF_AIR_BANNER in banners
    connecting = {}
    for item in expected:
        connecting.setdefault(item["pnr"], set()).add(item["banner"])
    assert any(
        AIR_INDIA_BANNER in names and GULF_AIR_BANNER in names
        for names in connecting.values()
    )


def test_convert_reservations_stores_marketing_airline_name(capture):
    body, expected = capture
    doc = convert_reservations(body, "GF", "2057", "BOM", "2026-03-18")
    _assert_names(doc["reservations"], expected)


def test_stored_reservation_document_keeps_marketing_airline_name(client):
    _, db, expected, _converted = client
    stored = db["reservations"].docs[0]
    _assert_names(stored["reservations"], expected)
    snapshot = db["snapshots"].docs[0]
    assert snapshot["snapshotType"] == "reservations"
    assert snapshot["sequenceNumber"] == 1
    _assert_names(snapshot["data"]["reservations"], expected)


def test_flight_reservation_list_returns_marketing_airline_name(client):
    test_client, _db, expected, _converted = client
    response = test_client.get(
        "/flights/2057/reservations",
        params={"origin": "BOM", "date": "2026-03-18"},
    )
    assert response.status_code == 200, response.text[:500]
    _assert_names(response.json()["reservations"], expected)


def test_historical_reservation_list_returns_marketing_airline_name(client):
    test_client, _db, expected, _converted = client
    response = test_client.get(
        "/flights/2057/reservations",
        params={"origin": "BOM", "date": "2026-03-18", "snapshot_sequence": 1},
    )
    assert response.status_code == 200, response.text[:500]
    _assert_names(response.json()["reservations"], expected)


def test_record_locator_lookup_returns_marketing_airline_name(client):
    test_client, _db, expected, _converted = client
    by_pnr = {}
    for item in expected:
        by_pnr.setdefault(item["pnr"], []).append(item)
    connecting_pnr = next(
        pnr
        for pnr, items in by_pnr.items()
        if {item["banner"] for item in items} >= {AIR_INDIA_BANNER, GULF_AIR_BANNER}
    )
    response = test_client.get(
        f"/flights/2057/reservations/{connecting_pnr}",
        params={"date": "2026-03-18"},
    )
    assert response.status_code == 200, response.text[:500]
    body = response.json()
    assert body["flightNumber"] == "2057"
    assert [item["pnr"] for item in body["reservations"]] == [connecting_pnr]
    _assert_names(body["reservations"], by_pnr[connecting_pnr])
