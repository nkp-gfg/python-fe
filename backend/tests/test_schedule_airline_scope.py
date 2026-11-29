"""Stored schedules must not serve another carrier's timetable.

These tests fail while the vulnerability is present. They call the live
lookup and ingest routes, parse the Sabre reply with the real client, and
read the schedule back through the routes dispatchers use.

Sabre HTTP and MongoDB are replaced locally. The stand-in HTTP server
returns SOAP that the real parser and converter turn into a timetable.
mongomock applies the filter and fetchedAt sort the routes send.
"""

import os
import re

os.environ["SABRE_API_DELAY_SECONDS"] = "0"
os.environ["SABRE_BASE_URL"] = "http://sabre.invalid"
os.environ["SABRE_CPAID"] = "placeholder"
os.environ["SABRE_USERNAME"] = "placeholder"
os.environ["SABRE_PASSWORD"] = "placeholder"
os.environ["SABRE_PSEUDO_CITY_CODE"] = "placeholder"
os.environ["SABRE_ORGANIZATION"] = "placeholder"
os.environ["SABRE_DOMAIN"] = "placeholder"
os.environ["MONGODB_URI"] = "mongodb://localhost:27017"

import mongomock
import pytest
from fastapi.testclient import TestClient

import backend.api.database as database
import backend.feeder.converter as converter
import backend.feeder.storage as storage
import backend.sabre.client as sabre_client

database.MongoClient = mongomock.MongoClient
storage.MongoClient = mongomock.MongoClient

from backend.api.main import app  # noqa: E402
from backend.api.routes import flights as flights_routes  # noqa: E402


DEPARTURE_DATE = "2026-11-29"

GULF_AIR = {
    "airline": "GF",
    "departure": "2026-11-29T06:10:00",
    "arrival": "2026-11-29T10:25:00",
    "origin": "BAH",
    "origin_terminal": "T1",
    "destination": "LHR",
    "destination_terminal": "T4",
    "aircraft": "32N",
    "miles": 3201,
    "elapsed": "0415",
    "meal": "M",
}

OTHER_CARRIER = {
    "airline": "BA",
    "departure": "2026-11-29T18:40:00",
    "arrival": "2026-11-29T21:05:00",
    "origin": "LHR",
    "origin_terminal": "T5",
    "destination": "JFK",
    "destination_terminal": "T8",
    "aircraft": "789",
    "miles": 3452,
    "elapsed": "0825",
    "meal": "D",
}

MISMATCHED_REPLY = {
    "airline": "BA",
    "departure": "2026-11-29T23:50:00",
    "arrival": "2026-11-30T07:15:00",
    "origin": "LHR",
    "origin_terminal": "T9",
    "destination": "DXB",
    "destination_terminal": "T3",
    "aircraft": "77W",
    "miles": 3414,
    "elapsed": "0725",
    "meal": "H",
}

_SESSION_OK = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Header>
    <wsse:Security>
      <wsse:BinarySecurityToken>placeholder-token</wsse:BinarySecurityToken>
    </wsse:Security>
  </soap-env:Header>
  <soap-env:Body/>
</soap-env:Envelope>"""


class _HttpResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def _schedule_reply(timetable, flight_number):
    """SOAP body shaped for SabreClient._extract_body and convert_schedule."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <VerifyFlightDetailsRS>
      <ApplicationResults status="Complete"/>
      <OriginDestinationOptions>
        <OriginDestinationOption OriginTimeZone="Asia/Bahrain" DestinationTimeZone="Europe/London">
          <FlightSegment DepartureDateTime="{timetable['departure']}" ArrivalDateTime="{timetable['arrival']}" AirMilesFlown="{timetable['miles']}" ElapsedTime="{timetable['elapsed']}" AccumulatedElapsedTime="{timetable['elapsed']}">
            <OriginLocation LocationCode="{timetable['origin']}" Terminal="{timetable['origin_terminal']}"/>
            <DestinationLocation LocationCode="{timetable['destination']}" Terminal="{timetable['destination_terminal']}"/>
            <Equipment AirEquipType="{timetable['aircraft']}"/>
            <MarketingAirline Code="{timetable['airline']}" FlightNumber="{flight_number}"/>
            <Meal Code="{timetable['meal']}"/>
          </FlightSegment>
        </OriginDestinationOption>
      </OriginDestinationOptions>
    </VerifyFlightDetailsRS>
  </soap-env:Body>
