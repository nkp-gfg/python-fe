"""Session tokens must not be written into the Sabre request archive.

These tests drive the unauthenticated ingestion and schedule-lookup routes
through a local SOAP stand-in and then read back every document the product
inserted. They fail while the live session token is stored in sabre_requests
(metadata and raw XML) and pass once that token is removed before insert.

The stand-in echoes BinarySecurityToken in the SOAP header because captured
Sabre responses do that. It uses an obvious placeholder, never a real token.

Live passenger detail (GET /flights/{flight}/passengers/{pnr}/detail) is not
covered: it calls Sabre and discards the SOAP metadata instead of archiving
it. Batch ingestion is covered because it calls the same run_feeder path as
POST /flights/ingest.
"""

import json
import os
import threading
from collections import Counter
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["SABRE_API_DELAY_SECONDS"] = "0"

from fastapi.testclient import TestClient

from backend.api.main import app
from backend.feeder import storage
from backend.sabre.client import SabreClient

# Obvious placeholder. Not a credential.
TOKEN = "PLACEHOLDER_SESSION_TOKEN"

INGEST_API_TYPES = {
    "FlightStatus",
    "PassengerList",
    "Reservations",
    "TripReport_MLX",
    "TripReport_MLC",
    "FlightSchedule",
}


class _SoapState:
    def __init__(self):
        self.actions = []
        self.closed = False
        self.token_presented = False
        self.archived_while_open = False
        self.reused_after_archive = False


def _soap_envelope(body_xml):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap-env:Header>"
        '<wsse:Security xmlns:wsse="http://schemas.xmlsoap.org/ws/2002/12/secext">'
        '<wsse:BinarySecurityToken valueType="String" EncodingType="wsse:Base64Binary">'
        f"{TOKEN}</wsse:BinarySecurityToken>"
        "</wsse:Security></soap-env:Header>"
        f"<soap-env:Body>{body_xml}</soap-env:Body>"
        "</soap-env:Envelope>"
    )


def _body_for(action):
    if action == "ACS_FlightDetailRQ":
        return (
            "<ns3:ACS_FlightDetailRS>"
            "<ItineraryResponseList><ItineraryInfoResponse>"
            "<FlightStatus>OPEN</FlightStatus>"
            "<DepartureDate>2026-03-19</DepartureDate>"
            "</ItineraryInfoResponse></ItineraryResponseList>"
            "</ns3:ACS_FlightDetailRS>"
        )
    if action == "GetPassengerListRQ":
        return (
            "<GetPassengerListRS><PassengerInfoList><PassengerInfo>"
            "<PNRLocator>ABC123</PNRLocator>"
            "<Name_Details><LastName>SMITH</LastName>"
            "<FirstName>JANE</FirstName></Name_Details>"
            "</PassengerInfo></PassengerInfoList></GetPassengerListRS>"
        )
    if action == "Trip_SearchRQ":
        return '<Trip_SearchRS><ReservationsList NumberResults="0"/></Trip_SearchRS>'
    if action == "Trip_ReportsRQ":
        # A child element keeps PassengerList a dict. xmltodict turns a
        # self-closing PassengerList into None, and convert_trip_report
        # calls .get on it.
        return (
            "<Trip_ReportsRS><PassengerList><Passenger>"
            "<LastName>SMITH</LastName><FirstName>JANE</FirstName>"
            "<PNRLocator>ABC123</PNRLocator>"
            "</Passenger></PassengerList></Trip_ReportsRS>"
        )
    if action == "VerifyFlightDetailsLLSRQ":
        return (
            "<VerifyFlightDetailsRS>"
            '<ApplicationResults status="Complete"/>'
            "<OriginDestinationOptions><OriginDestinationOption "
            'OriginTimeZone="Z" DestinationTimeZone="Z">'
            '<FlightSegment DepartureDateTime="2026-03-19T08:00:00" '
            'ArrivalDateTime="2026-03-19T12:00:00" AirMilesFlown="100" '
            'ElapsedTime="0400" AccumulatedElapsedTime="0400">'
            '<OriginLocation LocationCode="LHR" Terminal="2"/>'
            '<DestinationLocation LocationCode="BAH" Terminal="1"/>'
            '<Equipment AirEquipType="32N"/>'
            '<MarketingAirline Code="GF" FlightNumber="2006"/>'
            '<Meal Code="M"/>'
            "</FlightSegment></OriginDestinationOption>"
            "</OriginDestinationOptions></VerifyFlightDetailsRS>"
        )
    return "<ok/>"


