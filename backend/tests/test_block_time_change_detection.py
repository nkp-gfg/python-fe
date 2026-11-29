"""Block time must be recorded when two ingested flight-status snapshots differ.

These tests call the unauthenticated ingest route with the committed Gulf Air
ACS_FlightDetailRS for GF2057. A second response changes only
FlightDurationInMinutes. Ingestion stores that value on
schedule.durationMinutes, and the flight-status diff must write a change for
it. test_duration_only_block_time_change_reaches_the_activity_feed fails until
that comparison exists.
"""

import asyncio
import copy
import time
from datetime import date, datetime
from pathlib import Path

from backend.api.routes.changes import get_activity_feed
from backend.api.routes.ingestion import ingest_flight, router as ingestion_router
from backend.feeder import storage
from backend.feeder.runner import SabreClient
from backend.sabre.client import SabreClient as SabreParser
from backend.api.routes import changes as changes_routes
from backend.api.routes.ingestion import SabreIngestRequest
import backend.feeder.runner as runner

SAMPLE_XML = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "sample_xmlfiles"
    / "ACS_FlightDetailRS_GF2057_BOM_2026-03-19.xml"
)
DURATION_ELEMENT = "<FlightDurationInMinutes>{minutes}</FlightDurationInMinutes>"
PUBLISHED_BLOCK_MINUTES = 375
REVISED_BLOCK_MINUTES = 330


class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, key_or_list, direction=None):
        if isinstance(key_or_list, str):
            spec = [(key_or_list, 1 if direction is None else direction)]
        else:
            spec = []
            for item in key_or_list:
                if isinstance(item, str):
                    spec.append((item, 1))
                else:
                    spec.append((item[0], item[1]))
        for key, direc in reversed(spec):
            reverse = direc in (-1, "desc", "descending")
            self._docs.sort(key=lambda doc, field=key: doc.get(field), reverse=reverse)
        return self

    def limit(self, count):
        if count is not None and count > 0:
            self._docs = self._docs[:count]
        return self

    def __iter__(self):
        return iter(self._docs)


class _Collection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        stored = copy.deepcopy(doc)
        stored.setdefault("_id", f"id-{len(self.docs)}")
        self.docs.append(stored)
        return type("InsertOneResult", (), {"inserted_id": stored["_id"]})()

    def insert_many(self, docs):
        inserted = [self.insert_one(doc).inserted_id for doc in docs]
        return type("InsertManyResult", (), {"inserted_ids": inserted})()

    def find(self, query=None, *args, **kwargs):
        del args
        matched = [copy.deepcopy(doc) for doc in self.docs if _matches(doc, query or {})]
        cursor = _Cursor(matched)
        if kwargs.get("sort"):
            cursor.sort(kwargs["sort"])
        return cursor

    def find_one(self, query=None, *args, **kwargs):
        found = list(self.find(query, *args, **kwargs))
        return found[0] if found else None

    def update_one(self, query, update, upsert=False):
        matches = [doc for doc in self.docs if _matches(doc, query or {})]
        if not matches:
            if not upsert:
                return
            created = {}
            created.update(update.get("$setOnInsert", {}))
            created.update(update.get("$set", {}))
            for key, amount in update.get("$inc", {}).items():
                created[key] = amount
            self.insert_one(created)
            return
        target = matches[0]
        for key, value in update.get("$set", {}).items():
            target[key] = value
        for key, amount in update.get("$inc", {}).items():
            target[key] = target.get(key, 0) + amount


class _Database:
    def __init__(self):
        self._collections = {}

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = _Collection()
        return self._collections[name]


def _matches(doc, query):
    for key, expected in query.items():
        if doc.get(key) != expected:
            return False
    return True


def _meta():
    return {
        "requestXml": "<ACS_FlightDetailRQ/>",
        "httpStatus": 200,
        "durationMs": 1,
        "sessionToken": "placeholder",
        "conversationId": "placeholder",
    }


