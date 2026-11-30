"""Class-mismatch chart must plot only requested-class changes.

The exceptions tab labels every passenger outside the mismatch total as
"Matched". These tests build a dashboard payload the way the product does
— Sabre GetPassengerListRS XML, the SOAP parser, the passenger-list
converter, then the dashboard payload — and render ExceptionsInsightsTab.
They fail while leftover passengers are drawn as Matched and same-cabin
rebooks are left out of every slice.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from backend.api.routes.flights import (  # noqa: E402
    _build_dashboard_payload,
    router as flights_router,
)
from backend.feeder.converter import convert_passenger_list  # noqa: E402
from backend.sabre.client import SabreClient  # noqa: E402

# Business classes the mismatch counter treats as a cabin cross.
# Keep this list aligned with backend/api/routes/flights.py.
_BIZ_CLASSES = {"J", "C", "D", "I", "R"}


def _passenger_xml(last_name, passenger_id, line, booking_class, desired=None):
    desired_xml = (
        f"<DesiredBookingClass>{desired}</DesiredBookingClass>" if desired is not None else ""
    )
    return f"""
            <PassengerInfo>
               <Name_Details>
                  <LastName>{last_name}</LastName>
                  <FirstName>TEST</FirstName>
               </Name_Details>
               <PassengerID>{passenger_id}</PassengerID>
               <LineNumber>{line}</LineNumber>
               <BookingClass>{booking_class}</BookingClass>
               {desired_xml}
               <Destination>BAH</Destination>
               <BoardingPassFlag>false</BoardingPassFlag>
               <BagCount>0</BagCount>
               <CheckIn_Info>
                  <CheckInStatus>false</CheckInStatus>
               </CheckIn_Info>
               <Boarding_Info>
                  <BoardStatus>false</BoardStatus>
               </Boarding_Info>
            </PassengerInfo>"""


def _passenger_list_soap(passengers):
    """SOAP envelope in the shape SabreClient.get_passenger_list parses."""
    body = "\n".join(passengers)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
   <soap-env:Header>
      <eb:MessageHeader xmlns:eb="http://www.ebxml.org/namespaces/messageHeader">
         <eb:Action>GetPassengerListRQ</eb:Action>
      </eb:MessageHeader>
   </soap-env:Header>
   <soap-env:Body>
      <GetPassengerListRS version="4.0.0">
         <ItineraryInfo>
            <Itinerary>
               <Airline>GF</Airline>
               <Flight>2057</Flight>
               <DepartureDate>2026-03-19</DepartureDate>
               <Origin>BAH</Origin>
            </Itinerary>
         </ItineraryInfo>
         <PassengerInfoList>
{body}
         </PassengerInfoList>
      </GetPassengerListRS>
   </soap-env:Body>
</soap-env:Envelope>
"""


def _dashboard_from_soap(xml):
    """Run the product path from a GetPassengerListRS envelope to the dashboard dict."""
    parsed = SabreClient._parse_xml(xml)
    client = SabreClient.__new__(SabreClient)
    raw = SabreClient._extract_body(client, parsed, "GetPassengerListRS")
    passenger_list = convert_passenger_list(raw, "GF", "2057", "2026-03-19", "BAH")
    payload = _build_dashboard_payload(
        None, passenger_list, "BAH", "2026-03-19", {},
    )
    # The HTTP response is JSON. Round-trip so the chart sees that shape.
    return json.loads(json.dumps(payload))


