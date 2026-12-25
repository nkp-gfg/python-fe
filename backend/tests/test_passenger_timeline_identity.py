"""Passenger history is keyed by PNR + last name + first name.

Several travelers on one booking share a record locator. The timeline and
passenger-change routes must return only the named traveler's events and
current state, and refuse a locator-only request.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import mongomock
import pytest

from backend.api.routes import changes

FLIGHT = "072"
ORIGIN = "BAH"
DATE = "2026-04-01"
PNR = "SHARE1"


def _pax(last, first, seat, boarded):
    return {
        "pnr": PNR, "lastName": last, "firstName": first, "cabin": "Y",
        "bookingClass": "V", "seat": seat, "isCheckedIn": boarded,
        "isBoarded": boarded, "bagCount": 0,
    }


FIRST = _pax("ALI", "AHMED", "12A", True)
SECOND = _pax("ALI", "SARA", "14C", False)


def _change(change_type, at, pax):
    return {
        "flightNumber": FLIGHT, "origin": ORIGIN, "departureDate": DATE,
        "changeType": change_type, "detectedAt": at,
        "passenger": {k: pax[k] for k in ("pnr", "lastName", "firstName")},
    }


@pytest.fixture
def client(monkeypatch):
    db = mongomock.MongoClient()["falconeye"]
    db["snapshots"].insert_one({
        "flightNumber": FLIGHT, "origin": ORIGIN, "departureDate": DATE,
        "snapshotType": "passenger_list", "sequenceNumber": 1,
        "data": {"passengers": [FIRST, SECOND]},
    })
    db["changes"].insert_many([
        _change("PASSENGER_ADDED", "2026-04-01T08:00:00Z", FIRST),
        _change("PASSENGER_ADDED", "2026-04-01T08:01:00Z", SECOND),
        _change("BOARDED", "2026-04-01T09:00:00Z", FIRST),
    ])
    monkeypatch.setattr(changes, "get_db", lambda: db)
    app = FastAPI()
    app.include_router(changes.router)
    return TestClient(app)


def _timeline(client, **names):
    return client.get(
        f"/flights/{FLIGHT}/passengers/{PNR}/timeline",
        params={"origin": ORIGIN, "date": DATE, **names},
    )


def test_timeline_returns_only_the_named_traveler(client):
    body = _timeline(client, last_name="ALI", first_name="SARA").json()
    assert body["passenger"] == {"pnr": PNR, "lastName": "ALI", "firstName": "SARA"}
    assert body["currentState"]["seat"] == "14C"
    assert body["currentState"]["isBoarded"] is False
    assert [e["changeType"] for e in body["events"]] == ["PASSENGER_ADDED"]
    assert all(e["passenger"]["firstName"] == "SARA" for e in body["events"])


@pytest.mark.parametrize("names", [
    {},
    {"last_name": "ALI"},
    {"first_name": "SARA"},
    {"last_name": " ", "first_name": "SARA"},
    {"last_name": "ALI", "first_name": ""},
])
def test_timeline_refuses_locator_only_requests(client, names):
    response = _timeline(client, **names)
    assert response.status_code in (400, 422)
    assert "events" not in response.json()


def test_timeline_unknown_traveler_is_not_found(client):
    assert _timeline(client, last_name="ALI", first_name="NOBODY").status_code == 404


def test_passenger_changes_follow_the_named_traveler(client):
    url = f"/flights/{FLIGHT}/changes/passenger/{PNR}"
    rows = client.get(url, params={"date": DATE, "last_name": "ALI", "first_name": "SARA"}).json()
    assert [r["passenger"]["firstName"] for r in rows] == ["SARA"]
    assert client.get(url, params={"date": DATE}).status_code in (400, 422)
