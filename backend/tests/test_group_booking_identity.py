"""Group bookings must stay separated by record locator and group code.

Sabre's GetPassengerListRS documents GroupCode as the code assigned to a
group of passengers in one PNR (see GetPassengerListRQRS_v4.xsd). These
tests feed a schema-shaped passenger list through the SOAP parse, the
passenger-list converter, the dashboard payload, and the group-booking
routes. They fail while those paths still treat the group code as a
flight-wide key or copy the first passenger's cabin and booking class
onto the whole group.
"""

import copy
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes.flights import _build_dashboard_payload
from backend.api.routes.passengers import router as passengers_router
from backend.feeder.converter import convert_passenger_list
from backend.sabre.client import SabreClient


AIRLINE = "GF"
FLIGHT = "2274"
ORIGIN = "BAH"
DATE = "2026-11-29"


def _passenger_xml(
    *,
    last_name,
    first_name,
    pnr,
    passenger_id,
    line_number,
    cabin,
    booking_class,
    seat,
    checked_in=False,
    boarded=False,
    group_code=None,
):
    group = f"<GroupCode>{group_code}</GroupCode>" if group_code else ""
    return f"""
        <PassengerInfo>
          <Name_Details>
            <LastName>{last_name}</LastName>
            <FirstName>{first_name}</FirstName>
          </Name_Details>
          <PNRLocator nameAssociationID="{line_number}">{pnr}</PNRLocator>
          <PassengerID>{passenger_id}</PassengerID>
          <LineNumber>{line_number}</LineNumber>
          {group}
          <BookingClass>{booking_class}</BookingClass>
          <Cabin>{cabin}</Cabin>
          <Seat>{seat}</Seat>
          <Destination>BAH</Destination>
          <BoardingPassFlag>false</BoardingPassFlag>
          <PassengerType>F</PassengerType>
          <BagCount>0</BagCount>
          <Indicators><Indicator>Revenue</Indicator></Indicators>
          <CheckIn_Info>
            <CheckInStatus>{"true" if checked_in else "false"}</CheckInStatus>
          </CheckIn_Info>
          <Boarding_Info>
            <BoardStatus>{"true" if boarded else "false"}</BoardStatus>
          </Boarding_Info>
        </PassengerInfo>
    """


def _soap(passengers_xml):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <GetPassengerListRS version="4.0.0">
      <ItineraryInfo>
        <Itinerary>
          <Airline>{AIRLINE}</Airline>
          <Flight>{FLIGHT}</Flight>
          <DepartureDate>{DATE}</DepartureDate>
          <Origin>{ORIGIN}</Origin>
          <Destination>LHR</Destination>
        </Itinerary>
      </ItineraryInfo>
      <PassengerInfoList>
        {passengers_xml}
      </PassengerInfoList>
    </GetPassengerListRS>
  </soap-env:Body>
</soap-env:Envelope>
"""


def _parse_body(xml_text):
    """Run the product's SOAP parser and body extractor. No network call."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(None, parsed, "GetPassengerListRS")


def _convert(xml_text):
    body = _parse_body(xml_text)
    return body, convert_passenger_list(body, AIRLINE, FLIGHT, DATE, ORIGIN)


def _shared_code_xml():
    """Two bookings reuse one group code. A third passenger is not in a group."""
    return _soap(
        _passenger_xml(
            last_name="ALFA",
            first_name="ANNA",
            pnr="AAAAAA",
            passenger_id="P001",
            line_number=1,
            cabin="J",
            booking_class="D",
            seat="1A",
            group_code="ZZ",
        )
        + _passenger_xml(
            last_name="BRAVO",
            first_name="BEN",
            pnr="BBBBBB",
            passenger_id="P002",
            line_number=2,
            cabin="Y",
            booking_class="M",
            seat="20A",
            checked_in=True,
            boarded=True,
            group_code="ZZ",
        )
        + _passenger_xml(
            last_name="BRAVO",
            first_name="BETH",
            pnr="BBBBBB",
            passenger_id="P003",
            line_number=3,
            cabin="Y",
            booking_class="M",
            seat="20B",
            group_code="ZZ",
        )
        + _passenger_xml(
            last_name="SOLO",
            first_name="SAM",
            pnr="CCCCCC",
            passenger_id="P004",
            line_number=4,
            cabin="Y",
            booking_class="Y",
            seat="30A",
        )
    )


