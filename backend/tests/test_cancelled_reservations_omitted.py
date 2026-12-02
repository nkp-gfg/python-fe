"""Cancelled bookings must be stored with the flight reservation snapshot.

Trip_SearchRQ SearchType is defined in
sabre_docs/Trip_Search_4.5.0-WSDL/ts/Trip_SearchRQ_2.11.0.xsd (SearchType
enumeration and the ReturnOptions annotation): ACTIVE returns active PNRs
only, INACTIVE returns inactive PNRs only, and BOTH returns both. The
collection notes in sabre-webservices/v2-Get Reservation.bru describe
INACTIVE as cancelled bookings, BOTH as every booking, and ACTIVE as the
default when the attribute is omitted.

The stand-in below applies only those rules. It does not decide which
SearchType the product sends. The product builds the SOAP body, posts it,
parses the response, converts it, and stores it. These tests fail while
ingestion asks only for active records.
"""

import copy
import os

os.environ["SABRE_API_DELAY_SECONDS"] = "0"
os.environ["SABRE_BASE_URL"] = "http://sabre.invalid"
os.environ["SABRE_CPAID"] = "GF"
os.environ["SABRE_USERNAME"] = "placeholder-user"
os.environ["SABRE_PASSWORD"] = "placeholder-password"
os.environ["SABRE_PSEUDO_CITY_CODE"] = "BAH"
os.environ["SABRE_ORGANIZATION"] = "GF"
os.environ["SABRE_DOMAIN"] = "GF"

import requests
import xmltodict
import pytest
from fastapi.testclient import TestClient

from backend.api import database as api_database
from backend.api import main as api_main
from backend.api.routes import reservations as reservations_route
from backend.feeder import storage
from backend.sabre.client import SabreClient
from backend.tasks import ingestion as ingestion_task

ACTIVE_PNR = "ACTIVE01"
CANCELLED_PNR = "CANCEL1"
ACTIVE_PASSENGER = ("ALI", "ACTIVE")
CANCELLED_PASSENGER = ("NOOR", "CANCELLED")


class _Response:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, key, direction=None):
        if direction is None and isinstance(key, list):
            for field, way in reversed(key):
                self.docs.sort(
                    key=lambda doc, field=field: _sort_key(doc.get(field)),
                    reverse=way == -1,
                )
        else:
            self.docs.sort(
                key=lambda doc: _sort_key(doc.get(key)),
                reverse=direction == -1,
            )
        return self

    def limit(self, count):
        self.docs = self.docs[:count]
        return self

    def __iter__(self):
        return iter(self.docs)


class _Collection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        stored = copy.deepcopy(doc)
        stored.setdefault("_id", f"id-{len(self.docs)}")
        self.docs.append(stored)

        class _Result:
            inserted_id = stored["_id"]

        return _Result()

    def insert_many(self, docs):
        ids = [self.insert_one(doc).inserted_id for doc in docs]

        class _Result:
            inserted_ids = ids

        return _Result()

    def find_one(self, query=None, sort=None, projection=None):
        matches = [copy.deepcopy(doc) for doc in self.docs if _match(doc, query or {})]
        if sort:
            matches = list(_Cursor(matches).sort(sort))
        return matches[0] if matches else None

    def find(self, query=None, projection=None, sort=None, **kwargs):
        matches = [copy.deepcopy(doc) for doc in self.docs if _match(doc, query or {})]
        cursor = _Cursor(matches)
        if sort:
            cursor.sort(sort)
        return cursor

    def update_one(self, query, update, upsert=False):
        matches = [doc for doc in self.docs if _match(doc, query or {})]
        if not matches:
            if not upsert:
                return
            created = copy.deepcopy(update.get("$setOnInsert", {}))
            _apply_update(created, update, on_insert=False)
            created.setdefault("_id", f"id-{len(self.docs)}")
            self.docs.append(created)
            return
        _apply_update(matches[0], update, on_insert=False)

    def index_information(self):
        return {}

    def drop_index(self, name):
        return None

    def create_index(self, keys, **kwargs):
        return kwargs.get("name")


class _Database:
    def __init__(self):
        self._collections = {}

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = _Collection()
        return self._collections[name]

    def command(self, command_name, *args, **kwargs):
        if command_name == "ping":
            return {"ok": 1}
        raise AssertionError(f"unexpected command {command_name}")


def _sort_key(value):
    if value is None:
        return (0, "")
    if isinstance(value, (int, float)):
        return (1, value)
    return (2, str(value))


def _match(doc, query):
    if not isinstance(doc, dict):
        return False
    for key, expected in query.items():
        if not _field_matches(doc, key, expected):
            return False
    return True


def _field_matches(doc, key, expected):
    if not isinstance(doc, dict):
        return False
    if "." not in key:
        value = doc.get(key)
        if isinstance(expected, dict) and any(str(op).startswith("$") for op in expected):
            if "$lte" in expected and not (value is not None and value <= expected["$lte"]):
                return False
            if "$gte" in expected and not (value is not None and value >= expected["$gte"]):
                return False
            return True
        return value == expected
    head, rest = key.split(".", 1)
    value = doc.get(head)
    if isinstance(value, list):
        return any(_field_matches(item, rest, expected) for item in value)
    if isinstance(value, dict):
        return _field_matches(value, rest, expected)
    return False