class _ScriptedSabre:
    """Return parsed flight-detail bodies through the product's SOAP parser.

    Later Sabre calls in the same ingest are empty successful payloads so the
    flight-detail pipeline finishes. They carry no block time.
    """

    def __init__(self, flight_detail_xmls):
        self._xmls = list(flight_detail_xmls)
        self._index = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get_flight_status(self, airline, flight_number, origin, departure_date=None):
        xml_text = self._xmls[self._index]
        self._index += 1
        parsed = SabreParser._parse_xml(xml_text)
        data = SabreParser._extract_body(None, parsed, "ns3:ACS_FlightDetailRS")
        return data, xml_text, _meta()

    def get_passenger_list(self, *args, **kwargs):
        return {}, "<GetPassengerListRS/>", _meta()

    def get_reservations(self, *args, **kwargs):
        return {}, "<Trip_SearchRS/>", _meta()

    def get_trip_report(self, *args, **kwargs):
        return {}, "<Trip_ReportsRS/>", _meta()

    def verify_flight_details(self, *args, **kwargs):
        return {}, "<VerifyFlightDetailsRS/>", _meta()


def _with_minutes(xml_text, minutes):
    published = DURATION_ELEMENT.format(minutes=PUBLISHED_BLOCK_MINUTES)
    revised = DURATION_ELEMENT.format(minutes=minutes)
    assert xml_text.count(published) == 1
    return xml_text.replace(published, revised, 1)


def _payload(flight_number="2057"):
    return SabreIngestRequest(
        airline="GF",
        flightNumber=flight_number,
        origin="BOM",
        departureDate=date(2026, 3, 19),
        departureDateTime=datetime(2026, 3, 19, 17, 40, 0),
    )


def _bind_database(monkeypatch, database):
    monkeypatch.setattr(storage, "get_db", lambda: database)
    monkeypatch.setattr(changes_routes, "get_db", lambda: database)


def _wait_for_new_checksum_second():
    """Snapshot checksums include fetchedAt at one-second resolution."""
    from backend.feeder.converter import _now_iso

    start = _now_iso()
    deadline = time.monotonic() + 3
    while _now_iso() == start:
        if time.monotonic() > deadline:
            break
        time.sleep(0.05)


def _ingest_twice(monkeypatch, xmls, flight_number="2057", separate_seconds=False):
    database = _Database()
    _bind_database(monkeypatch, database)
    client = _ScriptedSabre(xmls)
    monkeypatch.setattr(runner, "SabreClient", lambda: client)

    responses = []
    for index, _ in enumerate(xmls):
        if separate_seconds and index:
            _wait_for_new_checksum_second()
        responses.append(asyncio.run(ingest_flight(_payload(flight_number))))
    return database, responses


def _flight_status_snapshots(database, flight_number):
    cursor = database["snapshots"].find(
        {"flightNumber": flight_number, "snapshotType": "flight_status"},
        sort=[("sequenceNumber", 1)],
    )
    return list(cursor)


def _duration_changes(database, flight_number):
    return [
        doc for doc in database["changes"].docs
        if doc.get("flightNumber") == flight_number
        and doc.get("field") == "schedule.durationMinutes"
    ]


def _assert_ingest_route_has_no_credential_dependency():
    route = next(
        item for item in ingestion_router.routes
        if getattr(item, "path", None) == "/flights/ingest"
        and "POST" in (getattr(item, "methods", set()) or set())
    )
    assert list(route.dependencies) == []
    assert list(route.dependant.dependencies) == []


def test_sample_flight_detail_preserves_published_block_time(monkeypatch):
    """The committed GF2057 response's 375 minutes is what ingestion stores."""
    xml_text = SAMPLE_XML.read_text(encoding="utf-8")
    database, responses = _ingest_twice(monkeypatch, [xml_text], flight_number="2057")

    snapshots = _flight_status_snapshots(database, "2057")
    assert len(snapshots) == 1
    assert snapshots[0]["data"]["schedule"]["durationMinutes"] == PUBLISHED_BLOCK_MINUTES
    assert responses[0]["result"]["apis"]["flightStatus"]["status"] == "success"
    assert responses[0]["result"]["success"] is True