def _mixed_cabin_xml():
    """One booking, one group code, two cabins and two booking classes."""
    return _soap(
        _passenger_xml(
            last_name="MIXED",
            first_name="MAYA",
            pnr="DDDDDD",
            passenger_id="P101",
            line_number=1,
            cabin="J",
            booking_class="C",
            seat="2A",
            group_code="MM",
        )
        + _passenger_xml(
            last_name="MIXED",
            first_name="MILES",
            pnr="DDDDDD",
            passenger_id="P102",
            line_number=2,
            cabin="Y",
            booking_class="Y",
            seat="21C",
            checked_in=True,
            group_code="MM",
        )
    )


def _grouped_passengers(passengers):
    return [p for p in passengers if p.get("groupCode")]


def assert_converter_groups(doc):
    grouped = _grouped_passengers(doc["passengers"])
    expected = {(p["pnr"], p["groupCode"]) for p in grouped}
    seen = set()
    for group in doc["groupBookings"]:
        key = (group["pnr"], group["groupCode"])
        assert key in expected
        assert key not in seen
        seen.add(key)
        party = [p for p in grouped if (p["pnr"], p["groupCode"]) == key]
        assert group["totalMembers"] == len(party)
        assert group["checkedIn"] == sum(1 for p in party if p["isCheckedIn"])
        assert group["boarded"] == sum(1 for p in party if p["isBoarded"])
        cabins = {p["cabin"] for p in party}
        classes = {p["bookingClass"] for p in party}
        # A single cabin or class on the group is the label for every member.
        if group.get("cabin"):
            assert cabins == {group["cabin"]}
        if group.get("bookingClass"):
            assert classes == {group["bookingClass"]}
    assert seen == expected


def assert_served_groups(summary, passengers):
    grouped = _grouped_passengers(passengers)
    expected = {(p["pnr"], p["groupCode"]) for p in grouped}
    groups = summary["groups"]
    assert summary["totalGroups"] == len(expected)
    assert summary["totalGroupPassengers"] == len(grouped)
    seen = set()
    for group in groups:
        key = (group["pnr"], group["groupCode"])
        assert key in expected
        assert key not in seen
        seen.add(key)
        party = [p for p in grouped if (p["pnr"], p["groupCode"]) == key]
        members = group["members"]
        assert group["totalMembers"] == len(party) == len(members)
        assert group["checkedIn"] == sum(1 for p in party if p["isCheckedIn"])
        assert group["boarded"] == sum(1 for p in party if p["isBoarded"])
        assert {m["passengerId"] for m in members} == {p["passengerId"] for p in party}
        for member in members:
            source = next(p for p in party if p["passengerId"] == member["passengerId"])
            assert member["pnr"] == source["pnr"] == group["pnr"]
            assert member["cabin"] == source["cabin"]
            assert member["bookingClass"] == source["bookingClass"]
            assert member["isCheckedIn"] == source["isCheckedIn"]
            assert member["isBoarded"] == source["isBoarded"]
        if group.get("cabin"):
            assert {m["cabin"] for m in members} == {group["cabin"]}
        if group.get("bookingClass"):
            assert {m["bookingClass"] for m in members} == {group["bookingClass"]}
    assert seen == expected


def _dashboard_summary(doc):
    payload = _build_dashboard_payload(
        None, copy.deepcopy(doc), ORIGIN, DATE, {},
    )
    summary = payload["groupBookingSummary"]
    assert summary is not None
    return summary


class _Collection:
    def __init__(self, doc):
        self._doc = doc

    def find_one(self, query, sort=None, projection=None):
        return self._doc


class _Database:
    def __init__(self, collections):
        self._collections = collections

    def __getitem__(self, name):
        return _Collection(self._collections.get(name))


_app = FastAPI()
_app.include_router(passengers_router)
_client = TestClient(_app)


@pytest.fixture
def passenger_db(monkeypatch):
    holder = {}

    def _get_db():
        return _Database(holder)

    monkeypatch.setattr("backend.api.routes.passengers.get_db", _get_db)
    return holder