def _apply_update(doc, update, on_insert):
    for key, value in update.get("$set", {}).items():
        doc[key] = copy.deepcopy(value)
    for key, value in update.get("$inc", {}).items():
        doc[key] = doc.get(key, 0) + value
    if on_insert:
        for key, value in update.get("$setOnInsert", {}).items():
            doc[key] = copy.deepcopy(value)


def _search_types(request_xml):
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "@SearchType" in node:
                found.append(str(node["@SearchType"]))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(xmltodict.parse(request_xml))
    return found


def _records_for_search_type(search_type):
    """Apply the Trip Search SearchType rules from the shipped XSD.

    An omitted SearchType is ACTIVE, which the collection notes record as
    the schema default. Any other token is active records only, matching
    the ACTIVE enumeration.
    """
    token = (search_type or "ACTIVE").strip().upper()
    if token == "BOTH":
        return [_active_reservation(), _cancelled_reservation()]
    if token == "INACTIVE":
        return [_cancelled_reservation()]
    return [_active_reservation()]


def _reservation_xml(pnr, last_name, first_name, action_code):
    return f"""
            <Reservation Locator="{pnr}">
              <stl19:GetReservationRS>
                <stl19:Reservation numberInParty="1" numberOfInfants="0">
                  <stl19:BookingDetails>
                    <stl19:CreationTimestamp>2026-03-01T00:00:00</stl19:CreationTimestamp>
                    <stl19:UpdateTimestamp>2026-03-02T00:00:00</stl19:UpdateTimestamp>
                  </stl19:BookingDetails>
                  <stl19:PassengerReservation>
                    <stl19:Passengers>
                      <stl19:Passenger nameId="01.01" nameType="S">
                        <stl19:LastName>{last_name}</stl19:LastName>
                        <stl19:FirstName>{first_name}</stl19:FirstName>
                      </stl19:Passenger>
                    </stl19:Passengers>
                    <stl19:Segments>
                      <stl19:Segment>
                        <stl19:Air>
                          <stl19:DepartureAirport>BAH</stl19:DepartureAirport>
                          <stl19:ArrivalAirport>LHR</stl19:ArrivalAirport>
                          <stl19:ActionCode>{action_code}</stl19:ActionCode>
                        </stl19:Air>
                      </stl19:Segment>
                    </stl19:Segments>
                  </stl19:PassengerReservation>
                </stl19:Reservation>
              </stl19:GetReservationRS>
            </Reservation>"""


def _active_reservation():
    last_name, first_name = ACTIVE_PASSENGER
    return _reservation_xml(ACTIVE_PNR, last_name, first_name, "HK")


def _cancelled_reservation():
    last_name, first_name = CANCELLED_PASSENGER
    return _reservation_xml(CANCELLED_PNR, last_name, first_name, "HX")


def _envelope(body):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap-env:Body>{body}</soap-env:Body>"
        "</soap-env:Envelope>"
    )


def _trip_search_response(reservation_xml_parts):
    joined = "".join(reservation_xml_parts)
    count = len(reservation_xml_parts)
    body = (
        "<Trip_SearchRS>"
        "<Success>Success</Success>"
        f'<ReservationsList NumberResults="{count}" TotalResults="{count}">'
        f"<Reservations>{joined}</Reservations>"
        "</ReservationsList>"
        "</Trip_SearchRS>"
    )
    return _envelope(body)


def _response_for(action, request_xml, trip_calls):
    if action == "SessionCreateRQ":
        return _envelope(
            "<wsse:Security xmlns:wsse=\"http://schemas.xmlsoap.org/ws/2002/12/secext\">"
            "<wsse:BinarySecurityToken>placeholder-session-token</wsse:BinarySecurityToken>"
            "</wsse:Security>"
        )
    if action == "SessionCloseRQ":
        return _envelope("<SessionCloseRS><Success>Success</Success></SessionCloseRS>")
    if action == "Trip_SearchRQ":
        types = _search_types(request_xml)
        trip_calls.append({"types": types, "body": request_xml})
        selected = types[-1] if types else "ACTIVE"
        return _trip_search_response(_records_for_search_type(selected))
    if action == "ACS_FlightDetailRQ":
        return _envelope(
            "<ns3:ACS_FlightDetailRS>"
            "<ItineraryResponseList><ItineraryInfoResponse>"
            "<FlightStatus>OPEN</FlightStatus>"
            "</ItineraryInfoResponse></ItineraryResponseList>"
            "</ns3:ACS_FlightDetailRS>"
        )
    if action == "GetPassengerListRQ":
        return _envelope("<GetPassengerListRS><Success>Success</Success></GetPassengerListRS>")
    if action == "Trip_ReportsRQ":
        return _envelope("<Trip_ReportsRS><Success>Success</Success></Trip_ReportsRS>")
    if action == "VerifyFlightDetailsLLSRQ":
        return _envelope(
            "<VerifyFlightDetailsRS><ApplicationResults status=\"Incomplete\">"
            "</ApplicationResults></VerifyFlightDetailsRS>"
        )
    raise AssertionError(f"unexpected Sabre action {action}")


