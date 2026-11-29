"""Passenger change history must stay on the departure that was requested.

Two stored departures can share a flight number and record locator. Change
documents written by the feeder already carry origin and departureDate.
These tests call the HTTP routes that load one passenger's history and
require each response to contain only the requested departure.

They fail while a route accepts a lookup that omits origin or departure
date, or applies limit before those fields are part of the query.

Not covered here, because they are not a locator-scoped passenger history
read: flight change list and summary, flight timeline, boarding progress,
history badges, flight audit, the global activity feed, and the current
passenger-list lookup by PNR.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

# Force the local test database. Never inherit a deployment URI.
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"

import pytest
from fastapi.testclient import TestClient

from backend.api.database import get_db
from backend.api.main import app
from backend.feeder.differ import diff_passenger_list
from backend.feeder.storage import store_changes

FLIGHT = "2057"
PNR = "ABC123"
DATE = "2026-03-19"
OTHER_DATE = "2026-03-20"
BAH_SEAT = "14C"
LHR_SEAT = "2F"
OTHER_DATE_SEAT = "99Z"
BAH_NAME = ("SMITH", "JOHN")
LHR_NAME = ("JONES", "MARY")

PASSENGER_CHANGES = f"/flights/{FLIGHT}/changes/passenger/{PNR}"
PASSENGER_TIMELINE = f"/flights/{FLIGHT}/passengers/{PNR}/timeline"


def _passenger(last, first, seat, checked_in):
    return {
        "pnr": PNR,
        "lastName": last,
        "firstName": first,
        "isCheckedIn": checked_in,
        "isBoarded": False,
        "cabin": "Y",
        "bookingClass": "V",
        "seat": seat,
        "bagCount": 0,
        "passengerType": "F",
    }


def _diff(origin, departure_date, last, first, before, after):
    flight_info = {
        "flightNumber": FLIGHT,
        "origin": origin,
        "departureDate": departure_date,
    }
    before_snap = {
        "snapshotId": f"before-{origin}-{departure_date}",
        "data": {"passengers": [_passenger(last, first, *before)]},
    }
    after_snap = {
        "snapshotId": f"after-{origin}-{departure_date}",
        "data": {"passengers": [_passenger(last, first, *after)]},
    }
    changes = diff_passenger_list(before_snap, after_snap, flight_info)
    assert changes, f"differ produced no changes for {origin} {departure_date}"
    return changes


def _stamp(changes, when_by_type):
    for change in changes:
        change["detectedAt"] = when_by_type[change["changeType"]]
    return changes


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def two_departures(client):
    """Store one locator on two origins, plus a second date at the first origin.

    The other origin's seat change is newer than this origin's check-in.
    A second date at BAH is newer than both. limit=1 returns the other
    departure unless origin and departureDate are filtered first.
    """
    bah = _stamp(
        _diff("BAH", DATE, *BAH_NAME, ("12A", False), (BAH_SEAT, True)),
        {
            "SEAT_CHANGE": "2026-03-19T08:00:00Z",
            "CHECKED_IN": "2026-03-19T09:00:00Z",
        },
    )
    lhr = _stamp(
        _diff("LHR", DATE, *LHR_NAME, ("21A", False), (LHR_SEAT, False)),
        {"SEAT_CHANGE": "2026-03-19T10:00:00Z"},
    )
    other_date = _stamp(
        _diff(
            "BAH",
            OTHER_DATE,
            *BAH_NAME,
            ("1A", True),
            (OTHER_DATE_SEAT, True),
        ),
        {"SEAT_CHANGE": "2026-03-19T11:00:00Z"},
    )
    get_db()["changes"].delete_many({"flightNumber": FLIGHT})
    stored = store_changes(bah + lhr + other_date)
    assert stored == len(bah) + len(lhr) + len(other_date)
    saved = list(get_db()["changes"].find({"flightNumber": FLIGHT}))
    origins = {doc["origin"] for doc in saved}
    assert origins == {"BAH", "LHR"}
    assert {doc["passenger"]["pnr"] for doc in saved} == {PNR}
    yield
    get_db()["changes"].delete_many({"flightNumber": FLIGHT})


def _assert_rejected(response):
    assert response.status_code in (400, 422), response.text
    leaked = [marker for marker in (LHR_NAME[0], LHR_SEAT, OTHER_DATE_SEAT, BAH_SEAT, BAH_NAME[0]) if marker in response.text]
    assert leaked == [], response.text


def test_shared_date_limit_keeps_requested_origin(client, two_departures):
    """Newest event belongs to LHR. A BAH lookup with limit=1 must still return BAH."""
    response = client.get(
        PASSENGER_CHANGES,
        params={"origin": "BAH", "date": DATE, "limit": 1},
    )
    assert response.status_code == 200, response.text
    events = response.json()
    assert len(events) == 1
    event = events[0]
    assert event["origin"] == "BAH"
    assert event["departureDate"] == DATE
    assert event["changeType"] == "CHECKED_IN"
    assert event["field"] == "isCheckedIn"
    assert event["newValue"] == "True"
    assert event["passenger"]["pnr"] == PNR
    assert event["passenger"]["lastName"] == BAH_NAME[0]
    assert event["passenger"]["firstName"] == BAH_NAME[1]
    assert LHR_NAME[0] not in response.text
    assert LHR_SEAT not in response.text
    assert OTHER_DATE_SEAT not in response.text


def test_shared_date_returns_only_requested_departure(client, two_departures):
    response = client.get(
        PASSENGER_CHANGES,
        params={"origin": "BAH", "date": DATE, "limit": 100},
    )
    assert response.status_code == 200, response.text
    events = response.json()
    assert [event["changeType"] for event in events] == ["CHECKED_IN", "SEAT_CHANGE"]
    assert events[1]["field"] == "seat"
    assert events[1]["oldValue"] == "12A"
    assert events[1]["newValue"] == BAH_SEAT
    assert all(event["origin"] == "BAH" for event in events)
    assert all(event["departureDate"] == DATE for event in events)
    assert all(event["passenger"]["lastName"] == BAH_NAME[0] for event in events)
    assert LHR_NAME[0] not in response.text
    assert LHR_SEAT not in response.text
    assert OTHER_DATE_SEAT not in response.text


def test_other_origin_is_not_mixed_into_its_own_history(client, two_departures):
    response = client.get(
        PASSENGER_CHANGES,
        params={"origin": "LHR", "date": DATE, "limit": 100},
    )
    assert response.status_code == 200, response.text
    events = response.json()
    assert len(events) == 1
    event = events[0]
    assert event["origin"] == "LHR"
    assert event["departureDate"] == DATE
    assert event["changeType"] == "SEAT_CHANGE"
    assert event["field"] == "seat"
    assert event["newValue"] == LHR_SEAT
    assert event["passenger"]["lastName"] == LHR_NAME[0]
    assert event["passenger"]["firstName"] == LHR_NAME[1]
    assert BAH_NAME[0] not in response.text
    assert BAH_SEAT not in response.text
    assert OTHER_DATE_SEAT not in response.text


def test_passenger_changes_require_origin(client, two_departures):
    response = client.get(
        PASSENGER_CHANGES,
        params={"date": DATE, "limit": 100},
    )
    _assert_rejected(response)


def test_passenger_changes_require_date(client, two_departures):
    response = client.get(
        PASSENGER_CHANGES,
        params={"origin": "BAH", "limit": 100},
    )
    _assert_rejected(response)


def test_passenger_changes_require_origin_and_date(client, two_departures):
    response = client.get(PASSENGER_CHANGES, params={"limit": 100})
    _assert_rejected(response)


def test_timeline_for_one_departure_excludes_the_other(client, two_departures):
    response = client.get(
        PASSENGER_TIMELINE,
        params={"origin": "BAH", "date": DATE},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["origin"] == "BAH"
    assert body["departureDate"] == DATE
    assert body["pnr"] == PNR
    kinds = [event["changeType"] for event in body["events"]]
    assert kinds == ["SEAT_CHANGE", "CHECKED_IN"]
    seat = body["events"][0]
    assert seat["details"]["field"] == "seat"
    assert seat["details"]["oldValue"] == "12A"
    assert seat["details"]["newValue"] == BAH_SEAT
    assert LHR_NAME[0] not in response.text
    assert LHR_SEAT not in response.text
    assert OTHER_DATE_SEAT not in response.text


def test_timeline_requires_origin(client, two_departures):
    response = client.get(PASSENGER_TIMELINE, params={"date": DATE})
    _assert_rejected(response)


def test_timeline_requires_date(client, two_departures):
    response = client.get(PASSENGER_TIMELINE, params={"origin": "BAH"})
    _assert_rejected(response)


def test_timeline_requires_origin_and_date(client, two_departures):
    response = client.get(PASSENGER_TIMELINE)
    _assert_rejected(response)
