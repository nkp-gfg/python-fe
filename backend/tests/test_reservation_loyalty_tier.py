"""Confirmed frequent-flyer tier must survive reservation ingestion.

These tests fail while reservation conversion keeps only the first Sabre
FrequentFlyer element. A passenger whose first membership is unconfirmed
(status NO, no tier) and whose later membership is confirmed (status HK,
with a tier) must be stored and displayed with the confirmed membership.

They pass once the active loyalty fields come from that confirmed record.
"""

import asyncio
import copy
from datetime import date, datetime
from pathlib import Path

import mongomock
import pytest
from fastapi import HTTPException

from backend.api.routes import analytics, flights, passengers, reservations
from backend.api.routes.ingestion import SabreIngestRequest, ingest_flight, router as ingestion_router
from backend.feeder.converter import _ensure_list, _strip_ns, convert_reservations
from backend.feeder.runner import _process_api_call
from backend.sabre.client import SabreClient
from backend.sabre.models import ReservationsResponse

SAMPLE_TRIP_SEARCH = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "sample_xmlfiles"
    / "Trip_SearchRS_GF2057_BOM_2026-03-19.xml"
)

_PLACEHOLDER_ENV = {
    "SABRE_BASE_URL": "https://placeholder.invalid",
    "SABRE_CPAID": "GF",
    "SABRE_USERNAME": "placeholder-user",
    "SABRE_PASSWORD": "placeholder-password",
    "SABRE_PSEUDO_CITY_CODE": "placeholder",
    "SABRE_ORGANIZATION": "placeholder",
    "SABRE_DOMAIN": "placeholder",
}


def _confirmed_membership(records):
    """The membership reservation conversion is required to keep."""
    confirmed = [
        record for record in records
        if isinstance(record, dict) and record.get("StatusCode") == "HK"
    ]
    assert confirmed, "input must include a confirmed frequent-flyer record"
    chosen = confirmed[0]
    assert chosen.get("TierLevelNumber"), "confirmed record must carry a tier"
    assert chosen.get("ShortText"), "confirmed record must carry a tier name"
    return {
        "frequentFlyerNumber": chosen.get("Number") or chosen.get("FrequentFlyerNumber") or "",
        "frequentFlyerAirline": chosen.get("AirlineCode") or chosen.get("ReceivingCarrierCode") or "",
        "ffTierLevel": str(chosen.get("TierLevelNumber") or ""),
        "ffTierName": chosen.get("ShortText") or "",
        "ffStatus": chosen.get("StatusCode") or "",
        "ffSupplierCode": chosen.get("SupplierCode") or "",
    }


def _dual_memberships(raw_body):
    """Passengers whose Trip Search body contains more than one membership."""
    data = _strip_ns(raw_body)
    reservations = _ensure_list(
        ((data.get("ReservationsList") or {}).get("Reservations") or {}).get("Reservation")
    )
    found = []
    for reservation in reservations:
        inner = (reservation.get("GetReservationRS") or {}).get("Reservation") or {}
        raw_passengers = _ensure_list(
            ((inner.get("PassengerReservation") or {}).get("Passengers") or {}).get("Passenger")
        )
        for passenger in raw_passengers:
            records = [
                record for record in _ensure_list(passenger.get("FrequentFlyer"))
                if isinstance(record, dict)
            ]
            if len(records) < 2:
                continue
            found.append({
                "pnr": reservation.get("@Locator", ""),
                "lastName": passenger.get("LastName", ""),
                "firstName": passenger.get("FirstName", ""),
                "records": records,
            })
    return found


def _stored_passenger(doc, pnr, last_name):
    for reservation in doc.get("reservations", []):
        if reservation.get("pnr") != pnr:
            continue
        for passenger in reservation.get("passengers", []):
            if passenger.get("lastName") == last_name:
                return passenger
    raise AssertionError(f"stored reservation missing passenger {last_name} on {pnr}")


def _assert_confirmed_active(passenger, records):
    """Active loyalty fields must be the confirmed record, not the first one."""
    assert records[0].get("StatusCode") != "HK"
    assert not records[0].get("TierLevelNumber")
    expected = _confirmed_membership(records)
    unconfirmed_number = records[0].get("Number") or records[0].get("FrequentFlyerNumber") or ""
    assert unconfirmed_number != expected["frequentFlyerNumber"]
    for field, value in expected.items():
        assert passenger.get(field) == value, field
    assert passenger.get("frequentFlyerNumber") != unconfirmed_number


