"""Cabin setup totals from ACS_FlightDetailRS must survive ingest onto the board.

Sabre sends Setups on each PassengerCounts block. These tests parse that
response with the SOAP client, run the synchronous ingest pipeline, and read
the flight list, flight status, status history, dashboard, and as-of snapshot
the board uses. They fail while conversion omits the total.
"""

import asyncio
import re
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import mongomock
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.api.routes import flights as flights_routes
from backend.api.routes.flights import _dashboard_cache
from backend.api.routes.ingestion import SabreIngestRequest, ingest_flight
from backend.feeder import storage
from backend.feeder.runner import SabreError
from backend.sabre.client import SabreClient

SAMPLE_XML = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "sample_xmlfiles"
    / "ACS_FlightDetailRS_GF2057_BOM_2026-03-19.xml"
)

_TOKEN_RE = re.compile(
    r"(<wsse:BinarySecurityToken\b[^>]*>)[\s\S]*?(</wsse:BinarySecurityToken>)"
)
_SETUPS_RE = re.compile(r"<Setups>\d+</Setups>")


def _redact_sample(xml: str) -> str:
    """Drop the captured session token before the response is parsed or stored."""
    redacted, count = _TOKEN_RE.subn(r"\1placeholder\2", xml, count=1)
    assert count == 1
    return redacted


def _replace_setups(xml: str, values: list[int]) -> str:
    iterator = iter(values)

    def _replace(_match: re.Match) -> str:
        return f"<Setups>{next(iterator)}</Setups>"

    updated, count = _SETUPS_RE.subn(_replace, xml)
    assert count == len(values)
    return updated


def _parse_flight_detail(xml: str) -> dict:
    """Run the same parse and body extract get_flight_status uses after HTTP."""
    parsed = SabreClient._parse_xml(xml)
    return SabreClient._extract_body(object(), parsed, "ns3:ACS_FlightDetailRS")


def _expected_setups(body: dict) -> dict[str, int]:
    counts = body.get("PassengerCounts")
    if isinstance(counts, dict):
        counts = [counts]
    expected = {}
    for cabin in counts or []:
        code = cabin.get("@classOfService", "?")
        if "Setups" in cabin:
            expected[code] = int(cabin["Setups"])
        else:
            expected[code] = 0
    return expected


def _assert_setups(passenger_counts, expected: dict[str, int]) -> None:
    assert isinstance(passenger_counts, dict)
    for cabin, setups in expected.items():
        assert cabin in passenger_counts, cabin
        block = passenger_counts[cabin]
        assert "setups" in block, (cabin, sorted(block))
        assert block["setups"] == setups
        assert type(block["setups"]) is int


class _FlightStatusResponse:
    """Stand-in for the Sabre session. Flight detail is the parsed product path.

    Later Sabre calls are outside this finding and raise SabreError, which the
    feeder already records per API without discarding the stored flight status.
    """

    def __init__(self, body: dict, xml_text: str):
        self._body = body
        self._xml = xml_text

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get_flight_status(self, airline, flight_number, origin, departure_date=None):
        return self._body, self._xml, {
            "requestXml": "<ACS_FlightDetailRQ>placeholder</ACS_FlightDetailRQ>",
            "httpStatus": 200,
            "durationMs": 1,
            "sessionToken": "placeholder",
            "conversationId": "placeholder",
        }

    def get_passenger_list(self, *args, **kwargs):
        raise SabreError("passenger list is not part of this flight-status check")

    def get_reservations(self, *args, **kwargs):
        raise SabreError("reservations are not part of this flight-status check")

    def get_trip_report(self, *args, **kwargs):
        raise SabreError("trip report is not part of this flight-status check")

    def verify_flight_details(self, *args, **kwargs):
        raise SabreError("schedule is not part of this flight-status check")


def _client_type(body: dict, xml_text: str):
    class _Client(_FlightStatusResponse):
        def __init__(self):
            super().__init__(body, xml_text)

    return _Client


def _ingest(body: dict, xml_text: str, flight_number: str, origin: str, departure: str) -> None:
    request = SabreIngestRequest(
        airline="GF",
        flightNumber=flight_number,
        origin=origin,
        departureDate=date.fromisoformat(departure),
        departureDateTime=datetime.fromisoformat(f"{departure}T17:40:00"),
        flightSequenceNumber=1,
    )
    with patch("backend.feeder.runner.SabreClient", _client_type(body, xml_text)):
        try:
            asyncio.run(ingest_flight(request))
        except HTTPException:
            # Passenger list, reservations, trip report, and schedule are not
            # supplied here. Ingest still persists flight status before that.
            pass