def test_unchanged_block_time_writes_no_duration_event(monkeypatch):
    xml_text = SAMPLE_XML.read_text(encoding="utf-8")
    database, responses = _ingest_twice(
        monkeypatch, [xml_text, xml_text], flight_number="2058", separate_seconds=True,
    )

    snapshots = _flight_status_snapshots(database, "2058")
    assert [snap["data"]["schedule"]["durationMinutes"] for snap in snapshots] == [
        PUBLISHED_BLOCK_MINUTES,
        PUBLISHED_BLOCK_MINUTES,
    ]
    # fetchedAt moved, so change detection runs instead of the duplicate short-circuit.
    assert responses[1]["result"]["apis"]["flightStatus"]["isDuplicate"] is False
    assert _duration_changes(database, "2058") == []


def test_gate_change_is_still_written(monkeypatch):
    """The same pipeline records a field it does compare, so an empty duration result is not a harness failure."""
    xml_text = SAMPLE_XML.read_text(encoding="utf-8")
    revised = xml_text.replace("<DepartureGate>67A</DepartureGate>", "<DepartureGate>12B</DepartureGate>", 1)
    database, responses = _ingest_twice(
        monkeypatch, [xml_text, revised], flight_number="2059",
    )

    stored = [
        doc for doc in database["changes"].docs
        if doc.get("flightNumber") == "2059" and doc.get("changeType") == "GATE_CHANGE"
    ]
    assert len(stored) == 1
    assert stored[0]["oldValue"] == "67A"
    assert stored[0]["newValue"] == "12B"
    assert responses[1]["result"]["apis"]["flightStatus"]["changesStored"] == 1
    assert _duration_changes(database, "2059") == []


def test_duration_only_block_time_change_reaches_the_activity_feed(monkeypatch):
    """A second unauthenticated ingest whose only flight-detail difference is block time must be recorded."""
    _assert_ingest_route_has_no_credential_dependency()
    xml_text = SAMPLE_XML.read_text(encoding="utf-8")
    revised = _with_minutes(xml_text, REVISED_BLOCK_MINUTES)
    database, responses = _ingest_twice(
        monkeypatch, [xml_text, revised], flight_number="2060",
    )

    snapshots = _flight_status_snapshots(database, "2060")
    assert [snap["data"]["schedule"]["durationMinutes"] for snap in snapshots] == [
        PUBLISHED_BLOCK_MINUTES,
        REVISED_BLOCK_MINUTES,
    ]
    flight_status = responses[1]["result"]["apis"]["flightStatus"]
    assert flight_status["status"] == "success"
    assert flight_status["isDuplicate"] is False
    assert responses[1]["result"]["success"] is True

    duration_changes = _duration_changes(database, "2060")
    assert len(duration_changes) == 1
    change = duration_changes[0]
    assert str(change["oldValue"]) == str(PUBLISHED_BLOCK_MINUTES)
    assert str(change["newValue"]) == str(REVISED_BLOCK_MINUTES)
    assert change["origin"] == "BOM"
    assert change["departureDate"] == "2026-03-19"
    assert flight_status["changesStored"] >= 1

    feed = get_activity_feed(date="2026-03-19", limit=50, categories=None)
    recorded = [
        event for event in feed["events"]
        if event["flightNumber"] == "2060" and event["eventType"] == change["changeType"]
    ]
    assert len(recorded) == 1
    assert str(PUBLISHED_BLOCK_MINUTES) in recorded[0]["description"]
    assert str(REVISED_BLOCK_MINUTES) in recorded[0]["description"]


def test_parser_used_by_ingestion_reads_flight_duration_in_minutes():
    """SabreClient's parser, not a hand-built dict, is what puts 375 on the snapshot."""
    xml_text = SAMPLE_XML.read_text(encoding="utf-8")
    parsed = SabreClient._parse_xml(xml_text)
    body = SabreClient._extract_body(None, parsed, "ns3:ACS_FlightDetailRS")
    minutes = body["ItineraryResponseList"]["ItineraryInfoResponse"]["FlightDurationInMinutes"]
    assert str(minutes) == str(PUBLISHED_BLOCK_MINUTES)