class _MemoryStorage:
    def __init__(self):
        self.reservations = []
        self.raw_bodies = []

    def store_raw_request(self, **kwargs):
        if kwargs.get("api_type") == "Reservations":
            self.raw_bodies.append(kwargs.get("response_json"))
        return "request-id"

    def store_snapshot(self, **kwargs):
        return ("snapshot-id", "checksum", True)

    def store_reservations(self, doc):
        stored = {key: value for key, value in doc.items() if key != "_raw"}
        self.reservations.append(stored)
        return "reservation-id"

    def update_flight_state(self, *args, **kwargs):
        return None


def _install_sabre_http(monkeypatch, response_xml):
    for key, value in _PLACEHOLDER_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(SabreClient, "API_CALL_DELAY", 0)

    def create_session(self):
        self._conversation_id = "placeholder-conversation"
        self._token = "placeholder-token"
        return self._token

    def close_session(self):
        self._token = None

    def post(url, data=None, headers=None, timeout=None):
        action = (headers or {}).get("SOAPAction", "")

        class _Response:
            status_code = 200 if action == "Trip_SearchRQ" else 500
            text = response_xml if action == "Trip_SearchRQ" else "stub-rejected"

        return _Response()

    monkeypatch.setattr(SabreClient, "create_session", create_session)
    monkeypatch.setattr(SabreClient, "close_session", close_session)
    monkeypatch.setattr("backend.sabre.client.requests.post", post)


def _install_storage(monkeypatch):
    memory = _MemoryStorage()
    module = __import__("backend.feeder.storage", fromlist=["storage"])
    for name in (
        "store_raw_request",
        "store_snapshot",
        "store_reservations",
        "update_flight_state",
    ):
        monkeypatch.setattr(module, name, getattr(memory, name))
    return memory


def _query_matches(doc, query):
    for key, expected in query.items():
        if key == "reservations.pnr":
            if not any(item.get("pnr") == expected for item in doc.get("reservations", [])):
                return False
            continue
        if doc.get(key) != expected:
            return False
    return True


class _Collection:
    def __init__(self, documents):
        self.documents = documents

    def find_one(self, query, sort=None):
        for document in self.documents:
            if _query_matches(document, query):
                return copy.deepcopy(document)
        return None


class _Database:
    def __init__(self, collections):
        self.collections = collections

    def __getitem__(self, name):
        return self.collections[name]


@pytest.fixture
def ingested_trip_search(monkeypatch):
    """Run POST /flights/ingest against the captured Trip Search response."""
    xml = SAMPLE_TRIP_SEARCH.read_text(encoding="utf-8")
    _install_sabre_http(monkeypatch, xml)
    memory = _install_storage(monkeypatch)
    payload = SabreIngestRequest(
        airline="GF",
        flightNumber="2057",
        origin="BOM",
        departureDate=date(2026, 3, 19),
        departureDateTime=datetime(2026, 3, 19, 17, 40, 0),
    )
    try:
        asyncio.run(ingest_flight(payload))
    except HTTPException as exc:
        assert exc.status_code not in (401, 403)
    assert memory.reservations, "ingest did not store a reservation document"
    assert memory.raw_bodies, "ingest did not pass the Trip Search body to storage"
    return {"document": memory.reservations[0], "raw": memory.raw_bodies[0]}


def test_ingested_reservation_keeps_confirmed_membership(ingested_trip_search):
    routes = [
        route for route in ingestion_router.routes
        if getattr(route, "path", "") == "/flights/ingest"
        and "POST" in (getattr(route, "methods", None) or set())
    ]
    assert len(routes) == 1
    assert routes[0].dependant.dependencies == []

    raw = ingested_trip_search["raw"]
    document = ingested_trip_search["document"]
    dual = _dual_memberships(raw)
    assert dual, "Trip Search body has no repeated FrequentFlyer list"
    for passenger in dual:
        stored = _stored_passenger(document, passenger["pnr"], passenger["lastName"])
        _assert_confirmed_active(stored, passenger["records"])


