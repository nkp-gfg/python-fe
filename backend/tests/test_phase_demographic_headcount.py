"""Phase-journey demographics must match the manifest.

Lap infants travel on an adult's record (passenger-list edit code INF). They are
not extra manifest rows. Passengers who are not children and have no document
gender still occupy a seat. The phase summary must count those passengers, and
the Demographics chart must stack male, female, child, and unknown-gender
passengers into one bar whose height is the manifest. Lap infants are a
separate series and are not added into that stack.

These tests fail while that bug is present.

Not covered here, because they do not draw this stacked headcount bar:
- the phase detail list and snapshot chips, which print the same four counts
  as separate numbers (frontend/components/dashboard/phase-journey.tsx,
  frontend/components/dashboard/phase-snapshot-cards.tsx)
- the compare-page cabin badges fed by the same analyzer
  (frontend/app/compare/page.tsx)
- the flight-workbench pax-mix tile, which already shows unknown gender as a
  residual and does not stack lap infants into the passenger total
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from copy import deepcopy

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from backend.api.routes import flights as flights_route
from backend.feeder.converter import (
    convert_flight_status,
    convert_passenger_list,
    convert_reservations,
)
from backend.sabre.client import SabreClient

FLIGHT = "2057"
AIRLINE = "GF"
ORIGIN = "BAH"
DATE = "2026-11-29"

# Manifest rows are the passenger-list records. The lap infant on HALE is not
# a row. MINOR is a child whose document says M and must not also be counted
# as male. NYX is a child with no document gender and is still a child.
# BLANK has a reservation and no DOCS gender. CREW is on the manifest and has
# no reservation row, so no document gender either.
EXPECTED = {
    "totalPassengers": 6,
    "totalMale": 1,
    "totalFemale": 1,
    "totalChildren": 2,
    "totalUnknown": 2,
    "totalInfants": 1,
    "totalSouls": 7,
}


def _extract_body(xml_text: str, response_key: str):
    """Parse SOAP the same way SabreClient.get_* does, without calling Sabre."""
    parsed = SabreClient._parse_xml(xml_text)
    client = object.__new__(SabreClient)
    return SabreClient._extract_body(client, parsed, response_key)


def _envelope(body_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap-env:Body>{body_xml}</soap-env:Body>"
        "</soap-env:Envelope>"
    )


def _passenger_xml(
    last_name: str,
    first_name: str,
    pnr: str,
    *,
    cabin: str,
    passenger_type: str,
    revenue: bool,
    edit_codes: list[str],
) -> str:
    indicators = "<Indicators><Indicator>Revenue</Indicator></Indicators>" if revenue else "<Indicators/>"
    edits = ""
    if edit_codes:
        codes = "".join(f"<ns2:EditCode>{code}</ns2:EditCode>" for code in edit_codes)
        edits = f"<EditCodeList>{codes}</EditCodeList>"
    return f"""
        <PassengerInfo>
          <Name_Details>
            <LastName>{last_name}</LastName>
            <FirstName>{first_name}</FirstName>
          </Name_Details>
          <PNRLocator nameAssociationID="1">{pnr}</PNRLocator>
          <PassengerID>{pnr}</PassengerID>
          <BookingClass>Y</BookingClass>
          <Cabin>{cabin}</Cabin>
          <PassengerType>{passenger_type}</PassengerType>
          {indicators}
          {edits}
        </PassengerInfo>
    """


def _reservation_xml(pnr: str, last_name: str, first_name: str, gender: str | None) -> str:
    if gender:
        docs = f"""
          <stl19:SpecialRequests>
            <stl19:APISRequest>
              <stl19:DOCSEntry>
                <stl19:Gender>{gender}</stl19:Gender>
              </stl19:DOCSEntry>
            </stl19:APISRequest>
          </stl19:SpecialRequests>
        """
    else:
        docs = ""
    return f"""
      <Reservation Locator="{pnr}">
        <stl19:GetReservationRS>
          <stl19:Reservation>
            <stl19:PassengerReservation>
              <stl19:Passengers>
                <stl19:Passenger>
                  <stl19:LastName>{last_name}</stl19:LastName>
                  <stl19:FirstName>{first_name}</stl19:FirstName>
                  {docs}
                </stl19:Passenger>
              </stl19:Passengers>
            </stl19:PassengerReservation>
          </stl19:Reservation>
        </stl19:GetReservationRS>
      </Reservation>
    """


def load_manifest():
    """Convert a Sabre passenger list and the reservations that carry document gender."""
    passengers = "\n".join([
        _passenger_xml("HALE", "ADEN", "ABC111", cabin="Y", passenger_type="F", revenue=True, edit_codes=["INF"]),
        _passenger_xml("QUINN", "RIVER", "DEF222", cabin="Y", passenger_type="F", revenue=True, edit_codes=[]),
        _passenger_xml("MINOR", "CASE", "GHI333", cabin="Y", passenger_type="F", revenue=True, edit_codes=["CHD"]),
        _passenger_xml("NYX", "PAX", "JKL444", cabin="Y", passenger_type="F", revenue=True, edit_codes=["CHD"]),
        _passenger_xml("BLANK", "NOMAD", "MNO555", cabin="J", passenger_type="F", revenue=True, edit_codes=[]),
        _passenger_xml("CREW", "EXTRA", "PQR666", cabin="Y", passenger_type="E", revenue=False, edit_codes=[]),
    ])
    passenger_list_xml = _envelope(f"""
      <GetPassengerListRS>
        <ItineraryInfo>
          <Itinerary>
            <Airline>{AIRLINE}</Airline>
            <Flight>{FLIGHT}</Flight>
            <DepartureDate>{DATE}</DepartureDate>
            <Origin>{ORIGIN}</Origin>
          </Itinerary>
        </ItineraryInfo>
        <PassengerInfoList>
          {passengers}
        </PassengerInfoList>
      </GetPassengerListRS>
    """)
    reservations_xml = _envelope(f"""
      <Trip_SearchRS>
        <ReservationsList NumberResults="5">
          <Reservations>
            {_reservation_xml("ABC111", "HALE", "ADEN", "M")}
            {_reservation_xml("DEF222", "QUINN", "RIVER", "F")}
            {_reservation_xml("GHI333", "MINOR", "CASE", "M")}
            {_reservation_xml("JKL444", "NYX", "PAX", None)}
            {_reservation_xml("MNO555", "BLANK", "NOMAD", None)}
          </Reservations>
        </ReservationsList>
      </Trip_SearchRS>
    """)
    flight_status_xml = _envelope("""
      <ACS_FlightDetailRS>
        <ItineraryResponseList>
          <ItineraryInfoResponse>
            <FlightStatus>OPENCI</FlightStatus>
            <DepartureGate>A1</DepartureGate>
          </ItineraryInfoResponse>
        </ItineraryResponseList>
      </ACS_FlightDetailRS>
    """)

    passenger_list = convert_passenger_list(
        _extract_body(passenger_list_xml, "GetPassengerListRS"),
        AIRLINE, FLIGHT, DATE, ORIGIN,
    )
    reservations = convert_reservations(
        _extract_body(reservations_xml, "Trip_SearchRS"),
        AIRLINE, FLIGHT, ORIGIN, DATE,
    )
    flight_status = convert_flight_status(
        _extract_body(flight_status_xml, "ACS_FlightDetailRS"),
        AIRLINE, FLIGHT, ORIGIN, DATE,
    )
    return passenger_list, reservations, flight_status


def _matches(doc, query):
    for key, expected in query.items():
        if doc.get(key) != expected:
            return False
    return True


class _Cursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        self._docs.sort(key=lambda doc: doc.get(key) or 0, reverse=direction < 0)
        return self

    def __iter__(self):
        return iter(self._docs)


class _Collection:
    def __init__(self, docs):
        self._docs = docs

    def find(self, query, projection=None, sort=None):
        return _Cursor(doc for doc in self._docs if _matches(doc, query))

    def find_one(self, query, projection=None, sort=None):
        matched = [doc for doc in self._docs if _matches(doc, query)]
        if sort:
            key, direction = sort[0]
            matched.sort(key=lambda doc: doc.get(key) or "", reverse=direction < 0)
        return matched[0] if matched else None


class _Db:
    def __init__(self, collections):
        self._collections = collections

    def __getitem__(self, name):
        return self._collections.setdefault(name, _Collection([]))


def _journey(collections):
    db = _Db(collections)
    original = flights_route.get_db
    flights_route.get_db = lambda: db
    try:
        return flights_route.get_phase_journey(FLIGHT, origin=ORIGIN, date=DATE)
    finally:
        flights_route.get_db = original


def assert_manifest_partition(summary):
    unknown = summary.get("totalUnknown")
    actual = {
        "totalPassengers": summary.get("totalPassengers"),
        "totalMale": summary.get("totalMale"),
        "totalFemale": summary.get("totalFemale"),
        "totalChildren": summary.get("totalChildren"),
        "totalUnknown": unknown,
        "totalInfants": summary.get("totalInfants"),
        "totalSouls": summary.get("totalSouls"),
    }
    assert actual == EXPECTED, (
        "phase summary must partition the manifest into male, female, child, "
        "and unknown-gender passengers, and count lap infants separately. "
        f"expected {EXPECTED}, got {actual}"
    )
    passenger_total = (
        summary["totalMale"] + summary["totalFemale"]
        + summary["totalChildren"] + summary["totalUnknown"]
    )
    assert passenger_total == summary["totalPassengers"]
    assert summary["totalSouls"] == summary["totalPassengers"] + summary["totalInfants"]


def snapshot_journey():
    passenger_list, reservations, flight_status = load_manifest()
    assert passenger_list["totalPassengers"] == EXPECTED["totalPassengers"]
    assert passenger_list["infantCount"] == EXPECTED["totalInfants"]
    assert sum(1 for pax in passenger_list["passengers"] if pax["hasInfant"]) == 1
    assert sum(1 for pax in passenger_list["passengers"] if pax["isChild"]) == 2

    return _journey({
        "snapshots": _Collection([
            {
                "flightNumber": FLIGHT,
                "origin": ORIGIN,
                "departureDate": DATE,
                "snapshotType": "flight_status",
                "sequenceNumber": 1,
                "capturedAt": "2026-11-29T08:00:00Z",
                "data": deepcopy(flight_status),
            },
            {
                "flightNumber": FLIGHT,
                "origin": ORIGIN,
                "departureDate": DATE,
                "snapshotType": "passenger_list",
                "sequenceNumber": 1,
                "capturedAt": "2026-11-29T08:05:00Z",
                "data": deepcopy(passenger_list),
            },
        ]),
        "reservations": _Collection([deepcopy(reservations)]),
    })


def test_snapshot_phase_summary_partitions_manifest():
    journey = snapshot_journey()
    assert len(journey["phases"]) == 1
    phase = journey["phases"][0]
    assert phase["phase"] == "CHECK_IN"
    assert_manifest_partition(phase["summary"])
    assert phase["passengerSummary"]["totalPassengers"] == EXPECTED["totalPassengers"]
    assert phase["passengerSummary"]["totalSouls"] == EXPECTED["totalSouls"]


def test_current_list_fallback_partitions_manifest():
    passenger_list, reservations, flight_status = load_manifest()
    journey = _journey({
        "snapshots": _Collection([]),
        "passenger_list": _Collection([deepcopy(passenger_list)]),
        "flight_status": _Collection([deepcopy(flight_status)]),
        "reservations": _Collection([deepcopy(reservations)]),
    })
    assert len(journey["phases"]) == 1
    assert journey["phases"][0]["phase"] == "CHECK_IN"
    assert_manifest_partition(journey["phases"][0]["summary"])


def test_demographics_chart_does_not_stack_lap_infants_into_the_manifest(tmp_path):
    journey = snapshot_journey()
    payload = {
        "phases": journey["phases"],
        "transitions": journey["transitions"],
        "expected": [
            {
                "label": phase["label"],
                "totalPassengers": EXPECTED["totalPassengers"],
                "male": EXPECTED["totalMale"],
                "female": EXPECTED["totalFemale"],
                "children": EXPECTED["totalChildren"],
                "unknown": EXPECTED["totalUnknown"],
                "infants": EXPECTED["totalInfants"],
            }
            for phase in journey["phases"]
        ],
    }
    payload_path = tmp_path / "phase-journey.json"
    payload_path.write_text(json.dumps(payload))
    script = os.path.join(
        os.path.dirname(__file__), "..", "..", "frontend", "tests",
        "phase-demographic-headcount.test.mjs",
    )
    completed = subprocess.run(
        ["node", os.path.abspath(script), str(payload_path)],
        check=False,
        text=True,
        capture_output=True,
    )
    assert completed.returncode == 0, (
        "demographics chart did not keep lap infants out of the passenger stack\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