</soap-env:Envelope>"""


class SabreStandIn:
    """HTTP stand-in for requests.post used by SabreClient._post.

    Session calls succeed. VerifyFlightDetails returns the SOAP currently
    installed. Every other Sabre action is an HTTP 500, which the client
    turns into SabreError before conversion.
    """

    def __init__(self):
        self.reply_xml = None
        self.verify_bodies = []

    def __call__(self, url, data=None, headers=None, timeout=None):
        action = (headers or {}).get("SOAPAction")
        if action == "VerifyFlightDetailsLLSRQ":
            self.verify_bodies.append(data or "")
            if not self.reply_xml:
                return _HttpResponse(500, "no schedule reply installed")
            return _HttpResponse(200, self.reply_xml)
        if action == "SessionCreateRQ":
            return _HttpResponse(200, _SESSION_OK)
        if action == "SessionCloseRQ":
            return _HttpResponse(200, "<closed/>")
        return _HttpResponse(500, "action not under test")


sabre = SabreStandIn()
stored_schedules = []
_clock = {"tick": 0}
_original_store = storage.store_flight_schedule


def _clock_now():
    _clock["tick"] += 1
    return f"2026-11-29T12:00:{_clock['tick']:02d}Z"


def _recording_store(doc):
    stored_schedules.append(doc)
    return _original_store(doc)


def _requested_airline(request_xml):
    match = re.search(r'MarketingAirline Code="([A-Z0-9]{2})"', request_xml)
    assert match, "VerifyFlightDetails request did not include an airline code"
    return match.group(1)


@pytest.fixture(scope="module")
def client():
    sabre_client.requests.post = sabre
    converter._now_iso = _clock_now
    storage.store_flight_schedule = _recording_store
    with TestClient(app) as test_client:
        storage.init_db(database.get_db())
        yield test_client


@pytest.fixture(autouse=True)
def _reset(client):
    _clock["tick"] = 0
    stored_schedules.clear()
    sabre.reply_xml = None
    sabre.verify_bodies.clear()
    flights_routes._dashboard_cache.clear()
    db = database.get_db()
    for name in list(db.list_collection_names()):
        db[name].drop()
    yield


def _install(timetable, flight_number):
    sabre.reply_xml = _schedule_reply(timetable, flight_number)


def _lookup_timetable(client, airline, timetable, flight_number):
    _install(timetable, flight_number)
    return client.post(
        "/flights/schedule/lookup",
        json={
            "airline": airline,
            "flightNumber": flight_number,
            "departureDate": DEPARTURE_DATE,
        },
    )


def _get_schedule(client, flight_number):
    return client.get(f"/flights/{flight_number}/schedule?date={DEPARTURE_DATE}")


def _assert_gulf_air_timetable(body):
    assert body["airline"] == "GF"
    assert body["scheduledDeparture"] == GULF_AIR["departure"]
    assert body["scheduledArrival"] == GULF_AIR["arrival"]
    assert body["originTerminal"] == GULF_AIR["origin_terminal"]
    assert body["destinationTerminal"] == GULF_AIR["destination_terminal"]
    assert body["aircraftType"] == GULF_AIR["aircraft"]
    assert body["origin"] == GULF_AIR["origin"]
    assert body["destination"] == GULF_AIR["destination"]


def _stored_departures():
    db = database.get_db()
    return [doc.get("scheduledDeparture") for doc in db["flight_schedules"].find({})]


def test_newer_other_airline_lookup_does_not_replace_gulf_air_schedule(client):
    flight_number = "8801"
    gulf = _lookup_timetable(client, "GF", GULF_AIR, flight_number)
    assert gulf.status_code == 200, gulf.text
    assert _requested_airline(sabre.verify_bodies[-1]) == "GF"

    other = _lookup_timetable(client, "BA", OTHER_CARRIER, flight_number)
    assert other.status_code == 200, other.text
    assert _requested_airline(sabre.verify_bodies[-1]) == "BA"
    assert other.json()["scheduledDeparture"] == OTHER_CARRIER["departure"]

    stored = _get_schedule(client, flight_number)
    assert stored.status_code == 200, stored.text
    _assert_gulf_air_timetable(stored.json())


def test_other_airline_lookup_is_not_served_as_the_flight_schedule(client):
    flight_number = "8802"
    other = _lookup_timetable(client, "BA", OTHER_CARRIER, flight_number)
    assert other.status_code == 200, other.text
    assert other.json()["airline"] == "BA"
    assert other.json()["scheduledDeparture"] == OTHER_CARRIER["departure"]
    assert other.json()["aircraftType"] == OTHER_CARRIER["aircraft"]

    stored = _get_schedule(client, flight_number)
    assert stored.status_code == 404


def test_mismatched_sabre_reply_is_not_stored_or_served(client):
    flight_number = "8803"
    gulf = _lookup_timetable(client, "GF", GULF_AIR, flight_number)
    assert gulf.status_code == 200, gulf.text
    stored_before = len(stored_schedules)

    mismatched = _lookup_timetable(client, "GF", MISMATCHED_REPLY, flight_number)
    assert _requested_airline(sabre.verify_bodies[-1]) == "GF"
    new_docs = stored_schedules[stored_before:]
    assert all(
        doc.get("scheduledDeparture") != MISMATCHED_REPLY["departure"]
        for doc in new_docs
    ), "mismatched Sabre reply was inserted before the lookup refused it"
    assert MISMATCHED_REPLY["departure"] not in _stored_departures()

    # A refusal may be an error response or the unstored reply. Either way
    # the stored Gulf Air timetable remains the one the board reads.
    assert mismatched.status_code in (200, 400, 409, 422)
    stored = _get_schedule(client, flight_number)
    assert stored.status_code == 200, stored.text
    _assert_gulf_air_timetable(stored.json())


def test_dashboard_uses_the_flight_carrier_schedule(client):
    flight_number = "8804"
    gulf = _lookup_timetable(client, "GF", GULF_AIR, flight_number)
    assert gulf.status_code == 200, gulf.text
    other = _lookup_timetable(client, "BA", OTHER_CARRIER, flight_number)
    assert other.status_code == 200, other.text

    database.get_db()["flight_status"].insert_one({
        "airline": "GF",
        "flightNumber": flight_number,
        "origin": "BAH",
        "departureDate": DEPARTURE_DATE,
        "fetchedAt": "2026-11-29T12:00:00Z",
        "status": "OPEN",
        "aircraft": {},
    })

    dashboard = client.get(
        f"/flights/{flight_number}/dashboard?origin=BAH&date={DEPARTURE_DATE}"
    )
    assert dashboard.status_code == 200, dashboard.text
    body = dashboard.json()
    _assert_gulf_air_timetable(body["schedule"])
    assert body["flightStatus"]["aircraft"]["type"] == GULF_AIR["aircraft"]


def _ingest(client, airline, flight_number, timetable):
    _install(timetable, flight_number)
    return client.post(
        "/flights/ingest",
        json={
            "airline": airline,
            "flightNumber": flight_number,
            "origin": timetable["origin"],
            "departureDate": DEPARTURE_DATE,
            "departureDateTime": timetable["departure"],
        },
    )


def test_ingest_other_airline_schedule_is_not_served_for_the_flight(client):
    flight_number = "8805"
    ingested = _ingest(client, "BA", flight_number, OTHER_CARRIER)
    assert ingested.status_code in (200, 409), ingested.text
    assert sabre.verify_bodies, "ingest never called VerifyFlightDetails"
    assert _requested_airline(sabre.verify_bodies[-1]) == "BA"

    stored = _get_schedule(client, flight_number)
    assert stored.status_code == 404


def test_ingest_mismatched_reply_is_not_stored(client):
    flight_number = "8806"
    gulf = _lookup_timetable(client, "GF", GULF_AIR, flight_number)
    assert gulf.status_code == 200, gulf.text
    stored_before = len(stored_schedules)

    ingested = _ingest(client, "GF", flight_number, MISMATCHED_REPLY)
    assert ingested.status_code in (200, 400, 409, 422), ingested.text
    assert _requested_airline(sabre.verify_bodies[-1]) == "GF"
    new_docs = stored_schedules[stored_before:]
    assert all(
        doc.get("scheduledDeparture") != MISMATCHED_REPLY["departure"]
        for doc in new_docs
    ), "ingestion inserted a Sabre reply for a different carrier"
    assert MISMATCHED_REPLY["departure"] not in _stored_departures()

    stored = _get_schedule(client, flight_number)
    assert stored.status_code == 200, stored.text
    _assert_gulf_air_timetable(stored.json())
