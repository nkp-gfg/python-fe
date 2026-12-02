"""Carrier isolation for flight change history.

These tests fail while change documents omit the airline and while timeline,
audit, activity, and the other flight-number lookups treat flight number +
origin + date as unique across carriers. They pass once each change is stored
with the airline that was ingested and every one of those reads requires that
airline.

The Sabre stand-in replaces only the HTTP POST. Session creation, request
templates, XML parsing, conversion, diffing, storage, and the HTTP reads all
run the product code. Which payload comes back is chosen from the airline
code inside the SOAP request the product built.
"""

import os
import re
import time

os.environ["SABRE_API_DELAY_SECONDS"] = "0"
os.environ.setdefault("SABRE_BASE_URL", "http://127.0.0.1:9")
os.environ.setdefault("SABRE_CPAID", "TEST")
os.environ.setdefault("SABRE_USERNAME", "placeholder-user")
os.environ.setdefault("SABRE_PASSWORD", "placeholder-password")
os.environ.setdefault("SABRE_PSEUDO_CITY_CODE", "TEST")
os.environ.setdefault("SABRE_ORGANIZATION", "TEST")
os.environ.setdefault("SABRE_DOMAIN", "TEST")
os.environ.setdefault("MONGODB_URI", "mongodb://127.0.0.1:1")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1")

import mongomock
import pytest
from fastapi.testclient import TestClient

from backend.api import database
from backend.api.routes import flights as flights_route
from backend.feeder import storage
from backend.sabre import client as sabre_client

FLIGHT = "2057"
ORIGIN = "BAH"
DEPARTURE_DATE = "2026-06-01"
DEPARTURE_DT = "2026-06-01T10:00:00"
GF = "GF"
XX = "XX"
ALICE = {"last": "HADDAD", "first": "ALICE", "pnr": "GFAAA1", "pid": "GF0001"}
BOB = {"last": "KARIM", "first": "BOB", "pnr": "XXBBB2", "pid": "XX0002"}

# Mutated by the test between ingests. The HTTP stand-in selects a profile
# from the airline element of the outbound Sabre request.
PROFILES = {}
OBSERVED_REQUESTS = []


def _soap(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap-env:Header/>"
        f"<soap-env:Body>{body}</soap-env:Body>"
        "</soap-env:Envelope>"
    )


def _airline_from_request(body: str) -> str:
    match = re.search(r"<(?:[\w]+:)?Airline(?:Code)?>([^<]+)</", body)
    if not match:
        raise AssertionError("Sabre request did not contain an airline element")
    return match.group(1)


def _flight_status_xml(airline: str, profile: dict) -> str:
    return _soap(
        "<ns3:ACS_FlightDetailRS "
        'xmlns:ns3="http://services.sabre.com/ACS/BSO/flightDetail/v3">'
        "<ItineraryResponseList><ItineraryInfoResponse>"
        f"<Airline>{airline}</Airline>"
        f"<Flight>{FLIGHT}</Flight>"
        f"<Origin>{ORIGIN}</Origin>"
        f"<DepartureDate>{DEPARTURE_DATE}</DepartureDate>"
        f"<DepartureGate>{profile['gate']}</DepartureGate>"
        "<DepartureTerminal>1</DepartureTerminal>"
        "<BoardingTime>08:00</BoardingTime>"
        "<FlightStatus>OPENCI</FlightStatus>"
        "</ItineraryInfoResponse></ItineraryResponseList>"
        "</ns3:ACS_FlightDetailRS>"
    )


def _passenger_xml(airline: str, profile: dict) -> str:
    pax = profile["pax"]
    checked = "true" if profile["checked_in"] else "false"
    return _soap(
        "<GetPassengerListRS>"
        "<ItineraryInfo><Itinerary>"
        f"<Airline>{airline}</Airline>"
        f"<Flight>{FLIGHT}</Flight>"
        f"<Origin>{ORIGIN}</Origin>"
        "<Destination>DXB</Destination>"
        "</Itinerary>"
        f"<DepartureGate>{profile['gate']}</DepartureGate>"
        "</ItineraryInfo>"
        "<PassengerInfoList><PassengerInfo>"
        "<Name_Details>"
        f"<LastName>{pax['last']}</LastName>"
        f"<FirstName>{pax['first']}</FirstName>"
        "</Name_Details>"
        f"<PNRLocator>{pax['pnr']}</PNRLocator>"
        f"<PassengerID>{pax['pid']}</PassengerID>"
        "<LineNumber>1</LineNumber>"
        "<BookingClass>Y</BookingClass>"
        "<Cabin>Y</Cabin>"
        "<PassengerType>F</PassengerType>"
        "<BagCount>0</BagCount>"
        f"<CheckIn_Info><CheckInStatus>{checked}</CheckInStatus></CheckIn_Info>"
        "<Boarding_Info><BoardStatus>false</BoardStatus></Boarding_Info>"
        "<BoardingPassFlag>false</BoardingPassFlag>"
        "<Indicators><Indicator>Revenue</Indicator></Indicators>"
        "</PassengerInfo></PassengerInfoList>"
        "</GetPassengerListRS>"
    )