def _board_payloads(flight_number: str, origin: str, departure: str) -> dict:
    """Read the flight through the HTTP routes the board calls."""
    _dashboard_cache.clear()
    app = FastAPI()
    app.include_router(flights_routes.router)
    client = TestClient(app)
    params = {"origin": origin, "date": departure}

    listed = client.get("/flights", params={"date": departure})
    status = client.get(f"/flights/{flight_number}/status", params=params)
    history = client.get(f"/flights/{flight_number}/status/history", params=params)
    dashboard = client.get(f"/flights/{flight_number}/dashboard", params=params)
    as_of = client.get(
        f"/flights/{flight_number}/status",
        params={**params, "snapshot_sequence": 1},
    )
    assert listed.status_code == 200, listed.text
    assert status.status_code == 200, status.text
    assert history.status_code == 200, history.text
    assert dashboard.status_code == 200, dashboard.text
    assert as_of.status_code == 200, as_of.text

    match = [
        item for item in listed.json()
        if item["flightNumber"] == flight_number and item["origin"] == origin
    ]
    assert len(match) == 1
    history_rows = history.json()
    assert len(history_rows) >= 1
    return {
        "list": match[0]["passengerCounts"],
        "status": status.json()["passengerCounts"],
        "history": history_rows[0]["passengerCounts"],
        "dashboard": dashboard.json()["flightStatus"]["passengerCounts"],
        "snapshot": as_of.json()["passengerCounts"],
    }


@pytest.fixture
def memory_db():
    client = mongomock.MongoClient()
    db = client["falconeye"]
    storage.init_db(db)
    _dashboard_cache.clear()
    with patch("backend.api.routes.flights.get_db", return_value=db):
        yield db
    storage._db = None
    storage._client = None
    storage._owns_connection = False
    _dashboard_cache.clear()


def test_gf2057_setups_are_on_every_board_payload(memory_db):
    """Committed GF2057 flight detail, with distinct non-zero cabin setups."""
    xml = _replace_setups(_redact_sample(SAMPLE_XML.read_text(encoding="utf-8")), [17, 4])
    body = _parse_flight_detail(xml)
    expected = _expected_setups(body)
    assert expected == {"Y": 17, "J": 4}

    _ingest(body, xml, "2057", "BOM", "2026-03-19")

    stored = memory_db["flight_status"].find_one(
        {"flightNumber": "2057", "origin": "BOM"}
    )
    assert stored is not None
    surfaces = _board_payloads("2057", "BOM", "2026-03-19")
    surfaces["stored"] = stored["passengerCounts"]
    for name, counts in surfaces.items():
        _assert_setups(counts, expected)
        assert counts["Y"]["meals"] == 57, name
        assert counts["J"]["meals"] == 2, name


def test_single_cabin_setups_are_on_the_status_payload(memory_db):
    """xmltodict leaves one PassengerCounts element as a dict, not a list."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <ns3:ACS_FlightDetailRS xmlns:ns3="http://services.sabre.com/ACS/BSO/flightDetail/v3">
      <ItineraryResponseList>
        <ItineraryInfoResponse>
          <Airline>GF</Airline>
          <Flight>2058</Flight>
          <Origin>BAH</Origin>
          <ScheduledDepartureDate>2026-04-02</ScheduledDepartureDate>
          <FlightStatus>OPENCI</FlightStatus>
        </ItineraryInfoResponse>
      </ItineraryResponseList>
      <PassengerCounts classOfService="Y">
        <Booked>10</Booked>
        <Meals>11</Meals>
        <Setups>9</Setups>
        <TotalOnBoard>8</TotalOnBoard>
      </PassengerCounts>
    </ns3:ACS_FlightDetailRS>
  </soap-env:Body>
</soap-env:Envelope>
"""
    body = _parse_flight_detail(xml)
    assert isinstance(body["PassengerCounts"], dict)
    expected = _expected_setups(body)
    assert expected == {"Y": 9}

    _ingest(body, xml, "2058", "BAH", "2026-04-02")
    payloads = _board_payloads("2058", "BAH", "2026-04-02")
    for counts in payloads.values():
        _assert_setups(counts, expected)
        assert counts["Y"]["meals"] == 11
        assert counts["Y"]["booked"] == 10
        assert counts["Y"]["onBoard"] == 8


def test_omitted_setups_element_is_zero_on_the_board(memory_db):
    """Setups is optional in the flight-detail schema. A missing element is zero."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <ns3:ACS_FlightDetailRS xmlns:ns3="http://services.sabre.com/ACS/BSO/flightDetail/v3">
      <ItineraryResponseList>
        <ItineraryInfoResponse>
          <Airline>GF</Airline>
          <Flight>2059</Flight>
          <Origin>BAH</Origin>
          <ScheduledDepartureDate>2026-04-03</ScheduledDepartureDate>
          <FlightStatus>OPENCI</FlightStatus>
        </ItineraryInfoResponse>
      </ItineraryResponseList>
      <PassengerCounts classOfService="J">
        <Booked>2</Booked>
        <Meals>2</Meals>
        <TotalOnBoard>1</TotalOnBoard>
      </PassengerCounts>
      <PassengerCounts classOfService="Y">
        <Booked>20</Booked>
        <Meals>21</Meals>
        <Setups>6</Setups>
        <TotalOnBoard>15</TotalOnBoard>
      </PassengerCounts>
    </ns3:ACS_FlightDetailRS>
  </soap-env:Body>
</soap-env:Envelope>
"""
    body = _parse_flight_detail(xml)
    assert "Setups" not in body["PassengerCounts"][0]
    assert body["PassengerCounts"][1]["Setups"] == "6"
    expected = _expected_setups(body)
    assert expected == {"J": 0, "Y": 6}

    _ingest(body, xml, "2059", "BAH", "2026-04-03")
    for counts in _board_payloads("2059", "BAH", "2026-04-03").values():
        _assert_setups(counts, expected)
        assert counts["J"]["meals"] == 2
        assert counts["Y"]["meals"] == 21
