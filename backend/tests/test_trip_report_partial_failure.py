"""Coupled trip-report save drops a successful cancelled-passenger snapshot.

Flight ingestion asks Sabre for the cancelled-passenger report (MLX) and the
ever-booked report (MLC), then inserts one combined trip_reports document only
after both calls return. The flight board reads the newest trip_reports
document. These tests drive the unauthenticated ingest endpoint with the real
Sabre client, converter, storage, and dashboard code. The Sabre HTTP transport
is replaced by a local stand-in that returns the same SOAP envelopes the client
parses; it does not skip conversion or the dashboard query.

The tests fail while a failure of the ever-booked call discards the
cancelled-passenger snapshot that already came back. They pass once that
snapshot is what the board shows, and the ingest response reports the two
calls separately.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

os.environ["SABRE_API_DELAY_SECONDS"] = "0"
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"
os.environ["REDIS_URL"] = "redis://127.0.0.1:6399/0"
os.environ["POSTGRES_URI"] = ""
os.environ["SABRE_BASE_URL"] = "http://127.0.0.1:9"
os.environ["SABRE_CPAID"] = "PLACEHOLDER"
os.environ["SABRE_USERNAME"] = "placeholder-user"
os.environ["SABRE_PASSWORD"] = "placeholder-not-a-secret"
os.environ["SABRE_PSEUDO_CITY_CODE"] = "PLACEHOLDER"
os.environ["SABRE_ORGANIZATION"] = "PLACEHOLDER"
os.environ["SABRE_DOMAIN"] = "PLACEHOLDER"

import requests
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.api.main import app
from backend.api.routes import flights as flights_routes

FLIGHT_NUMBER = "2057"
ORIGIN = "BAH"
DEPARTURE_DATE = "2026-11-29"
NEW_PNRS = ("NEW001", "NEW002")
OLD_PNR = "OLD001"

_SESSION_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    "<soap-env:Envelope xmlns:soap-env=\"http://schemas.xmlsoap.org/soap/envelope/\">"
    "<soap-env:Body>"
    "<wsse:BinarySecurityToken>placeholder-session-token</wsse:BinarySecurityToken>"
    "</soap-env:Body></soap-env:Envelope>"
)

_FLIGHT_STATUS_XML = (
    "<ns3:ACS_FlightDetailRS>"
    "<ItineraryResponseList><ItineraryInfoResponse>"
    "<FlightStatus>FINAL</FlightStatus>"
    f"<ScheduledDepartureDate>{DEPARTURE_DATE}</ScheduledDepartureDate>"
    "</ItineraryInfoResponse></ItineraryResponseList>"
    "</ns3:ACS_FlightDetailRS>"
)

_PASSENGER_LIST_XML = (
    "<GetPassengerListRS><PassengerInfoList><PassengerInfo>"
    "<Name_Details><LastName>STILL</LastName><FirstName>ON</FirstName></Name_Details>"
    "<PNRLocator>MAN001</PNRLocator>"
    "<PassengerType>F</PassengerType>"
    "</PassengerInfo></PassengerInfoList></GetPassengerListRS>"
)

_MLX_XML = (
    "<Trip_ReportsRS><PassengerList>"
    "<Passenger><Name><LastName>NEWER</LastName><FirstName>ANN</FirstName></Name>"
    "<PNRLocator>NEW001</PNRLocator></Passenger>"
    "<Passenger><Name><LastName>NEWER</LastName><FirstName>BOB</FirstName></Name>"
    "<PNRLocator>NEW002</PNRLocator></Passenger>"
    "</PassengerList></Trip_ReportsRS>"
)


def _envelope(inner: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<soap-env:Envelope xmlns:soap-env=\"http://schemas.xmlsoap.org/soap/envelope/\">"
        f"<soap-env:Body>{inner}</soap-env:Body></soap-env:Envelope>"
    )


class _SoapResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text


def _install_sabre_transport(monkeypatch, mlc_result):
    """Serve SOAP from the action and report name the real client sends.

    ``mlc_result`` is called for the ever-booked Trip_ReportsRQ. It either
    returns a response object or raises the transport error under test.
    """

    def post(url, data=None, headers=None, timeout=None):
        action = (headers or {}).get("SOAPAction", "")
        body = data.decode() if isinstance(data, bytes) else (data or "")
        if action == "SessionCreateRQ":
            return _SoapResponse(200, _SESSION_XML)
        if action == "SessionCloseRQ":
            return _SoapResponse(200, _envelope("<SessionCloseRS/>"))
        if action == "ACS_FlightDetailRQ":
            return _SoapResponse(200, _envelope(_FLIGHT_STATUS_XML))
        if action == "GetPassengerListRQ":
            return _SoapResponse(200, _envelope(_PASSENGER_LIST_XML))
        if action == "Trip_SearchRQ":
            # A child element keeps xmltodict from turning the body into None.
            # ReservationsList is omitted so convert_reservations stores an empty list.
            return _SoapResponse(
                200, _envelope("<Trip_SearchRS><EchoToken>placeholder</EchoToken></Trip_SearchRS>"))
        if action == "VerifyFlightDetailsLLSRQ":
            return _SoapResponse(
                200,
                _envelope(
                    "<VerifyFlightDetailsRS>"
                    "<ApplicationResults status=\"Incomplete\"/>"
                    "</VerifyFlightDetailsRS>"
                ),
            )
        if action == "Trip_ReportsRQ":
            if "<ReportName>MLX</ReportName>" in body:
                return _SoapResponse(200, _envelope(_MLX_XML))
            if "<ReportName>MLC</ReportName>" in body:
                return mlc_result()
            raise AssertionError(f"unexpected trip report body: {body[:200]}")
        raise AssertionError(f"unexpected Sabre action {action}")

    monkeypatch.setattr("backend.sabre.client.requests.post", post)


def _reset_database():
    MongoClient(os.environ["MONGODB_URI"]).drop_database("falconeye")
    flights_routes._dashboard_cache.clear()


def _seed_previous_trip_report():
    MongoClient(os.environ["MONGODB_URI"])["falconeye"]["trip_reports"].insert_one({
        "airline": "GF",
        "flightNumber": FLIGHT_NUMBER,
        "origin": ORIGIN,
        "departureDate": DEPARTURE_DATE,
        "fetchedAt": "2000-01-01T00:00:00Z",
        "cancelledPassengers": [{
            "lastName": "OLDER",
            "firstName": "SAM",
            "pnr": OLD_PNR,
        }],
        "cancelledCount": 1,
        "everBookedPassengers": [{
            "lastName": "GHOST",
            "firstName": "PAT",
            "pnr": "GHOST1",
        }],
        "everBookedCount": 1,
    })


def _ingest_payload():
    return {
        "airline": "GF",
        "flightNumber": FLIGHT_NUMBER,
        "origin": ORIGIN,
        "departureDate": DEPARTURE_DATE,
        "departureDateTime": f"{DEPARTURE_DATE}T10:00:00",
        "flightSequenceNumber": 1,
    }


def _assert_board_shows_new_cancellations(client: TestClient):
    dashboard = client.get(
        f"/flights/{FLIGHT_NUMBER}/dashboard",
        params={"origin": ORIGIN, "date": DEPARTURE_DATE},
    )
    assert dashboard.status_code == 200, dashboard.text
    others = dashboard.json()["stateSummary"]["others"]
    assert others["offloadedAvailable"] is True
    assert others["offloaded"] == len(NEW_PNRS)

    flights_routes._dashboard_cache.clear()
    tree = client.get(
        f"/flights/{FLIGHT_NUMBER}/tree",
        params={"origin": ORIGIN, "date": DEPARTURE_DATE},
    )
    assert tree.status_code == 200, tree.text
    cards = {card["id"]: card for card in tree.json()["statusCards"]}
    assert cards["offloaded"]["value"] == len(NEW_PNRS)
    assert cards["offloaded"]["subLabel"] == "MLX report"

    latest = MongoClient(os.environ["MONGODB_URI"])["falconeye"]["trip_reports"].find_one(
        {
            "flightNumber": FLIGHT_NUMBER,
            "origin": ORIGIN,
            "departureDate": DEPARTURE_DATE,
        },
        sort=[("fetchedAt", -1)],
    )
    stored_pnrs = {pax.get("pnr") for pax in latest.get("cancelledPassengers", [])}
    assert stored_pnrs == set(NEW_PNRS)


def _assert_calls_are_separate(ingest_response):
    assert ingest_response.status_code == 200, ingest_response.text
    trip = ingest_response.json()["result"]["apis"]["tripReports"]
    calls = {item["call"]: item for item in trip["calls"]}
    assert calls["MLX"]["status"] == "success"
    assert calls["MLC"]["status"] == "error"
    assert calls["MLC"].get("error")


def _run_partial_ingest(monkeypatch, mlc_result):
    _reset_database()
    _install_sabre_transport(monkeypatch, mlc_result)
    with TestClient(app) as client:
        _seed_previous_trip_report()
        ingest = client.post("/flights/ingest", json=_ingest_payload())
        assert ingest.status_code not in (401, 403)
        raw_mlx = MongoClient(os.environ["MONGODB_URI"])["falconeye"]["sabre_requests"].count_documents(
            {"apiType": "TripReport_MLX", "flight.flightNumber": FLIGHT_NUMBER}
        )
        assert raw_mlx == 1
        _assert_board_shows_new_cancellations(client)
        _assert_calls_are_separate(ingest)


def test_sabre_fault_on_ever_booked_still_publishes_cancelled_snapshot(monkeypatch):
    """MLC returns a non-200 fault after MLX was parsed and archived."""

    def mlc_fault():
        return _SoapResponse(500, "sabre fault: ever-booked report unavailable")

    _run_partial_ingest(monkeypatch, mlc_fault)


def test_timeout_on_ever_booked_still_publishes_cancelled_snapshot(monkeypatch):
    """MLC times out. The client retries that transport error, then it surfaces."""

    def mlc_timeout():
        raise requests.Timeout("ever-booked report timed out")

    monkeypatch.setattr("time.sleep", lambda *args, **kwargs: None)
    _run_partial_ingest(monkeypatch, mlc_timeout)
