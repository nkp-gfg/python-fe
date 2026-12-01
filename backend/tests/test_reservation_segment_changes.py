"""Reservation itinerary changes must be recorded, not only party-size changes.

These tests follow the production ingest path for a Trip_SearchRS body:

1. SabreClient._parse_xml and SabreClient._extract_body (the same calls
   get_reservations makes after Sabre returns the SOAP envelope)
2. convert_reservations
3. feeder runner _process_api_call, which stores the snapshot and calls
   detect_changes
4. The flight timeline and activity feed, which render stored change events

The sample Trip Search response is a confirmed GF2057 segment (action code HK,
schedule-change indicator false). Each disruption test changes one stored air
segment field on that record locator and leaves numberInParty alone.

While the differ ignores those fields, the disruption tests fail. They pass
once two snapshots that share a record locator emit a change event for every
stored segment field that differs. Segments are paired in stored order.
Compared fields, and the change ``field`` token that must identify them:

- flightNumber (token ``flightNumber`` or ``flight``)
- departureDate (token ``departureDate`` or ``departureDateTime``), which is
  the stored departure timestamp, so a new calendar date and a new clock time
  are both differences
- arrivalDate (token ``arrivalDate`` or ``arrivalDateTime``)
- status (token ``status`` or ``actionCode``)
- scheduleChangeIndicator (token ``scheduleChangeIndicator``)

The change must name the record locator (``passenger.pnr``, ``metadata.pnr``,
or the ``field`` string) and its oldValue/newValue must be the stored segment
values, stringified the same way ``_make_change`` stringifies them. The flight
timeline description and the activity-feed description must both contain those
two values, because those screens show the description.

An unchanged itinerary must still produce no reservation change, and a party
size change must still produce RESERVATION_PARTY_CHANGE.

Not covered here: passenger-list diffing never reads baggageRoutes.segmentStatus
or passenger itinerary, and those passenger records do not store a Sabre action
code, schedule-change indicator, or departure/arrival timestamps. Trip report
and flight schedule ingestion never call detect_changes.
"""

from __future__ import annotations

import copy
import re
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from pymongo import DESCENDING

from backend.api.routes import changes as changes_api
from backend.feeder import storage
from backend.feeder.converter import convert_reservations
from backend.feeder.runner import _process_api_call
from backend.sabre.client import SabreClient

_SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "sample_xmlfiles"
    / "Trip_SearchRS_GF2057_BOM_2026-03-18.xml"
)
_TOKEN_RE = re.compile(
    r"(<wsse:BinarySecurityToken\b[^>]*>)(.*?)(</wsse:BinarySecurityToken>)",
    re.DOTALL,
)
_FLIGHT = {
    "airline": "GF",
    "flightNumber": "2057",
    "origin": "BOM",
    "departureDate": "2026-03-18",
}
_SEGMENT_FIELDS = (
    "flightNumber",
    "departureDate",
    "arrivalDate",
    "status",
    "scheduleChangeIndicator",
)
_FIELD_TOKENS = {
    "flightNumber": ("flightNumber", "flight"),
    "departureDate": ("departureDate", "departureDateTime"),
    "arrivalDate": ("arrivalDate", "arrivalDateTime"),
    "status": ("status", "actionCode"),
    "scheduleChangeIndicator": ("scheduleChangeIndicator",),
}


def _load_trip_search() -> str:
    xml = _SAMPLE.read_text(encoding="utf-8")
    xml = _TOKEN_RE.sub(r"\1placeholder\3", xml, count=1)
    token = re.search(
        r"<wsse:BinarySecurityToken[^>]*>([^<]*)</wsse:BinarySecurityToken>",
        xml,
    )
    assert token is not None and token.group(1) == "placeholder"
    return xml


_BASE_XML = _load_trip_search()