def test_dashboard_counts_confirmed_tier(ingested_trip_search):
    raw = ingested_trip_search["raw"]
    document = copy.deepcopy(ingested_trip_search["document"])
    dual = _dual_memberships(raw)
    assert len(dual) == 1
    target = dual[0]
    expected = _confirmed_membership(target["records"])
    document["reservations"] = [
        reservation for reservation in document["reservations"]
        if reservation.get("pnr") == target["pnr"]
    ]
    payload = flights._build_dashboard_payload(
        None, None, "BOM", "2026-03-19", {}, reservation_doc=document,
    )
    summary = payload["specialRequestsSummary"]
    assert summary["frequentFlyers"] == 1
    assert summary["ffTiers"] == {expected["ffTierName"]: 1}


def test_passenger_list_enrichment_uses_confirmed_tier(monkeypatch, ingested_trip_search):
    raw = ingested_trip_search["raw"]
    document = ingested_trip_search["document"]
    target = _dual_memberships(raw)[0]
    expected = _confirmed_membership(target["records"])
    passenger_doc = {
        "flightNumber": "2057",
        "origin": "BOM",
        "departureDate": "2026-03-19",
        "passengers": [{
            "pnr": target["pnr"],
            "lastName": target["lastName"],
            "firstName": target["firstName"],
        }],
    }
    database = _Database({
        "passenger_list": _Collection([passenger_doc]),
        "reservations": _Collection([document]),
    })
    monkeypatch.setattr(passengers, "get_db", lambda: database)
    result = passengers.get_passengers(
        "2057", origin="BOM", date="2026-03-19", snapshot_sequence=None,
    )
    enriched = result["passengers"][0]
    assert enriched.get("ffTierLevel") == expected["ffTierLevel"]
    assert enriched.get("ffTierName") == expected["ffTierName"]
    assert enriched.get("ffStatus") == expected["ffStatus"]


def test_reservation_reads_return_confirmed_membership(monkeypatch, ingested_trip_search):
    raw = ingested_trip_search["raw"]
    document = ingested_trip_search["document"]
    target = _dual_memberships(raw)[0]
    expected = _confirmed_membership(target["records"])
    database = _Database({"reservations": _Collection([document])})
    monkeypatch.setattr(reservations, "get_db", lambda: database)

    by_pnr = reservations.get_reservation_by_pnr(
        "2057", target["pnr"], date="2026-03-19",
    )
    stored = _stored_passenger(by_pnr, target["pnr"], target["lastName"])
    _assert_confirmed_active(stored, target["records"])

    listed = reservations.get_reservations(
        "2057", origin="BOM", date="2026-03-19", snapshot_sequence=None,
    )
    modeled = ReservationsResponse.model_validate(listed)
    echoed = modeled.model_dump()["reservations"]
    match = next(item for item in echoed if item["pnr"] == target["pnr"])
    passenger = next(item for item in match["passengers"] if item["lastName"] == target["lastName"])
    assert passenger["frequentFlyerNumber"] == expected["frequentFlyerNumber"]
    assert passenger["frequentFlyerAirline"] == expected["frequentFlyerAirline"]


def test_network_analytics_counts_confirmed_tier(monkeypatch, ingested_trip_search):
    raw = ingested_trip_search["raw"]
    document = copy.deepcopy(ingested_trip_search["document"])
    target = _dual_memberships(raw)[0]
    expected = _confirmed_membership(target["records"])
    document["reservations"] = [
        reservation for reservation in document["reservations"]
        if reservation.get("pnr") == target["pnr"]
    ]
    client = mongomock.MongoClient()
    database = client["falconeye"]
    database.reservations.insert_one(document)
    database.passenger_list.insert_one({
        "flightNumber": "2057",
        "origin": "BOM",
        "departureDate": "2026-03-19",
        "fetchedAt": "2026-03-19T00:00:00Z",
        "totalPassengers": 1,
        "adultCount": 1,
        "childCount": 0,
        "infantCount": 0,
        "totalSouls": 1,
        "cabinSummary": [{"cabin": "Y", "count": 1, "authorized": 100}],
        "passengers": [],
    })
    database.flights.insert_one({
        "airline": "GF",
        "flightNumber": "2057",
        "origin": "BOM",
        "departureDate": "2026-03-19",
        "fetchedAt": "2026-03-19T00:00:00Z",
    })
    monkeypatch.setattr(analytics, "get_db", lambda: database)
    result = analytics._run_network_analytics(
        "2026-03-19", "2026-03-19", origin="BOM", flight_number="2057",
    )
    assert result["loyaltyDistribution"] == [{
        "tier": expected["ffTierLevel"],
        "tierName": "Blue" if expected["ffTierLevel"] == "8" else expected["ffTierName"],
        "count": 1,
    }]