def _reservations_xml() -> str:
    return _soap('<Trip_SearchRS><ReservationsList NumberResults="0"/></Trip_SearchRS>')


def _session_xml() -> str:
    return _soap(
        "<wsse:Security>"
        "<wsse:BinarySecurityToken>placeholder-token</wsse:BinarySecurityToken>"
        "</wsse:Security>"
    )


class _HttpResponse:
    def __init__(self, text: str, status_code: int = 200):
        self.text = text
        self.status_code = status_code


def _fake_post(url, data=None, headers=None, timeout=None):
    body = data if isinstance(data, str) else (data or b"").decode()
    action = (headers or {}).get("SOAPAction", "")
    OBSERVED_REQUESTS.append({"action": action, "body": body})
    if action == "SessionCreateRQ":
        return _HttpResponse(_session_xml())
    if action == "SessionCloseRQ":
        return _HttpResponse(_soap(""))
    if action in ("Trip_ReportsRQ", "VerifyFlightDetailsLLSRQ"):
        return _HttpResponse("unavailable", status_code=500)
    airline = _airline_from_request(body)
    profile = PROFILES[airline]
    if action == "ACS_FlightDetailRQ":
        return _HttpResponse(_flight_status_xml(airline, profile))
    if action == "GetPassengerListRQ":
        return _HttpResponse(_passenger_xml(airline, profile))
    if action == "Trip_SearchRQ":
        return _HttpResponse(_reservations_xml())
    raise AssertionError(f"unexpected Sabre action {action}")


@pytest.fixture()
def api():
    PROFILES.clear()
    OBSERVED_REQUESTS.clear()
    flights_route._dashboard_cache.clear()
    mongo = mongomock.MongoClient()
    db = mongo["falconeye"]
    database._client = mongo
    database._db = db
    storage.init_db(db)
    original_post = sabre_client.requests.post
    sabre_client.requests.post = _fake_post
    try:
        with TestClient(database_app()) as client:
            yield client, db
    finally:
        sabre_client.requests.post = original_post
        database.close_db()
        storage._db = None
        storage._client = None


def database_app():
    from backend.api.main import app
    return app


def _ingest(client, airline: str):
    # fetchedAt is stored at one-second resolution, so each ingest must land
    # in its own second for "latest document" reads to be deterministic.
    time.sleep(1.1)
    response = client.post(
        "/flights/ingest",
        json={
            "airline": airline,
            "flightNumber": FLIGHT,
            "origin": ORIGIN,
            "departureDate": DEPARTURE_DATE,
            "departureDateTime": DEPARTURE_DT,
            "flightSequenceNumber": 1001,
        },
    )
    assert response.status_code == 200, response.text
    assert response.status_code not in (401, 403)
    return response.json()


def _qs(airline: str, **extra):
    params = {
        "airline": airline,
        "origin": ORIGIN,
        "date": DEPARTURE_DATE,
    }
    params.update(extra)
    return params


def _blob(payload) -> str:
    return str(payload)