def test_parse_keeps_each_booking_on_its_passenger():
    """The SOAP body that ingestion converts still has one PNR per passenger."""
    body, doc = _convert(_shared_code_xml())
    parsed_rows = body["PassengerInfoList"]["PassengerInfo"]
    locators = []
    for row in parsed_rows:
        locator = row["PNRLocator"]
        locators.append(locator["#text"] if isinstance(locator, dict) else locator)
    assert locators == ["AAAAAA", "BBBBBB", "BBBBBB", "CCCCCC"]
    assert [row.get("GroupCode", "") for row in parsed_rows] == ["ZZ", "ZZ", "ZZ", ""]
    by_id = {p["passengerId"]: p for p in doc["passengers"]}
    assert by_id["P001"]["pnr"] == "AAAAAA"
    assert by_id["P001"]["cabin"] == "J"
    assert by_id["P001"]["bookingClass"] == "D"
    assert by_id["P002"]["pnr"] == "BBBBBB"
    assert by_id["P002"]["isCheckedIn"] is True
    assert by_id["P002"]["isBoarded"] is True
    assert by_id["P003"]["isCheckedIn"] is False
    assert by_id["P004"]["groupCode"] == ""


def test_converter_keeps_bookings_that_share_a_group_code_apart():
    _, doc = _convert(_shared_code_xml())
    assert_converter_groups(doc)
    by_pnr = {g["pnr"]: g for g in doc["groupBookings"]}
    assert by_pnr["AAAAAA"]["totalMembers"] == 1
    assert by_pnr["AAAAAA"]["checkedIn"] == 0
    assert by_pnr["AAAAAA"]["boarded"] == 0
    assert by_pnr["BBBBBB"]["totalMembers"] == 2
    assert by_pnr["BBBBBB"]["checkedIn"] == 1
    assert by_pnr["BBBBBB"]["boarded"] == 1


def test_converter_does_not_label_a_mixed_cabin_group_from_the_first_passenger():
    _, doc = _convert(_mixed_cabin_xml())
    assert_converter_groups(doc)
    group = doc["groupBookings"][0]
    assert group["pnr"] == "DDDDDD"
    assert group["groupCode"] == "MM"
    assert group["totalMembers"] == 2
    assert group["checkedIn"] == 1
    assert group["boarded"] == 0


def test_dashboard_attaches_members_to_their_own_booking():
    _, doc = _convert(_shared_code_xml())
    summary = _dashboard_summary(doc)
    assert_served_groups(summary, doc["passengers"])


def test_dashboard_fallback_does_not_merge_shared_group_codes():
    """Older passenger-list documents have no stored groupBookings array."""
    _, doc = _convert(_shared_code_xml())
    doc = copy.deepcopy(doc)
    doc["groupBookings"] = []
    summary = _dashboard_summary(doc)
    assert_served_groups(summary, doc["passengers"])


def test_dashboard_does_not_label_mixed_cabins_as_the_first_cabin():
    _, doc = _convert(_mixed_cabin_xml())
    summary = _dashboard_summary(doc)
    assert_served_groups(summary, doc["passengers"])
    group = summary["groups"][0]
    member_cabins = {m["cabin"] for m in group["members"]}
    assert member_cabins == {"J", "Y"}
    assert group.get("cabin") in (None, "")


def test_groups_route_splits_bookings_that_share_a_code(passenger_db):
    _, doc = _convert(_shared_code_xml())
    passenger_db["passenger_list"] = copy.deepcopy(doc)
    response = _client.get(
        f"/flights/{FLIGHT}/passengers/groups",
        params={"origin": ORIGIN, "date": DATE},
    )
    assert response.status_code == 200
    assert_served_groups(response.json(), doc["passengers"])


def test_groups_route_raw_fallback_splits_bookings_that_share_a_code(passenger_db):
    """Documents ingested before groupCode was stored still carry it on _raw."""
    body, doc = _convert(_shared_code_xml())
    stored = copy.deepcopy(doc)
    for passenger in stored["passengers"]:
        passenger["groupCode"] = ""
        passenger["isGroup"] = False
    stored["groupBookings"] = []
    stored["_raw"] = body
    passenger_db["passenger_list"] = stored
    response = _client.get(
        f"/flights/{FLIGHT}/passengers/groups",
        params={"origin": ORIGIN, "date": DATE},
    )
    assert response.status_code == 200
    assert_served_groups(response.json(), doc["passengers"])


def test_passenger_list_route_returns_one_record_per_booking(passenger_db):
    _, doc = _convert(_shared_code_xml())
    passenger_db["passenger_list"] = copy.deepcopy(doc)
    passenger_db["reservations"] = None
    response = _client.get(
        f"/flights/{FLIGHT}/passengers",
        params={"origin": ORIGIN, "date": DATE},
    )
    assert response.status_code == 200
    assert_converter_groups(response.json())
