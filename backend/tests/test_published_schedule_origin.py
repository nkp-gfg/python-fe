"""Published timetable must follow the sector origin.

A through flight stores one VerifyFlightDetails document whose top-level
times come from the first segment, and may also store a later schedule
document for another origin. The flight list and the flight dashboard
must attach the timetable of the sector being shown.

These tests fail while that join ignores origin.

Not covered here:
- GET /flights/{flight_number}/schedule has no origin argument. It returns
  one stored document, including its segments array, rather than a sector row.
- GET /flights/{flight_number}/tree reads schedules through the same
  originless query, then discards the document, so the tree payload does
  not show a timetable.
"""

import os

os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"

import pytest
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.api.routes import flights as flights_routes
from backend.feeder.converter import convert_flight_status, convert_schedule
from backend.feeder import storage
from backend.sabre.client import SabreClient

DEPARTURE_DATE = "2026-12-01"
AIRLINE = "GF"


def _parse_response(xml, response_key):
    """Run the Sabre SOAP parser the feeder uses, without opening a session."""
    parsed = SabreClient._parse_xml(xml)
    return SabreClient._extract_body(None, parsed, response_key)


def _schedule_xml(segments):
    segment_xml = []
    for seg in segments:
        segment_xml.append(
            f"""
          <FlightSegment DepartureDateTime="{seg["departure"]}" ArrivalDateTime="{seg["arrival"]}" AirMilesFlown="{seg["miles"]}" ElapsedTime="{seg["elapsed"]}">
            <OriginLocation LocationCode="{seg["origin"]}" Terminal="1"/>
            <DestinationLocation LocationCode="{seg["destination"]}" Terminal="1"/>
            <Equipment AirEquipType="{seg["aircraft"]}"/>
            <MarketingAirline Code="{AIRLINE}" FlightNumber="{seg["flight_number"]}"/>
            <Meal Code="{seg["meal"]}"/>
          </FlightSegment>"""
        )
    body = "\n".join(segment_xml)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <stl:VerifyFlightDetailsRS xmlns:stl="http://webservices.sabre.com/sabreXML/2011/10">
      <stl:ApplicationResults status="Complete"/>
      <OriginDestinationOptions>
        <OriginDestinationOption OriginTimeZone="AST" DestinationTimeZone="GST">
          {body}
        </OriginDestinationOption>
      </OriginDestinationOptions>
    </stl:VerifyFlightDetailsRS>
  </soap-env:Body>
</soap-env:Envelope>"""


def _flight_status_xml(origin, destination, flight_number):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <ns3:ACS_FlightDetailRS xmlns:ns3="http://services.sabre.com/ACS/BSO/flightDetail/v3">
      <ItineraryResponseList>
        <ItineraryInfoResponse>
          <Airline>{AIRLINE}</Airline>
          <Flight>{flight_number}</Flight>
          <Origin>{origin}</Origin>
          <DepartureDate>{DEPARTURE_DATE}</DepartureDate>
          <FlightStatus>OPEN</FlightStatus>
          <AircraftType>OPER</AircraftType>
        </ItineraryInfoResponse>
      </ItineraryResponseList>
      <LegInfoList>
        <LegInfo><City>{origin}</City></LegInfo>
        <LegInfo><City>{destination}</City></LegInfo>
      </LegInfoList>
    </ns3:ACS_FlightDetailRS>
  </soap-env:Body>
</soap-env:Envelope>"""


def _store_sector(origin, destination, flight_number):
    raw = _parse_response(
        _flight_status_xml(origin, destination, flight_number),
        "ACS_FlightDetailRS",
    )
    doc = convert_flight_status(
        raw, AIRLINE, flight_number, origin, DEPARTURE_DATE)
    storage.store_flight_status(doc)