@pytest.fixture
def stored_flight(monkeypatch):
    database = _Database()
    trip_calls = []
    monkeypatch.setattr(api_database, "get_db", lambda: database)
    monkeypatch.setattr(api_main, "get_db", lambda: database)
    monkeypatch.setattr(reservations_route, "get_db", lambda: database)
    monkeypatch.setattr(storage, "get_db", lambda: database)
    storage.init_db(database)
    monkeypatch.setattr(SabreClient, "API_CALL_DELAY", 0.0)

    class _Redis:
        def ping(self):
            return True

    monkeypatch.setattr(api_main, "get_redis", lambda: _Redis())

    def fake_post(url, data=None, headers=None, timeout=None, **kwargs):
        request_xml = data.decode() if isinstance(data, bytes) else data
        action = (headers or {}).get("SOAPAction", "")
        return _Response(_response_for(action, request_xml, trip_calls))

    monkeypatch.setattr(requests, "post", fake_post)
    for name in (
        "set_job_running",
        "set_job_progress",
        "set_ingestion_job_finished",
        "set_job_failed",
        "cache_invalidate_pattern",
    ):
        monkeypatch.setattr(ingestion_task, name, lambda *args, **kwargs: None)
    return {"db": database, "trip_calls": trip_calls}


def _assert_request_used_caller_flight(trip_calls, flight_number, origin):
    assert trip_calls, "ingestion did not send Trip_SearchRQ"
    for call in trip_calls:
        assert flight_number in call["body"]
        assert f"<DepartureAirport>{origin}</DepartureAirport>" in call["body"]


def _passenger_names(reservation):
    return [(pax["lastName"], pax["firstName"]) for pax in reservation["passengers"]]


def _assert_reservation_document_has_cancelled_booking(doc):
    by_pnr = {reservation["pnr"]: reservation for reservation in doc["reservations"]}
    assert ACTIVE_PNR in by_pnr
    assert CANCELLED_PNR in by_pnr
    assert ACTIVE_PASSENGER in _passenger_names(by_pnr[ACTIVE_PNR])
    assert CANCELLED_PASSENGER in _passenger_names(by_pnr[CANCELLED_PNR])


def test_sync_ingest_reservation_views_include_cancelled_booking(stored_flight):
    payload = {
        "airline": "GF",
        "flightNumber": "4242",
        "origin": "BAH",
        "departureDate": "2026-04-02",
        "departureDateTime": "2026-04-02T08:15:00",
    }
    with TestClient(api_main.app) as client:
        ingested = client.post("/flights/ingest", json=payload)
        assert ingested.status_code == 200, ingested.text
        _assert_request_used_caller_flight(stored_flight["trip_calls"], "4242", "BAH")

        current = client.get(
            "/flights/4242/reservations",
            params={"origin": "BAH", "date": "2026-04-02"},
        )
        assert current.status_code == 200, current.text
        _assert_reservation_document_has_cancelled_booking(current.json())

        by_pnr = client.get(
            f"/flights/4242/reservations/{CANCELLED_PNR}",
            params={"date": "2026-04-02"},
        )
        assert by_pnr.status_code == 200, by_pnr.text
        cancelled = by_pnr.json()["reservations"]
        assert len(cancelled) == 1
        assert cancelled[0]["pnr"] == CANCELLED_PNR
        assert CANCELLED_PASSENGER in _passenger_names(cancelled[0])

        historical = client.get(
            "/flights/4242/reservations",
            params={"origin": "BAH", "date": "2026-04-02", "snapshot_sequence": 1},
        )
        assert historical.status_code == 200, historical.text
        _assert_reservation_document_has_cancelled_booking(historical.json())


def test_batch_ingest_reservation_view_includes_cancelled_booking(stored_flight):
    payload = {
        "airline": "GF",
        "flightNumber": "4243",
        "origin": "DOH",
        "departureDate": "2026-04-03",
        "departureDateTime": "2026-04-03T09:40:00",
    }
    with TestClient(api_main.app) as client:
        ingestion_task.run_batch_ingestion.run("job-cancelled-bookings", [payload])
        _assert_request_used_caller_flight(stored_flight["trip_calls"], "4243", "DOH")

        current = client.get(
            "/flights/4243/reservations",
            params={"origin": "DOH", "date": "2026-04-03"},
        )
        assert current.status_code == 200, current.text
        _assert_reservation_document_has_cancelled_booking(current.json())

        by_pnr = client.get(
            f"/flights/4243/reservations/{CANCELLED_PNR}",
            params={"date": "2026-04-03"},
        )
        assert by_pnr.status_code == 200, by_pnr.text
        cancelled = by_pnr.json()["reservations"]
        assert len(cancelled) == 1
        assert cancelled[0]["pnr"] == CANCELLED_PNR
        assert CANCELLED_PASSENGER in _passenger_names(cancelled[0])