def _start_soap(state):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            action = self.headers.get("SOAPAction", "").strip().strip('"')
            state.actions.append(action)
            if action == "SessionCloseRQ":
                state.closed = True
            if action not in ("SessionCreateRQ", "SessionCloseRQ") and TOKEN in body:
                state.token_presented = True
                if state.archived_while_open and not state.closed:
                    state.reused_after_archive = True
            payload = _soap_envelope(_body_for(action)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/xml; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


class _InsertResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _InsertManyResult:
    def __init__(self, inserted_ids):
        self.inserted_ids = inserted_ids


class _Cursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key_or_list, direction=None):
        spec = key_or_list if direction is None else [(key_or_list, direction)]
        for key, direc in reversed(spec):
            self._docs.sort(key=lambda doc, field=key: doc.get(field, 0), reverse=direc == -1)
        return self

    def limit(self, count):
        self._docs = self._docs[:count]
        return self

    def __iter__(self):
        return iter(self._docs)


def _matches(doc, query):
    for key, expected in (query or {}).items():
        if doc.get(key) != expected:
            return False
    return True


class MemoryCollection:
    """Stores the mapping passed to insert, matching pymongo's insert command.

    pymongo 4.20.2 Collection._insert_one puts that mapping into
    {"insert": name, "documents": [doc]} without removing fields
    (pymongo/synchronous/collection.py).
    """

    def __init__(self, name, database):
        self.name = name
        self.database = database
        self.docs = []

    def insert_one(self, document):
        stored = deepcopy(document)
        stored.setdefault("_id", len(self.docs) + 1)
        self.docs.append(stored)
        state = self.database.state
        if state is not None and not state.closed:
            blob = json.dumps(stored, default=str)
            session_token = (stored.get("metadata") or {}).get("sessionToken")
            if TOKEN in blob or session_token:
                state.archived_while_open = True
        return _InsertResult(stored["_id"])

    def insert_many(self, documents):
        ids = [self.insert_one(document).inserted_id for document in documents]
        return _InsertManyResult(ids)

    def find(self, filter=None, projection=None, skip=0, limit=0, sort=None, **kwargs):
        del projection, kwargs
        found = [doc for doc in self.docs if _matches(doc, filter)]
        cursor = _Cursor(found)
        if sort:
            cursor.sort(sort)
        if skip:
            cursor._docs = cursor._docs[skip:]
        if limit:
            cursor.limit(limit)
        return cursor

    def find_one(self, filter=None, *args, sort=None, projection=None, **kwargs):
        del args, projection, kwargs
        cursor = self.find(filter, sort=sort)
        return next(iter(cursor), None)

    def update_one(self, filter, update, upsert=False, **kwargs):
        del kwargs
        matches = [doc for doc in self.docs if _matches(doc, filter)]
        if not matches:
            if not upsert:
                return
            created = {}
            created.update(update.get("$setOnInsert", {}))
            created.update(update.get("$set", {}))
            for key, amount in update.get("$inc", {}).items():
                created[key] = created.get(key, 0) + amount
            self.insert_one(created)
            return
        doc = matches[0]
        for key, value in update.get("$set", {}).items():
            doc[key] = value
        for key, amount in update.get("$inc", {}).items():
            doc[key] = doc.get(key, 0) + amount


class MemoryDatabase:
    def __init__(self, state=None):
        self.collections = {}
        self.state = state

    def __getitem__(self, name):
        if name not in self.collections:
            self.collections[name] = MemoryCollection(name, self)
        return self.collections[name]

    def command(self, *args, **kwargs):
        del args, kwargs
        return {"ok": 1}