def _parse_trip_search(xml_text: str) -> dict:
    """Parse a Trip_SearchRS envelope the way get_reservations does."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(None, parsed, "Trip_SearchRS")


def _replace_first_air(xml: str, old: str, new: str) -> str:
    start = xml.find("<stl19:Air ")
    assert start >= 0, "Trip Search response has no air segment"
    end = xml.find("</stl19:Air>", start)
    assert end >= 0, "Trip Search air segment is not closed"
    end += len("</stl19:Air>")
    block = xml[start:end]
    assert old in block, f"first air segment does not contain {old!r}"
    return xml[:start] + block.replace(old, new, 1) + xml[end:]


def _segment_deltas(before: dict, after: dict) -> list[dict]:
    before_by_pnr = {r.get("pnr"): r for r in before.get("reservations", [])}
    after_by_pnr = {r.get("pnr"): r for r in after.get("reservations", [])}
    deltas = []
    for pnr in sorted(set(before_by_pnr) & set(after_by_pnr)):
        before_segments = before_by_pnr[pnr].get("segments") or []
        after_segments = after_by_pnr[pnr].get("segments") or []
        for index, (left, right) in enumerate(zip(before_segments, after_segments)):
            for field in _SEGMENT_FIELDS:
                if left.get(field) != right.get(field):
                    deltas.append({
                        "pnr": pnr,
                        "index": index,
                        "field": field,
                        "old": left.get(field),
                        "new": right.get(field),
                    })
    return deltas


def _locator(record: dict) -> str:
    passenger = record.get("passenger")
    if isinstance(passenger, dict) and passenger.get("pnr"):
        return str(passenger["pnr"])
    metadata = record.get("metadata")
    if isinstance(metadata, dict) and metadata.get("pnr"):
        return str(metadata["pnr"])
    return ""


def _change_records(change: dict, delta: dict) -> bool:
    field = str(change.get("field") or "")
    if not any(token in field for token in _FIELD_TOKENS[delta["field"]]):
        return False
    if str(change.get("oldValue")) != str(delta["old"]):
        return False
    if str(change.get("newValue")) != str(delta["new"]):
        return False
    return _locator(change) == delta["pnr"] or delta["pnr"] in field


def _description_records(event: dict, delta: dict) -> bool:
    description = str(event.get("description") or "")
    return str(delta["old"]) in description and str(delta["new"]) in description


def _timeline_records(event: dict, delta: dict) -> bool:
    details = event.get("details") or {}
    shaped = {
        "field": details.get("field"),
        "oldValue": details.get("oldValue"),
        "newValue": details.get("newValue"),
        "passenger": event.get("passenger"),
        "metadata": event.get("metadata"),
    }
    return _change_records(shaped, delta) and _description_records(event, delta)


class _InsertOneResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _InsertManyResult:
    def __init__(self, inserted_ids: list):
        self.inserted_ids = inserted_ids


class _Cursor:
    def __init__(self, docs: list[dict]):
        self._docs = docs

    def sort(self, key, direction=None):
        if isinstance(key, str):
            spec = [(key, ASCENDING if direction is None else direction)]
        else:
            spec = list(key)
        return _Cursor(_sort_docs(self._docs, spec))

    def limit(self, count: int):
        return _Cursor(self._docs[:count])

    def __iter__(self):
        return iter(self._docs)


ASCENDING = 1


def _sort_docs(docs: list[dict], spec: list[tuple]) -> list[dict]:
    ordered = list(docs)
    for field, direction in reversed(spec):
        ordered.sort(
            key=lambda doc, field=field: (
                doc.get(field) is None,
                "" if doc.get(field) is None else doc.get(field),
            ),
            reverse=direction == DESCENDING or direction == -1,
        )
    return ordered


def _project(doc: dict, projection: dict | None) -> dict:
    if not projection:
        return doc
    excluding = all(value == 0 for value in projection.values())
    if excluding:
        return {key: value for key, value in doc.items() if projection.get(key) != 0}
    included = {key: doc[key] for key in projection if projection[key] and key in doc}
    if "_id" in doc and projection.get("_id") != 0:
        included["_id"] = doc["_id"]
    return included


def _matches(doc: dict, filt: dict | None) -> bool:
    if not filt:
        return True
    for key, expected in filt.items():
        actual = doc.get(key)
        if isinstance(expected, dict):
            if "$in" in expected:
                if actual not in expected["$in"]:
                    return False
            elif "$lte" in expected:
                if actual is None or actual > expected["$lte"]:
                    return False
            else:
                raise AssertionError(f"unsupported filter {expected!r}")
        elif actual != expected:
            return False
    return True


class _Collection:
    def __init__(self):
        self._docs: list[dict] = []
        self._next_id = 1

    def insert_one(self, doc: dict):
        stored = copy.deepcopy(doc)
        stored.setdefault("_id", self._next_id)
        self._next_id += 1
        self._docs.append(stored)
        return _InsertOneResult(stored["_id"])

    def insert_many(self, docs: list[dict]):
        ids = [self.insert_one(doc).inserted_id for doc in docs]
        return _InsertManyResult(ids)

    def find(self, filt=None, projection=None, skip=0, limit=0, sort=None, **kwargs):
        docs = [copy.deepcopy(doc) for doc in self._docs if _matches(doc, filt)]
        if sort:
            docs = _sort_docs(docs, sort)
        if skip:
            docs = docs[skip:]
        if limit:
            docs = docs[:limit]
        return _Cursor([_project(doc, projection) for doc in docs])

    def find_one(self, filt=None, projection=None, sort=None, **kwargs):
        found = list(self.find(filt, projection=projection, sort=sort).limit(1))
        return found[0] if found else None

    def update_one(self, filt: dict, update: dict, upsert: bool = False):
        for doc in self._docs:
            if _matches(doc, filt):
                self._apply(doc, update)
                return
        if not upsert:
            return
        created = copy.deepcopy(filt)
        set_on_insert = update.get("$setOnInsert") or {}
        created.update(copy.deepcopy(set_on_insert))
        created.setdefault("_id", self._next_id)
        self._next_id += 1
        self._apply(created, update)
        self._docs.append(created)

    @staticmethod
    def _apply(doc: dict, update: dict) -> None:
        for key, value in (update.get("$set") or {}).items():
            doc[key] = copy.deepcopy(value)
        for key, value in (update.get("$inc") or {}).items():
            doc[key] = doc.get(key, 0) + value


class _MemoryDatabase:
    """In-memory stand-in for the Mongo collections this pipeline touches.

    storage.py and the timeline routes call insert_one, insert_many, find,
    find_one, and update_one. This implements those calls so the real feeder
    and timeline functions can run here. It does not implement the differ.
    """

    def __init__(self):
        self._collections: dict[str, _Collection] = {}

    def __getitem__(self, name: str) -> _Collection:
        return self._collections.setdefault(name, _Collection())


@pytest.fixture
def memory_db(monkeypatch):
    database = _MemoryDatabase()
    storage.init_db(database)
    monkeypatch.setattr(changes_api, "get_db", lambda: database)
    return database


def _ingest(xml_text: str) -> dict:
    body = _parse_trip_search(xml_text)
    meta = {
        "requestXml": "<Trip_SearchRQ/>",
        "httpStatus": 200,
        "durationMs": 1,
    }
    return _process_api_call(
        "Reservations",
        "reservations",
        _FLIGHT,
        body,
        xml_text,
        meta,
        convert_reservations,
        (body, _FLIGHT["airline"], _FLIGHT["flightNumber"],
         _FLIGHT["origin"], _FLIGHT["departureDate"]),
    )


def _stored_snapshots(database) -> list[dict]:
    return list(
        database["snapshots"].find(
            {"snapshotType": "reservations"},
            sort=[("sequenceNumber", 1)],
        )
    )


def _ingest_pair(database, before_xml: str, after_xml: str) -> tuple[dict, dict, list[dict]]:
    _ingest(before_xml)
    second = _ingest(after_xml)
    snapshots = _stored_snapshots(database)
    assert len(snapshots) == 2
    deltas = _segment_deltas(snapshots[0]["data"], snapshots[1]["data"])
    return second, deltas, list(database["changes"].find({}))


def _timeline():
    return changes_api.get_flight_timeline(
        _FLIGHT["flightNumber"],
        origin=_FLIGHT["origin"],
        date=_FLIGHT["departureDate"],
    )


def _activity():
    return changes_api.get_activity_feed(
        date=_FLIGHT["departureDate"],
        limit=50,
        categories=None,
    )


def test_unchanged_itinerary_writes_no_reservation_change(memory_db):
    # fetchedAt is part of the checksum and has one-second resolution. Wait
    # so the second snapshot is not a checksum duplicate and the differ runs.
    _ingest(_BASE_XML)
    time.sleep(1.1)
    second = _ingest(_BASE_XML)
    snapshots = _stored_snapshots(memory_db)
    assert second["isDuplicate"] is False
    assert _segment_deltas(snapshots[0]["data"], snapshots[1]["data"]) == []
    assert list(memory_db["changes"].find({})) == []
    assert second["changesStored"] == 0


def test_party_size_change_is_still_recorded(memory_db):
    after_xml = _BASE_XML.replace('numberInParty="1"', 'numberInParty="3"', 1)
    second, deltas, changes = _ingest_pair(memory_db, _BASE_XML, after_xml)
    assert deltas == []
    party = [c for c in changes if c.get("changeType") == "RESERVATION_PARTY_CHANGE"]
    assert len(party) == 1
    assert party[0]["oldValue"] == "1"
    assert party[0]["newValue"] == "3"
    assert "GCPVKA" in str(party[0].get("field"))
    assert second["changesStored"] == 1
    timeline = _timeline()
    assert any(event.get("eventType") == "RESERVATION_PARTY_CHANGE" for event in timeline["events"])
    feed = _activity()
    assert any(event.get("eventType") == "RESERVATION_PARTY_CHANGE" for event in feed["events"])


@pytest.mark.parametrize(
    ("old", "new", "field", "expected"),
    [
        (
            "<stl19:ActionCode>HK</stl19:ActionCode>",
            "<stl19:ActionCode>UN</stl19:ActionCode>",
            "status",
            "UN",
        ),
        (
            "<stl19:ScheduleChangeIndicator>false</stl19:ScheduleChangeIndicator>",
            "<stl19:ScheduleChangeIndicator>true</stl19:ScheduleChangeIndicator>",
            "scheduleChangeIndicator",
            True,
        ),
        (
            "<stl19:DepartureDateTime>2026-03-18T17:40:00</stl19:DepartureDateTime>",
            "<stl19:DepartureDateTime>2026-03-18T19:15:00</stl19:DepartureDateTime>",
            "departureDate",
            "2026-03-18T19:15:00",
        ),
        (
            "<stl19:DepartureDateTime>2026-03-18T17:40:00</stl19:DepartureDateTime>",
            "<stl19:DepartureDateTime>2026-03-19T17:40:00</stl19:DepartureDateTime>",
            "departureDate",
            "2026-03-19T17:40:00",
        ),
        (
            "<stl19:ArrivalDateTime>2026-03-18T20:10:00</stl19:ArrivalDateTime>",
            "<stl19:ArrivalDateTime>2026-03-18T22:05:00</stl19:ArrivalDateTime>",
            "arrivalDate",
            "2026-03-18T22:05:00",
        ),
        (
            "<stl19:FlightNumber>2057</stl19:FlightNumber>",
            "<stl19:FlightNumber>2060</stl19:FlightNumber>",
            "flightNumber",
            "2060",
        ),
    ],
)
def test_segment_disruption_reaches_timeline_and_activity(
    memory_db, old, new, field, expected
):
    after_xml = _replace_first_air(_BASE_XML, old, new)
    second, deltas, changes = _ingest_pair(memory_db, _BASE_XML, after_xml)
    assert second["isDuplicate"] is False
    relevant = [delta for delta in deltas if delta["field"] == field and delta["new"] == expected]
    assert relevant, (
        f"stored reservation segments did not record {field}={expected!r}; "
        f"deltas={deltas}"
    )
    parties = [
        change for change in changes
        if change.get("changeType") == "RESERVATION_PARTY_CHANGE"
    ]
    assert parties == []
    missing = [delta for delta in relevant if not any(_change_records(change, delta) for change in changes)]
    summary = [
        {
            "changeType": change.get("changeType"),
            "field": change.get("field"),
            "oldValue": change.get("oldValue"),
            "newValue": change.get("newValue"),
        }
        for change in changes
    ]
    assert not missing, (
        "same record locator and party size, but the reservation diff wrote no "
        f"change for {missing}. stored changes={summary}. "
        f"changesStored={second['changesStored']}"
    )

    try:
        timeline = _timeline()
    except HTTPException as exc:
        pytest.fail(
            f"flight timeline omitted the {field} disruption "
            f"({exc.status_code}: {exc.detail})"
        )
    timeline_missing = [
        delta for delta in relevant
        if not any(_timeline_records(event, delta) for event in timeline["events"])
    ]
    assert not timeline_missing, (
        f"flight timeline has no {field} event for {timeline_missing}. "
        f"events={timeline['events']}"
    )

    feed = _activity()
    feed_missing = [
        delta for delta in relevant
        if not any(_description_records(event, delta) for event in feed["events"])
    ]
    assert not feed_missing, (
        f"activity feed omitted the {field} disruption {feed_missing}. "
        f"events={feed['events']}"
    )