def _store_schedule(segments, flight_number, fetched_at):
    raw = _parse_response(_schedule_xml(segments), "VerifyFlightDetailsRS")
    doc = convert_schedule(raw, AIRLINE, flight_number, DEPARTURE_DATE)
    assert doc["success"] is True
    assert doc["segments"], "converter dropped the published segments"
    doc["fetchedAt"] = fetched_at
    storage.store_flight_schedule(doc)
    return doc


def _timetable(segment):
    """Fields the flight list copies into publishedSchedule."""
    return {
        "origin": segment["origin"],
        "destination": segment["destination"],
        "scheduledDeparture": segment["departureDateTime"],
        "scheduledArrival": segment["arrivalDateTime"],
        "aircraftType": segment["aircraftType"],
        "elapsedTime": segment["elapsedTime"],
        "airMilesFlown": segment["airMilesFlown"],
    }


def _segment_for_origin(schedule_doc, origin):
    matches = [seg for seg in schedule_doc["segments"] if seg["origin"] == origin]
    assert len(matches) == 1
    return matches[0]


def _rows_by_origin(client, flight_number):
    response = client.get(
        "/flights",
        params={"date": DEPARTURE_DATE},
    )
    assert response.status_code == 200, response.text
    rows = [
        row for row in response.json()
        if row["flightNumber"] == flight_number and row["airline"] == AIRLINE
    ]
    return {row["origin"]: row for row in rows}


_SCHEDULE_FIELDS = (
    "origin",
    "destination",
    "scheduledDeparture",
    "scheduledArrival",
    "aircraftType",
    "elapsedTime",
    "airMilesFlown",
)


def _dashboard_timetable(client, flight_number, origin):
    flights_routes._dashboard_cache.clear()
    response = client.get(
        f"/flights/{flight_number}/dashboard",
        params={"origin": origin, "date": DEPARTURE_DATE},
    )
    assert response.status_code == 200, response.text
    schedule = response.json()["schedule"]
    assert schedule is not None, f"{origin} dashboard returned no schedule"
    return {field: schedule.get(field) for field in _SCHEDULE_FIELDS}


THROUGH_SEGMENTS = (
    {
        "origin": "BAH",
        "destination": "DXB",
        "departure": "12-01T06:15",
        "arrival": "12-01T08:40",
        "miles": "320",
        "elapsed": "02.25",
        "aircraft": "32N",
        "meal": "B",
        "flight_number": "9091",
    },
    {
        "origin": "DXB",
        "destination": "MCT",
        "departure": "12-01T10:05",
        "arrival": "12-01T11:20",
        "miles": "210",
        "elapsed": "01.15",
        "aircraft": "789",
        "meal": "S",
        "flight_number": "9091",
    },
)

SEPARATE_BAH = (
    {
        "origin": "BAH",
        "destination": "DXB",
        "departure": "12-01T06:15",
        "arrival": "12-01T08:40",
        "miles": "320",
        "elapsed": "02.25",
        "aircraft": "32N",
        "meal": "B",
        "flight_number": "9092",
    },
)

SEPARATE_DXB = (
    {
        "origin": "DXB",
        "destination": "MCT",
        "departure": "12-01T10:05",
        "arrival": "12-01T11:20",
        "miles": "210",
        "elapsed": "01.15",
        "aircraft": "789",
        "meal": "S",
        "flight_number": "9092",
    },
)


@pytest.fixture(scope="module")
def client():
    """One app lifespan so shutdown does not close Mongo for the next test."""
    with TestClient(app) as test_client:
        yield test_client


def _clear_flight(flight_number):
    db = storage.get_db()
    query = {"airline": AIRLINE, "flightNumber": flight_number, "departureDate": DEPARTURE_DATE}
    db["flight_status"].delete_many(query)
    db["flight_schedules"].delete_many(query)
    flights_routes._dashboard_cache.clear()


