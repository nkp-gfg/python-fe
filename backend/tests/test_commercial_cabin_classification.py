"""Commercial cabin bars must follow the manifest cabin, not a fixed letter set.

These tests fail while booking class Z is forced onto the business bar.
They pass once each commercial surface counts a passenger on the bar for
the cabin stored on that passenger.

Run from the repository root:

    python3 -m pytest backend/tests/test_commercial_cabin_classification.py -q
"""

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes.flights import _build_dashboard_payload
from backend.feeder.converter import convert_passenger_list
from backend.sabre.client import SabreClient

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
FRONTEND_ROOT = os.path.join(REPO_ROOT, "frontend")
RENDERER = os.path.join(FRONTEND_ROOT, "tests", "render-cabin-surfaces.cjs")
GF2057_LIST = os.path.join(
    REPO_ROOT,
    "sample_data",
    "sample_xmlfiles",
    "GetPassengerListRS_GF2057_BOM_2026-03-19.xml",
)

# Same booking-class / cabin disagreement as the committed GF2057 list,
# plus one upgrade candidate so the decision briefing renders its business
# count. One Z passenger is cabin Y and one is cabin J: a letter set cannot
# place both on the cabin the manifest records.
SPLIT_CABIN_LIST = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <GetPassengerListRS>
      <ItineraryInfo>
        <Itinerary>
          <Airline>GF</Airline>
          <Flight>2057</Flight>
          <DepartureDate>2026-03-19</DepartureDate>
          <Origin>BOM</Origin>
          <Destination>DMM</Destination>
        </Itinerary>
      </ItineraryInfo>
      <PassengerInfoList>
        <PassengerInfo>
          <Name_Details><LastName>ECONOMY</LastName><FirstName>ZED</FirstName></Name_Details>
          <PNRLocator>YYYZZZ</PNRLocator>
          <PassengerID>Z-Y</PassengerID>
          <BookingClass>Z</BookingClass>
          <Cabin>Y</Cabin>
          <Seat>16A</Seat>
          <PassengerType>F</PassengerType>
        </PassengerInfo>
        <PassengerInfo>
          <Name_Details><LastName>BUSINESS</LastName><FirstName>ZED</FirstName></Name_Details>
          <PNRLocator>JJJZZZ</PNRLocator>
          <PassengerID>Z-J</PassengerID>
          <BookingClass>Z</BookingClass>
          <Cabin>J</Cabin>
          <Seat>2A</Seat>
          <PassengerType>F</PassengerType>
        </PassengerInfo>
        <PassengerInfo>
          <Name_Details><LastName>BUSINESS</LastName><FirstName>DEE</FirstName></Name_Details>
          <PNRLocator>JJJDDD</PNRLocator>
          <PassengerID>D-J</PassengerID>
          <BookingClass>D</BookingClass>
          <Cabin>J</Cabin>
          <Seat>2C</Seat>
          <PassengerType>F</PassengerType>
        </PassengerInfo>
        <PassengerInfo>
          <Name_Details><LastName>ECONOMY</LastName><FirstName>CUE</FirstName></Name_Details>
          <PNRLocator>YYYQQQ</PNRLocator>
          <PassengerID>Q-Y</PassengerID>
          <BookingClass>Q</BookingClass>
          <Cabin>Y</Cabin>
          <Seat>21A</Seat>
          <PassengerType>F</PassengerType>
          <PriorityCode>UPG</PriorityCode>
        </PassengerInfo>
      </PassengerInfoList>
    </GetPassengerListRS>
  </soap-env:Body>
