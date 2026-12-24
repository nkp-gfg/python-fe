"""Document edit codes must keep their Sabre meanings on the timelines."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes import changes as changes_routes
from backend.feeder.differ import diff_passenger_list

FLIGHT_INFO = {"flightNumber": "2006", "origin": "LHR", "departureDate": "2026-03-18"}


def _pax(pnr, edit_codes):
    return {"pnr": pnr, "lastName": pnr, "firstName": "PAX", "cabin": "Y",
            "bookingClass": "Y", "seat": "21A", "bagCount": 0,
            "passengerType": "F", "editCodes": edit_codes}


class _Cursor(list):
    def sort(self, key, direction=1):
        super().sort(key=lambda doc: doc.get(key) or "", reverse=direction == -1)
        return self

    def limit(self, count):
        return _Cursor(self[:count])


class _Collection:
    def __init__(self, docs):
        self._docs = docs

    def find(self, query, projection=None):
        return _Cursor(
            dict(doc) for doc in self._docs
            if all(doc.get(key) == value for key, value in query.items()
                   if "." not in key)
            and all((doc.get("passenger") or {}).get(key.split(".", 1)[1]) == value
                    for key, value in query.items() if key.startswith("passenger."))
        )

    def find_one(self, query, sort=None, projection=None):
        return next(iter(self.find(query)), None)


class _Database:
    def __init__(self, changes):
        self._collections = {"changes": _Collection(changes)}

    def __getitem__(self, name):
        return self._collections.setdefault(name, _Collection([]))


def _document_changes():
    before = {"snapshotId": "s1", "data": {"passengers": [
        _pax("DOCS01", []), _pax("DOCA01", []), _pax("DOCV01", []), _pax("DCVI01", []),
    ]}}
    after = {"snapshotId": "s2", "data": {"passengers": [
        _pax("DOCS01", ["DOCS"]), _pax("DOCA01", ["DOCA"]),
        _pax("DOCV01", ["DOCV"]), _pax("DCVI01", ["DCVI"]),
    ]}}
    changes = diff_passenger_list(before, after, FLIGHT_INFO)
    for change in changes:
        change.setdefault("detectedAt", "2026-03-18T10:00:00Z")
    return [c for c in changes if c["changeType"] == "DOCUMENT_ADDED"]


def _assert_wording(description, code):
    assert code in description
    folded = description.casefold()
    if code == "DOCV":
        assert "documents verified" in folded
    else:
        assert "verif" not in folded
    if code == "DOCS":
        assert "travel documentation present" in folded
    if code == "DOCA":
        assert "address documentation present" in folded


def test_document_codes_keep_distinct_meanings_on_every_timeline(monkeypatch):
    changes = _document_changes()
    assert {c["newValue"] for c in changes} == {"DOCS", "DOCA", "DOCV", "DCVI"}
    monkeypatch.setattr(changes_routes, "get_db", lambda: _Database(changes))

    date, origin = FLIGHT_INFO["departureDate"], FLIGHT_INFO["origin"]
    passenger = changes_routes.get_passenger_timeline("2006", "DOCS01", date=date, origin=origin)
    docs_events = [e for e in passenger["events"] if e["changeType"] == "DOCUMENT_ADDED"]
    assert len(docs_events) == 1
    _assert_wording(docs_events[0]["description"], "DOCS")

    flight = changes_routes.get_flight_timeline("2006", origin=origin, date=date)
    feed = changes_routes.get_activity_feed(date=date, limit=50, categories=None)
    for events in (flight["events"], feed["events"]):
        described = {}
        for event in events:
            if event["eventType"] == "DOCUMENT_ADDED":
                code = event["passenger"]["pnr"][:4]
                described[code] = event["description"]
                _assert_wording(event["description"], code)
        assert set(described) == {"DOCS", "DOCA", "DOCV", "DCVI"}
        assert len(set(described.values())) == 4