_SYNTHETIC_TRIP_SEARCH = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <Trip_SearchRS>
      <ReservationsList NumberResults="1">
        <Reservations>
          <Reservation Locator="AAAAAA">
            <stl19:GetReservationRS xmlns:stl19="http://webservices.sabre.com/pnrbuilder/v1_19">
              <stl19:Reservation numberInParty="2">
                <stl19:PassengerReservation>
                  <stl19:Passengers>
                    <stl19:Passenger>
                      <stl19:LastName>ONE</stl19:LastName>
                      <stl19:FirstName>ONLY</stl19:FirstName>
                      <stl19:FrequentFlyer id="1">
                        <stl19:SupplierCode>GF</stl19:SupplierCode>
                        <stl19:Number>11111111</stl19:Number>
                        <stl19:TierLevelNumber>1</stl19:TierLevelNumber>
                        <stl19:ShortText>GLD</stl19:ShortText>
                        <stl19:ReceivingCarrierCode>GF</stl19:ReceivingCarrierCode>
                        <stl19:StatusCode>HK</stl19:StatusCode>
                      </stl19:FrequentFlyer>
                    </stl19:Passenger>
                    <stl19:Passenger>
                      <stl19:LastName>TWO</stl19:LastName>
                      <stl19:FirstName>RECORDS</stl19:FirstName>
                      <stl19:FrequentFlyer id="2">
                        <stl19:SupplierCode>GF</stl19:SupplierCode>
                        <stl19:Number>99999999999</stl19:Number>
                        <stl19:ReceivingCarrierCode>GF</stl19:ReceivingCarrierCode>
                        <stl19:StatusCode>NO</stl19:StatusCode>
                      </stl19:FrequentFlyer>
                      <stl19:FrequentFlyer id="3">
                        <stl19:SupplierCode>GF</stl19:SupplierCode>
                        <stl19:Number>22222222</stl19:Number>
                        <stl19:TierLevelNumber>4</stl19:TierLevelNumber>
                        <stl19:ShortText>BRZ</stl19:ShortText>
                        <stl19:ReceivingCarrierCode>GF</stl19:ReceivingCarrierCode>
                        <stl19:StatusCode>HK</stl19:StatusCode>
                      </stl19:FrequentFlyer>
                    </stl19:Passenger>
                  </stl19:Passengers>
                </stl19:PassengerReservation>
              </stl19:Reservation>
            </stl19:GetReservationRS>
          </Reservation>
        </Reservations>
      </ReservationsList>
    </Trip_SearchRS>
  </soap-env:Body>
</soap-env:Envelope>
"""


def test_repeated_frequent_flyer_elements_keep_confirmed_membership(monkeypatch):
    """Same selection rule through get_reservations and the storage pipeline."""
    _install_sabre_http(monkeypatch, _SYNTHETIC_TRIP_SEARCH)
    memory = _install_storage(monkeypatch)
    client = SabreClient()
    client._token = "placeholder-token"
    client._conversation_id = "placeholder-conversation"
    raw, _xml, meta = client.get_reservations(
        "GF", "2057", "BOM", "2026-03-19T17:40:00",
    )
    flight_info = {
        "airline": "GF",
        "flightNumber": "2057",
        "origin": "BOM",
        "departureDate": "2026-03-19",
    }
    _process_api_call(
        "Reservations",
        "reservations",
        flight_info,
        raw,
        _xml,
        meta,
        convert_reservations,
        (raw, "GF", "2057", "BOM", "2026-03-19"),
    )
    document = memory.reservations[0]
    single = _stored_passenger(document, "AAAAAA", "ONE")
    assert single["frequentFlyerNumber"] == "11111111"
    assert single["ffTierLevel"] == "1"
    assert single["ffTierName"] == "GLD"
    assert single["ffStatus"] == "HK"
    repeated = _stored_passenger(document, "AAAAAA", "TWO")
    parsed = _dual_memberships(raw)
    assert len(parsed) == 1
    _assert_confirmed_active(repeated, parsed[0]["records"])