</soap-env:Envelope>
"""


def _dashboard_from_passenger_list_xml(xml_text, airline, flight_number, departure_date, origin):
    """Walk the product path from a GetPassengerListRS body to the dashboard."""
    parsed = SabreClient._parse_xml(xml_text)
    body = SabreClient._extract_body(object(), parsed, "GetPassengerListRS")
    passenger_list = convert_passenger_list(
        body, airline, flight_number, departure_date, origin
    )
    dashboard = _build_dashboard_payload(
        None, passenger_list, origin, departure_date, {}
    )
    return passenger_list, dashboard


def _counts_by_manifest_cabin(passengers):
    counts = {"Y": {}, "J": {}}
    for passenger in passengers:
        booking_class = (passenger.get("bookingClass") or "").strip().upper()
        if not booking_class:
            continue
        cabin = "J" if (passenger.get("cabin") or "").strip().upper() == "J" else "Y"
        counts[cabin][booking_class] = counts[cabin].get(booking_class, 0) + 1
    return counts


def _js_round(value):
    """Match Math.round for the non-negative percentages the revenue tab shows."""
    return int(value + 0.5)


def _render(dashboard):
    completed = subprocess.run(
        ["node", RENDERER],
        input=json.dumps(dashboard),
        text=True,
        capture_output=True,
        cwd=FRONTEND_ROOT,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def _assert_bars_follow_manifest_cabin(passengers, dashboard, observation):
    counts = _counts_by_manifest_cabin(passengers)
    commercial = observation["commercial"]

    for cabin in ("Y", "J"):
        rendered = commercial["cabins"][cabin]
        assert rendered["classes"] == counts[cabin], (cabin, rendered["classes"], counts[cabin])
        assert rendered["total"] == sum(counts[cabin].values())

    for booking_class in set(counts["Y"]) | set(counts["J"]):
        series = commercial["series"][booking_class]
        assert series["byCategory"]["Y Class"] == counts["Y"].get(booking_class, 0)
        assert series["byCategory"]["J Class"] == counts["J"].get(booking_class, 0)
        occupied = [cabin for cabin in ("Y", "J") if counts[cabin].get(booking_class, 0)]
        if len(occupied) == 1:
            assert series["stack"] == occupied[0], (booking_class, series["stack"], occupied[0])

    business = sum(counts["J"].values())
    economy = sum(counts["Y"].values())
    total = business + economy
    business_pct = _js_round(business / total * 100) if total else 0
    economy_pct = (100 - business_pct) if total else 0
    revenue = observation["revenue"]
    assert revenue["yield"] == f"J:{business_pct}% Y:{economy_pct}%"
    assert revenue["j"]["pax"].startswith(f"{business} pax")
    assert revenue["y"]["pax"].startswith(f"{economy} pax")
    assert revenue["j"]["classes"] == counts["J"]
    assert revenue["y"]["classes"] == counts["Y"]
    assert f"{business} business class passengers" in revenue["premium"]

    upgrade_total = dashboard["insights"]["standbyUpgrade"]["upgradeTotal"]
    sentence = observation["briefing"]["businessCabin"]
    if upgrade_total > 0 and 0 < business < 15:
        assert sentence is not None
        assert f"Business cabin has {business} passengers" in sentence
    elif sentence:
        assert f"Business cabin has {business} passengers" in sentence

    # The card copy currently tells the operator that Z is drawn on the J bar.
    assert "treats C, Z, and R as J" not in commercial["description"]


def test_gf2057_economy_z_is_counted_on_the_economy_bar():
    with open(GF2057_LIST, encoding="utf-8") as handle:
        xml_text = handle.read()
    passenger_list, dashboard = _dashboard_from_passenger_list_xml(
        xml_text, "GF", "2057", "2026-03-19", "BOM"
    )
    passengers = passenger_list["passengers"]
    z_passengers = [p for p in passengers if p.get("bookingClass") == "Z"]
    assert z_passengers, "GF2057 passenger list has no booking class Z"
    assert all(p.get("cabin") == "Y" for p in z_passengers)
    assert dashboard["insights"]["revenueClassMix"]["Z"] == len(z_passengers)

    observation = _render(dashboard)
    _assert_bars_follow_manifest_cabin(passengers, dashboard, observation)


def test_booking_class_z_splits_across_cabins_on_every_commercial_surface():
    passenger_list, dashboard = _dashboard_from_passenger_list_xml(
        SPLIT_CABIN_LIST, "GF", "2057", "2026-03-19", "BOM"
    )
    passengers = passenger_list["passengers"]
    z_by_cabin = {}
    for passenger in passengers:
        if passenger.get("bookingClass") != "Z":
            continue
        z_by_cabin.setdefault(passenger.get("cabin"), 0)
        z_by_cabin[passenger.get("cabin")] += 1
    assert z_by_cabin == {"Y": 1, "J": 1}
    assert dashboard["insights"]["standbyUpgrade"]["upgradeTotal"] == 1

    observation = _render(dashboard)
    _assert_bars_follow_manifest_cabin(passengers, dashboard, observation)
