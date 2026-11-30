"""Business yield must follow the cabin on each manifest row.

Booking class Z on the Gulf Air passenger list is an economy staff seat.
The revenue tab, the commercial class mix, and the decision-briefing upsell
currently treat the letter Z as business and keep non-revenue passengers in
the yield. These tests fail until both of those stop.
"""

import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes.flights import _build_dashboard_payload
from backend.feeder.converter import convert_passenger_list
from backend.sabre.client import SabreClient

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SAMPLE = os.path.join(
    REPO,
    "sample_data",
    "sample_xmlfiles",
    "GetPassengerListRS_GF2057_BOM_2026-03-19.xml",
)
RENDERER = os.path.join(REPO, "frontend", "tests", "render_revenue_class_cabin.tsx")
FRONTEND = os.path.join(REPO, "frontend")


def _passenger_xml(
    last_name,
    booking_class,
    cabin,
    indicators,
    passenger_type="F",
    priority_code="",
):
    priority = f"<PriorityCode>{priority_code}</PriorityCode>" if priority_code else ""
    indicator_xml = "".join(f"<Indicator>{item}</Indicator>" for item in indicators)
    return f"""
        <PassengerInfo>
          <Name_Details>
            <LastName>{last_name}</LastName>
            <FirstName>TEST</FirstName>
          </Name_Details>
          <PNRLocator>TESTPN</PNRLocator>
          {priority}
          <BookingClass>{booking_class}</BookingClass>
          <Cabin>{cabin}</Cabin>
          <Seat>1A</Seat>
          <PassengerType>{passenger_type}</PassengerType>
          <Indicators>{indicator_xml}</Indicators>
        </PassengerInfo>
    """


def _envelope(passengers_xml):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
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
        {passengers_xml}
      </PassengerInfoList>
    </GetPassengerListRS>
  </soap-env:Body>