def test_flight_list_uses_the_segment_that_departs_each_origin(client):
    """One stored timetable covers both sectors. Each row must show its own."""
    flight_number = "9091"
    _clear_flight(flight_number)
    _store_sector("BAH", "DXB", flight_number)
    _store_sector("DXB", "MCT", flight_number)
    stored = _store_schedule(THROUGH_SEGMENTS, flight_number, "2026-12-01T03:00:00Z")

    rows = _rows_by_origin(client, flight_number)

    assert set(rows) == {"BAH", "DXB"}
    bah = _timetable(_segment_for_origin(stored, "BAH"))
    dxb = _timetable(_segment_for_origin(stored, "DXB"))
    assert bah != dxb
    assert rows["BAH"]["publishedSchedule"] == bah
    assert rows["DXB"]["publishedSchedule"] == dxb


def test_flight_list_joins_each_stored_schedule_by_origin(client):
    """Two schedule documents for one flight number must not collapse."""
    flight_number = "9092"
    _clear_flight(flight_number)
    _store_sector("BAH", "DXB", flight_number)
    _store_sector("DXB", "MCT", flight_number)
    bah_doc = _store_schedule(SEPARATE_BAH, flight_number, "2026-12-01T01:00:00Z")
    dxb_doc = _store_schedule(SEPARATE_DXB, flight_number, "2026-12-01T02:00:00Z")

    rows = _rows_by_origin(client, flight_number)

    assert set(rows) == {"BAH", "DXB"}
    assert rows["BAH"]["publishedSchedule"] == _timetable(_segment_for_origin(bah_doc, "BAH"))
    assert rows["DXB"]["publishedSchedule"] == _timetable(_segment_for_origin(dxb_doc, "DXB"))


def test_dashboard_uses_the_segment_that_departs_the_requested_origin(client):
    flight_number = "9091"
    _clear_flight(flight_number)
    stored = _store_schedule(THROUGH_SEGMENTS, flight_number, "2026-12-01T03:00:01Z")
    _store_sector("BAH", "DXB", flight_number)
    _store_sector("DXB", "MCT", flight_number)

    bah = _dashboard_timetable(client, flight_number, "BAH")
    dxb = _dashboard_timetable(client, flight_number, "DXB")

    assert bah == _timetable(_segment_for_origin(stored, "BAH"))
    assert dxb == _timetable(_segment_for_origin(stored, "DXB"))
    assert bah != dxb


def test_dashboard_joins_each_stored_schedule_by_origin(client):
    flight_number = "9092"
    _clear_flight(flight_number)
    bah_doc = _store_schedule(SEPARATE_BAH, flight_number, "2026-12-01T01:00:01Z")
    dxb_doc = _store_schedule(SEPARATE_DXB, flight_number, "2026-12-01T02:00:01Z")
    _store_sector("BAH", "DXB", flight_number)
    _store_sector("DXB", "MCT", flight_number)

    bah = _dashboard_timetable(client, flight_number, "BAH")
    dxb = _dashboard_timetable(client, flight_number, "DXB")

    assert bah == _timetable(_segment_for_origin(bah_doc, "BAH"))
    assert dxb == _timetable(_segment_for_origin(dxb_doc, "DXB"))


def test_single_sector_list_keeps_its_own_timetable(client):
    flight_number = "9093"
    segment = (
        {
            "origin": "BAH",
            "destination": "LHR",
            "departure": "12-01T02:00",
            "arrival": "12-01T08:30",
            "miles": "3200",
            "elapsed": "07.30",
            "aircraft": "359",
            "meal": "M",
            "flight_number": flight_number,
        },
    )
    _clear_flight(flight_number)
    _store_sector("BAH", "LHR", flight_number)
    stored = _store_schedule(segment, flight_number, "2026-12-01T04:00:00Z")

    rows = _rows_by_origin(client, flight_number)

    assert set(rows) == {"BAH"}
    assert rows["BAH"]["publishedSchedule"] == _timetable(_segment_for_origin(stored, "BAH"))