def _render_exceptions_tab(insights, total_passengers):
    entry = REPO_ROOT / "frontend" / "tests" / "render-class-mismatch-split.tsx"
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        json.dump({"insights": insights, "totalPassengers": total_passengers}, handle)
        payload_path = handle.name
    try:
        completed = subprocess.run(
            ["npx", "--yes", "tsx", str(entry), payload_path],
            cwd=REPO_ROOT / "frontend",
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
    finally:
        os.unlink(payload_path)
    if completed.returncode != 0:
        pytest.fail(
            "ExceptionsInsightsTab failed to render:\n"
            + completed.stdout
            + completed.stderr
        )
    return completed.stdout


def _class_mismatch_card(html):
    marker = "Class Mismatch Split"
    start = html.find(marker)
    assert start != -1, "exceptions tab did not render the Class Mismatch Split card"
    # The next panel in this row is not inside the card. Cut at the following
    # card title that the exceptions tab always renders after the split.
    end = html.find("Action Queue", start)
    if end == -1:
        end = len(html)
    return html[start:end]


def _slices(card_html):
    """Legend rows rendered by CompositionCard: (label, count)."""
    rows = re.findall(
        r'text-muted-foreground">([^<]+)</span>\s*</div>\s*'
        r'<div class="font-medium tabular-nums">\s*(\d+)\s*<span',
        card_html,
    )
    return [(label.strip(), int(value)) for label, value in rows]


def _assert_charts_only_mismatch_population(payload, expected_other):
    insights = payload["insights"]
    mismatch = insights["classMismatch"]
    total_passengers = payload["passengerSummary"]["totalPassengers"]
    html = _render_exceptions_tab(insights, total_passengers)
    card = _class_mismatch_card(html)
    slices = _slices(card)
    leftover = max(total_passengers - mismatch["total"], 0)

    assert mismatch["total"] - mismatch["upgrades"] - mismatch["downgrades"] == expected_other

    if mismatch["total"] == 0:
        assert slices == [] or all(value == 0 for _, value in slices)
        assert "Matched" not in card
        assert not any(value == leftover and leftover > 0 for _, value in slices)
        return

    assert slices, card
    labels = [label for label, _ in slices]
    assert "Matched" not in labels
    assert "Matched" not in card
    plotted = sum(value for _, value in slices)
    assert plotted == mismatch["total"]
    by_label = dict(slices)
    assert by_label.get("Upgrades", 0) == mismatch["upgrades"]
    assert by_label.get("Downgrades", 0) == mismatch["downgrades"]
    other_slices = [
        (label, value)
        for label, value in slices
        if label not in ("Upgrades", "Downgrades")
    ]
    assert sum(value for _, value in other_slices) == expected_other
    # Passengers with no requested class, and passengers already in the class
    # they asked for, are outside the mismatch total. They must not be plotted
    # as their own slice. A zero upgrade or downgrade row is not that leftover.
    if leftover > 0 and leftover != expected_other:
        assert all(value != leftover for _, value in slices)


def test_dashboard_route_is_reachable_without_credentials():
    """The exceptions chart is served by the unauthenticated dashboard route."""
    dashboard_routes = [
        route
        for route in flights_router.routes
        if getattr(route, "path", "") == "/flights/{flight_number}/dashboard"
    ]
    assert dashboard_routes
    for route in dashboard_routes:
        assert list(getattr(route, "dependencies", []) or []) == []


def test_uncompared_passengers_are_not_labeled_matched():
    passengers = [
        _passenger_xml("NADA", "P1", 1, "Y"),
        _passenger_xml("NILL", "P2", 2, "J"),
        _passenger_xml("BLANK", "P3", 3, "B"),
        _passenger_xml("EMPTY", "P4", 4, "Y", desired=""),
    ]
    payload = _dashboard_from_soap(_passenger_list_soap(passengers))
    mismatch = payload["insights"]["classMismatch"]
    assert payload["passengerSummary"]["totalPassengers"] == 4
    assert mismatch == {"total": 0, "upgrades": 0, "downgrades": 0}
    _assert_charts_only_mismatch_population(payload, expected_other=0)


def test_same_cabin_rebooks_are_plotted():
    passengers = [
        _passenger_xml("ECON", "P1", 1, "B", desired="Y"),
        _passenger_xml("FARE", "P2", 2, "K", desired="M"),
        _passenger_xml("BIZ", "P3", 3, "C", desired="J"),
    ]
    payload = _dashboard_from_soap(_passenger_list_soap(passengers))
    mismatch = payload["insights"]["classMismatch"]
    assert payload["passengerSummary"]["totalPassengers"] == 3
    assert mismatch == {"total": 3, "upgrades": 0, "downgrades": 0}
    for booked, desired in (("B", "Y"), ("K", "M"), ("C", "J")):
        assert booked not in _BIZ_CLASSES or desired in _BIZ_CLASSES
        assert desired not in _BIZ_CLASSES or booked in _BIZ_CLASSES
    _assert_charts_only_mismatch_population(payload, expected_other=3)


def test_mixed_manifest_charts_only_requested_class_changes():
    passengers = [
        _passenger_xml("UP", "P1", 1, "J", desired="Y"),
        _passenger_xml("DOWN", "P2", 2, "Y", desired="J"),
        _passenger_xml("SAME", "P3", 3, "B", desired="Y"),
        _passenger_xml("FIRST", "P4", 4, "Y", desired="F"),
        _passenger_xml("HELD", "P5", 5, "Y", desired="Y"),
        _passenger_xml("NONE", "P6", 6, "Y"),
        _passenger_xml("ALSO", "P7", 7, "J"),
    ]
    payload = _dashboard_from_soap(_passenger_list_soap(passengers))
    mismatch = payload["insights"]["classMismatch"]
    assert payload["passengerSummary"]["totalPassengers"] == 7
    # Y->J is an upgrade, J->Y is a downgrade. Y->B and Y->F are requested
    # class changes that do not cross the business/economy sets, so they are
    # only in the mismatch total. The booked-equals-desired passenger and the
    # two passengers with no requested class are not mismatches.
    assert mismatch == {"total": 4, "upgrades": 1, "downgrades": 1}
    _assert_charts_only_mismatch_population(payload, expected_other=2)