def _configure_sabre(base_url):
    os.environ["SABRE_BASE_URL"] = base_url
    os.environ["SABRE_CPAID"] = "GF"
    os.environ["SABRE_USERNAME"] = "PLACEHOLDER_SABRE_USERNAME"
    os.environ["SABRE_PASSWORD"] = "PLACEHOLDER_SABRE_PASSWORD"
    os.environ["SABRE_PSEUDO_CITY_CODE"] = "PLACEHOLDER_PCC"
    os.environ["SABRE_ORGANIZATION"] = "PLACEHOLDER_ORG"
    os.environ["SABRE_DOMAIN"] = "PLACEHOLDER_DOMAIN"
    SabreClient.API_CALL_DELAY = 0


def _assert_archive_omits_session_token(db, state, expected_api_types):
    archived = db["sabre_requests"].docs
    api_types = {doc.get("apiType") for doc in archived}
    assert expected_api_types <= api_types, api_types

    leaked = []
    for name, collection in db.collections.items():
        for doc in collection.docs:
            blob = json.dumps(doc, default=str)
            session_token = (doc.get("metadata") or {}).get("sessionToken")
            if TOKEN in blob or "BinarySecurityToken" in blob or session_token:
                leaked.append(f"{name}:{doc.get('apiType', doc.get('snapshotType', ''))}")
    assert not state.archived_while_open, (
        "session token was inserted while the Sabre session was still open"
    )
    assert not leaked, f"session token persisted in {leaked}"


def _client(db):
    def unavailable():
        raise RuntimeError("dependency unavailable")

    app.dependency_overrides.clear()
    # Lifespan connects with the API database helper. Point it away from a
    # real server so the test reads only the archive the route writes.
    import backend.api.main as main_mod

    main_mod.get_db = unavailable
    main_mod.get_redis = unavailable
    storage.init_db(db)
    client = TestClient(app)
    client.__enter__()
    storage.init_db(db)
    return client


def test_ingest_flight_does_not_persist_live_sabre_session_token():
    state = _SoapState()
    server = _start_soap(state)
    db = MemoryDatabase(state)
    host, port = server.server_address
    _configure_sabre(f"http://{host}:{port}")
    client = _client(db)
    try:
        response = client.post(
            "/flights/ingest",
            json={
                "airline": "GF",
                "flightNumber": "2006",
                "origin": "LHR",
                "departureDate": "2026-03-19",
                "departureDateTime": "2026-03-19T08:00:00",
                "flightSequenceNumber": 1,
            },
        )
        assert response.status_code == 200, response.text
        counts = Counter(state.actions)
        assert counts["SessionCreateRQ"] == 1
        assert counts["ACS_FlightDetailRQ"] == 1
        assert counts["GetPassengerListRQ"] == 4
        assert counts["Trip_SearchRQ"] == 1
        assert counts["Trip_ReportsRQ"] == 2
        assert counts["VerifyFlightDetailsLLSRQ"] == 1
        assert counts["SessionCloseRQ"] == 1
        assert state.token_presented
        assert state.closed
        # A later Sabre call must not present a token that was already archived.
        assert not state.reused_after_archive, (
            "archived session token was presented again before SessionCloseRQ"
        )
        _assert_archive_omits_session_token(db, state, INGEST_API_TYPES)
    finally:
        client.__exit__(None, None, None)
        server.shutdown()
        storage.close()


def test_schedule_lookup_does_not_persist_live_sabre_session_token():
    state = _SoapState()
    server = _start_soap(state)
    db = MemoryDatabase(state)
    host, port = server.server_address
    _configure_sabre(f"http://{host}:{port}")
    client = _client(db)
    try:
        response = client.post(
            "/flights/schedule/lookup",
            json={
                "airline": "GF",
                "flightNumber": "2006",
                "departureDate": "2026-03-19",
            },
        )
        assert response.status_code == 200, response.text
        counts = Counter(state.actions)
        assert counts["SessionCreateRQ"] == 1
        assert counts["VerifyFlightDetailsLLSRQ"] == 1
        assert counts["SessionCloseRQ"] == 1
        assert state.token_presented
        assert state.closed
        _assert_archive_omits_session_token(db, state, {"FlightSchedule"})
    finally:
        client.__exit__(None, None, None)
        server.shutdown()
        storage.close()