def test_other_carrier_events_stay_out_of_the_original_flight(api):
    client, db = api

    PROFILES[GF] = {"gate": "A1", "checked_in": False, "pax": ALICE}
    _ingest(client, GF)

    PROFILES[GF] = {"gate": "A1", "checked_in": True, "pax": ALICE}
    _ingest(client, GF)

    PROFILES[XX] = {"gate": "Z9", "checked_in": False, "pax": BOB}
    _ingest(client, XX)

    PROFILES[XX] = {"gate": "Z8", "checked_in": True, "pax": BOB}
    _ingest(client, XX)

    xx_requests = [
        item for item in OBSERVED_REQUESTS
        if item["action"] in ("ACS_FlightDetailRQ", "GetPassengerListRQ")
        and f">{XX}<" in item["body"]
    ]
    assert xx_requests, "ingest never sent the other airline to Sabre"
    assert any(_airline_from_request(item["body"]) == XX for item in xx_requests)

    stored = list(db["changes"].find({}, {"_id": 0}))
    assert stored, "ingestion produced no change documents"
    for doc in stored:
        assert doc.get("airline") in (GF, XX)
        last = ((doc.get("passenger") or {}).get("lastName"))
        if last == ALICE["last"]:
            assert doc["airline"] == GF
            assert doc["changeType"] != "PASSENGER_REMOVED"
        if last == BOB["last"]:
            assert doc["airline"] == XX
        if doc.get("changeType") == "GATE_CHANGE" and doc.get("newValue") in ("Z8", "Z9"):
            assert doc["airline"] == XX

    timeline = client.get(f"/flights/{FLIGHT}/timeline", params=_qs(GF))
    assert timeline.status_code == 200, timeline.text
    gf_timeline = timeline.json()
    gf_text = _blob(gf_timeline)
    assert ALICE["last"] in gf_text
    assert "CHECKED_IN" in gf_text
    assert BOB["last"] not in gf_text
    assert BOB["pnr"] not in gf_text
    assert "Z8" not in gf_text
    assert "Z9" not in gf_text
    for event in gf_timeline["events"]:
        if event.get("eventType") and event["eventType"] != "SNAPSHOT_TAKEN":
            assert event.get("airline") == GF
    passenger_snapshots = [
        event for event in gf_timeline["events"]
        if (event.get("details") or {}).get("snapshotType") == "passenger_list"
    ]
    assert len(passenger_snapshots) == 2

    xx_timeline = client.get(f"/flights/{FLIGHT}/timeline", params=_qs(XX))
    assert xx_timeline.status_code == 200, xx_timeline.text
    xx_text = _blob(xx_timeline.json())
    assert BOB["last"] in xx_text
    assert "CHECKED_IN" in xx_text
    assert ALICE["last"] not in xx_text
    assert ALICE["pnr"] not in xx_text

    alice_tl = client.get(
        f"/flights/{FLIGHT}/passengers/{ALICE['pnr']}/timeline",
        params=_qs(GF),
    )
    assert alice_tl.status_code == 200, alice_tl.text
    alice_body = alice_tl.json()
    alice_types = [event["changeType"] for event in alice_body["events"]]
    assert "CHECKED_IN" in alice_types
    assert "PASSENGER_REMOVED" not in alice_types
    assert BOB["last"] not in _blob(alice_body)

    bob_on_gf = client.get(
        f"/flights/{FLIGHT}/passengers/{BOB['pnr']}/timeline",
        params=_qs(GF),
    )
    assert bob_on_gf.status_code == 404

    bob_tl = client.get(
        f"/flights/{FLIGHT}/passengers/{BOB['pnr']}/timeline",
        params=_qs(XX),
    )
    assert bob_tl.status_code == 200, bob_tl.text
    assert ALICE["last"] not in _blob(bob_tl.json())
    assert "CHECKED_IN" in [event["changeType"] for event in bob_tl.json()["events"]]

    gf_changes = client.get(f"/flights/{FLIGHT}/changes", params=_qs(GF))
    assert gf_changes.status_code == 200, gf_changes.text
    for doc in gf_changes.json():
        assert doc.get("airline") == GF
        assert (doc.get("passenger") or {}).get("lastName") != BOB["last"]
        assert doc.get("newValue") not in ("Z8", "Z9")

    xx_changes = client.get(f"/flights/{FLIGHT}/changes", params=_qs(XX))
    assert xx_changes.status_code == 200, xx_changes.text
    for doc in xx_changes.json():
        assert doc.get("airline") == XX
        assert (doc.get("passenger") or {}).get("lastName") != ALICE["last"]

    alice_changes = client.get(
        f"/flights/{FLIGHT}/changes/passenger/{ALICE['pnr']}",
        params=_qs(GF),
    )
    assert alice_changes.status_code == 200, alice_changes.text
    assert BOB["last"] not in _blob(alice_changes.json())
    assert all(doc.get("airline") == GF for doc in alice_changes.json())

    bob_changes_on_gf = client.get(
        f"/flights/{FLIGHT}/changes/passenger/{BOB['pnr']}",
        params=_qs(GF),
    )
    assert bob_changes_on_gf.status_code == 404

    summary = client.get(f"/flights/{FLIGHT}/changes/summary", params=_qs(GF))
    assert summary.status_code == 200, summary.text
    summary_body = summary.json()
    assert "CHECKED_IN" in summary_body["changeTypes"]
    assert "PASSENGER_ADDED" not in summary_body["changeTypes"]
    assert "PASSENGER_REMOVED" not in summary_body["changeTypes"]

    audit = client.get(f"/flights/{FLIGHT}/audit", params=_qs(GF))
    assert audit.status_code == 200, audit.text
    audit_text = _blob(audit.json())
    assert ALICE["last"] in audit_text
    assert BOB["last"] not in audit_text
    assert BOB["pnr"] not in audit_text

    xx_audit = client.get(f"/flights/{FLIGHT}/audit", params=_qs(XX))
    assert xx_audit.status_code == 200, xx_audit.text
    xx_audit_text = _blob(xx_audit.json())
    assert BOB["last"] in xx_audit_text
    assert ALICE["last"] not in xx_audit_text
    assert ALICE["pnr"] not in xx_audit_text

    feed = client.get(
        "/activity/feed",
        params={"date": DEPARTURE_DATE, "airline": GF, "limit": 200},
    )
    assert feed.status_code == 200, feed.text
    feed_body = feed.json()
    feed_text = _blob(feed_body)
    assert ALICE["last"] in feed_text
    assert BOB["last"] not in feed_text
    assert BOB["pnr"] not in feed_text
    for event in feed_body["events"]:
        assert event.get("airline") == GF
        assert event.get("flightNumber") == FLIGHT

    xx_feed = client.get(
        "/activity/feed",
        params={"date": DEPARTURE_DATE, "airline": XX, "categories": "checkin,flight", "limit": 200},
    )
    assert xx_feed.status_code == 200, xx_feed.text
    xx_feed_text = _blob(xx_feed.json())
    assert BOB["last"] in xx_feed_text
    assert ALICE["last"] not in xx_feed_text
    for event in xx_feed.json()["events"]:
        assert event.get("airline") == XX

    progress = client.get(f"/flights/{FLIGHT}/boarding-progress", params=_qs(GF))
    assert progress.status_code == 200, progress.text
    progress_text = _blob(progress.json())
    assert ALICE["last"] in progress_text
    assert BOB["last"] not in progress_text
    assert progress.json()["checkinProgress"]["current"] == 1

    badges = client.get(f"/flights/{FLIGHT}/passengers/history-badges", params=_qs(GF))
    assert badges.status_code == 200, badges.text
    badge_body = badges.json()
    assert ALICE["pnr"] in badge_body
    assert BOB["pnr"] not in badge_body

    passengers = client.get(f"/flights/{FLIGHT}/passengers", params=_qs(GF))
    assert passengers.status_code == 200, passengers.text
    passenger_body = passengers.json()
    assert passenger_body.get("airline") == GF
    assert [pax["lastName"] for pax in passenger_body["passengers"]] == [ALICE["last"]]

    xx_passengers = client.get(f"/flights/{FLIGHT}/passengers", params=_qs(XX))
    assert xx_passengers.status_code == 200, xx_passengers.text
    xx_passenger_body = xx_passengers.json()
    assert xx_passenger_body.get("airline") == XX
    assert [pax["lastName"] for pax in xx_passenger_body["passengers"]] == [BOB["last"]]

    historical = client.get(
        f"/flights/{FLIGHT}/passengers",
        params=_qs(GF, snapshot_sequence=99),
    )
    assert historical.status_code == 200, historical.text
    assert [pax["lastName"] for pax in historical.json()["passengers"]] == [ALICE["last"]]

    history = client.get(f"/flights/{FLIGHT}/status/history", params=_qs(GF))
    assert history.status_code == 200, history.text
    assert {doc.get("gate") for doc in history.json()} == {"A1"}
    assert all(doc.get("airline") == GF for doc in history.json())

    # GF is requested first so a cache key that ignores airline cannot satisfy XX.
    dashboard_gf = client.get(f"/flights/{FLIGHT}/dashboard", params=_qs(GF))
    assert dashboard_gf.status_code == 200, dashboard_gf.text
    gf_dash = dashboard_gf.json()
    assert gf_dash["flightStatus"]["gate"] == "A1"
    assert gf_dash["flightStatus"]["airline"] == GF
    assert "PASSENGER_ADDED" not in (gf_dash.get("changeSummary") or {})
    assert BOB["last"] not in _blob(gf_dash)

    dashboard_xx = client.get(f"/flights/{FLIGHT}/dashboard", params=_qs(XX))
    assert dashboard_xx.status_code == 200, dashboard_xx.text
    xx_dash = dashboard_xx.json()
    assert xx_dash["flightStatus"]["gate"] == "Z8"
    assert xx_dash["flightStatus"]["airline"] == XX
    assert ALICE["last"] not in _blob(xx_dash)