</soap-env:Envelope>
"""


def dashboard_from_passenger_list_xml(xml):
    """Same parse and dashboard assembly the flight board serves."""
    parsed = SabreClient._parse_xml(xml)
    body = SabreClient._extract_body(None, parsed, "GetPassengerListRS")
    passenger_list = convert_passenger_list(body, "GF", "2057", "2026-03-19", "BOM")
    dashboard = _build_dashboard_payload(
        None, passenger_list, "BOM", "2026-03-19", {}
    )
    return passenger_list, dashboard


def _revenue(booking_class, cabin, last_name, priority_code=""):
    return _passenger_xml(
        last_name,
        booking_class,
        cabin,
        ["Revenue", "CheckedIn"],
        passenger_type="F",
        priority_code=priority_code,
    )


def _staff_z(cabin, last_name="STAFF"):
    return _passenger_xml(
        last_name,
        "Z",
        cabin,
        ["CheckedIn", "Boarded", "NonRevenue"],
        passenger_type="E",
        priority_code="B13",
    )


def _repeat(count, builder):
    return "".join(builder(index) for index in range(count))


def _chart_total(obs, cabin):
    return sum(series["byCabin"].get(cabin, 0) for series in obs["chart"])


def _assert_stacks_follow_cabin(obs):
    for series in obs["chart"]:
        if series["byCabin"].get("J", 0) > 0:
            assert series["stack"] == "J", series
        if series["byCabin"].get("Y", 0) > 0:
            assert series["stack"] == "Y", series


def _assert_z_not_in_yield(obs):
    assert "Z" not in obs["revenueJ"]["classes"]
    assert "Z" not in obs["revenueY"]["classes"]
    assert "Z" not in obs["commercialJ"]["classes"]
    assert "Z" not in obs["commercialY"]["classes"]
    assert all(series["name"] != "Z" for series in obs["chart"])


@pytest.fixture(scope="module")
def observed():
    sample_xml = open(SAMPLE, encoding="utf-8").read()
    _, gf2057 = dashboard_from_passenger_list_xml(sample_xml)

    _, upgrade = dashboard_from_passenger_list_xml(_envelope(
        _repeat(6, lambda i: _revenue("D", "J", f"BIZ{i}"))
        + _repeat(3, lambda i: _revenue("Y", "Y", f"ECO{i}"))
        + _revenue("Y", "Y", "UPG", priority_code="UPG")
        + _repeat(5, lambda i: _staff_z("Y", f"STF{i}"))
    ))

    _, economy_z = dashboard_from_passenger_list_xml(_envelope(
        _revenue("Z", "Y", "ECOZ") + _revenue("Y", "Y", "ECOY")
    ))

    _, business_z = dashboard_from_passenger_list_xml(_envelope(
        _revenue("Z", "J", "BIZZ") + _revenue("Y", "Y", "ECOY", priority_code="UPG")
    ))

    _, staff_in_j = dashboard_from_passenger_list_xml(_envelope(
        _staff_z("J", "STAFFJ") + _revenue("Y", "Y", "ECOY", priority_code="UPG")
    ))

    _, full_cabin = dashboard_from_passenger_list_xml(_envelope(
        _repeat(8, lambda i: _revenue("J", "J", f"BIZ{i}"))
        + _revenue("Y", "Y", "ECO", priority_code="UPG")
        + _revenue("Y", "Y", "ECO2")
    ))

    cases = {
        "gf2057": gf2057,
        "upgrade": upgrade,
        "economy_z": economy_z,
        "business_z": business_z,
        "staff_in_j": staff_in_j,
        "full_cabin": full_cabin,
    }
    proc = subprocess.run(
        ["npx", "--yes", "tsx@4.20.6", RENDERER],
        input=json.dumps(cases),
        text=True,
        cwd=FRONTEND,
        capture_output=True,
        check=False,
        timeout=180,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"renderer exited {proc.returncode}\n{proc.stderr[-4000:]}"
        )
    return json.loads(proc.stdout)


def test_gf2057_staff_z_is_excluded_from_business_yield(observed):
    sample_xml = open(SAMPLE, encoding="utf-8").read()
    passenger_list, _dashboard = dashboard_from_passenger_list_xml(sample_xml)
    staff = [
        pax for pax in passenger_list["passengers"] if pax["bookingClass"] == "Z"
    ]
    assert len(staff) == 1
    assert staff[0]["cabin"] == "Y"
    assert staff[0]["isRevenue"] is False
    assert staff[0]["passengerType"] == "E"
    assert passenger_list["totalPassengers"] == 59

    view = observed["gf2057"]
    assert view["yieldMix"] == "J:3% Y:97%"
    assert view["businessLoad"] == "3%"
    assert view["revenueJ"]["countText"] == "2 pax (3%)"
    assert view["revenueY"]["countText"] == "56 pax (97%)"
    assert sum(view["revenueJ"]["classes"].values()) == 2
    assert sum(view["revenueY"]["classes"].values()) == 56
    _assert_z_not_in_yield(view)
    assert view["premiumCount"].startswith("2 ")
    assert view["premiumRecommendation"] == (
        "2 business class passengers — ensure premium service levels"
    )
    assert view["commercialJ"]["total"] == 2
    assert view["commercialY"]["total"] == 56
    assert _chart_total(view, "J") == 2
    assert _chart_total(view, "Y") == 56
    _assert_stacks_follow_cabin(view)
    assert "Z, and R as J" not in view["commercialDescription"]


def test_upgrade_prompt_uses_revenue_cabin_load(observed):
    view = observed["upgrade"]
    assert view["yieldMix"] == "J:60% Y:40%"
    assert view["businessLoad"] == "60%"
    assert view["revenueJ"]["countText"] == "6 pax (60%)"
    assert view["revenueY"]["countText"] == "4 pax (40%)"
    _assert_z_not_in_yield(view)
    assert view["upgradePrompt"] == (
        "Business cabin at 60% — 1 upgrade candidate available"
    )
    assert view["briefingUpsell"] == (
        "Business cabin has 6 passengers — 1 upgrade candidates available"
    )
    assert view["commercialJ"]["total"] == 6
    assert view["commercialY"]["total"] == 4
    assert _chart_total(view, "J") == 6
    _assert_stacks_follow_cabin(view)


def test_revenue_z_in_economy_cabin_stays_in_economy(observed):
    view = observed["economy_z"]
    assert view["yieldMix"] == "J:0% Y:100%"
    assert view["businessLoad"] == "0%"
    assert view["revenueJ"]["countText"] == "0 pax (0%)"
    assert view["revenueY"]["countText"] == "2 pax (100%)"
    assert "Z" not in view["revenueJ"]["classes"]
    assert "Z" not in view["commercialJ"]["classes"]
    assert view["commercialJ"]["total"] == 0
    assert view["commercialY"]["total"] == 2
    assert _chart_total(view, "J") == 0
    assert _chart_total(view, "Y") == 2
    for series in view["chart"]:
        if series["name"] == "Z":
            assert series["stack"] == "Y"
            assert series["byCabin"].get("J", 0) == 0
    _assert_stacks_follow_cabin(view)
    assert view["premiumRecommendation"] is None


def test_revenue_z_in_business_cabin_counts_as_business(observed):
    view = observed["business_z"]
    assert view["yieldMix"] == "J:50% Y:50%"
    assert view["businessLoad"] == "50%"
    assert view["revenueJ"]["countText"] == "1 pax (50%)"
    assert view["revenueY"]["countText"] == "1 pax (50%)"
    assert view["upgradePrompt"] == (
        "Business cabin at 50% — 1 upgrade candidate available"
    )
    assert view["briefingUpsell"] == (
        "Business cabin has 1 passengers — 1 upgrade candidates available"
    )
    assert view["commercialJ"]["total"] == 1
    assert view["commercialY"]["total"] == 1
    assert _chart_total(view, "J") == 1
    assert _chart_total(view, "Y") == 1
    z_series = [series for series in view["chart"] if series["name"] == "Z"]
    if z_series:
        assert z_series[0]["stack"] == "J"
        assert z_series[0]["byCabin"].get("J", 0) == 1
    _assert_stacks_follow_cabin(view)


def test_nonrevenue_passenger_in_business_cabin_is_out_of_yield(observed):
    view = observed["staff_in_j"]
    assert view["yieldMix"] == "J:0% Y:100%"
    assert view["businessLoad"] == "0%"
    assert view["revenueJ"]["countText"] == "0 pax (0%)"
    assert view["revenueY"]["countText"] == "1 pax (100%)"
    _assert_z_not_in_yield(view)
    assert view["upgradePrompt"] == (
        "Business cabin at 0% — 1 upgrade candidate available"
    )
    assert view["briefingUpsell"] is None
    assert view["commercialJ"]["total"] == 0
    assert view["commercialY"]["total"] == 1
    assert view["premiumRecommendation"] is None
    _assert_stacks_follow_cabin(view)


def test_full_business_cabin_does_not_offer_upgrades(observed):
    view = observed["full_cabin"]
    assert view["yieldMix"] == "J:80% Y:20%"
    assert view["businessLoad"] == "80%"
    assert view["upgradePrompt"] == "No class mismatches detected"
    assert view["commercialJ"]["total"] == 8
    assert _chart_total(view, "J") == 8
    _assert_stacks_follow_cabin(view)
