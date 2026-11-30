"""On-flight party counts must use Sabre's reservation segment total.

Trip_SearchRS puts NumberInSegment on each reservation next to numberInParty.
NumberInSegment is how many passengers are still on this flight. numberInParty
is the full booking size and stays on the stored reservation. A booking whose
segment total is 0 is not a traveler count, a party-size bucket of that full
party size, a booking-channel traveler total, or a silent audit.

These tests fail while conversion drops NumberInSegment and the readers below
still add numberInParty.

Not covered here:
- frontend/components/dashboard/reservation-view.tsx renders numberInParty in
  the reservation card. ReservationCard is not exported, and this repo has no
  frontend test runner.
- backend/api/routes/analytics.py party distribution groups by
  reservations.numberInParty inside a MongoDB aggregation. No MongoDB server
  is available to run that pipeline.
- flights.py special-requests bookingSources increments by one reservation,
  not by party size.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.audit_rules import rule_party_size_mismatch, run_audit
from backend.api.routes.flights import _build_insights
from backend.feeder.converter import _strip_ns, convert_reservations
from backend.feeder.differ import diff_reservations
from backend.sabre.client import SabreClient

SAMPLE_PATH = os.path.join(
    os.path.dirname(__file__),
    "..",
    "..",
    "sample_data",
    "sample_xmlfiles",
    "Trip_SearchRS_GF2057_BOM_2026-03-19.xml",
)
FLIGHT_INFO = {
    "airline": "GF",
    "flightNumber": "2057",
    "origin": "BOM",
    "departureDate": "2026-03-19",
}
# One manifest traveler keeps the dashboard's insight call
# (`if pl and passengers`) on the same path operators hit.
MANIFEST_PASSENGER = {
    "pnr": "OTHER1",
    "lastName": "MANIFEST",
    "firstName": "ONE",
    "cabin": "Y",
    "isRevenue": True,
    "editCodes": [],
    "seat": "10A",
}


def _parse_trip_search(xml_text):
    """Same parse and SOAP-body extract SabreClient.get_reservations uses."""
    client = object.__new__(SabreClient)
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(client, parsed, "Trip_SearchRS")


def _load_sample_body():
    with open(SAMPLE_PATH, "r", encoding="utf-8") as handle:
        return _parse_trip_search(handle.read())


def _convert(body):
    return convert_reservations(body, "GF", "2057", "BOM", "2026-03-19")


def _by_pnr(doc):
    return {row["pnr"]: row for row in doc["reservations"]}


def _raw_segment_totals(body):
    """Oracle: NumberInSegment attributes on the parsed Trip_SearchRS body."""
    stripped = _strip_ns(body)
    raw = stripped["ReservationsList"]["Reservations"]["Reservation"]
    if isinstance(raw, dict):
        raw = [raw]
    totals = {}
    for row in raw:
        inner = row.get("GetReservationRS", {}).get("Reservation", {})
        totals[row.get("@Locator", "")] = int(inner.get("@NumberInSegment"))
    return totals


def _insights(reservations):
    return _build_insights(
        [MANIFEST_PASSENGER],
        {"reservations": reservations},
        None,
        {"departureDate": "2026-03-19"},
        None,
    )


def _traveler_total(party_size_insight):
    distribution = party_size_insight["distribution"]
    return sum(int(size) * int(count) for size, count in distribution.items())


def _channel_total(insights):
    categories = insights["bookingChannels"]["categories"]
    return sum(int(categories[name]) for name in ("online", "agent", "corporate", "other"))


def _reservation_xml(locator, segment_total, party_size, infants, agent_sine, action_code):
    return f"""
          <Reservation Locator="{locator}">
            <stl19:GetReservationRS>
              <stl19:Reservation NumberInSegment="{segment_total}" numberInParty="{party_size}" numberOfInfants="{infants}">
                <stl19:BookingDetails>
                  <stl19:RecordLocator>{locator}</stl19:RecordLocator>
                  <stl19:CreationTimestamp>2026-03-18T09:40:00</stl19:CreationTimestamp>
                  <stl19:UpdateTimestamp>2026-03-18T11:40:58</stl19:UpdateTimestamp>
                </stl19:BookingDetails>
                <stl19:POS>
                  <stl19:Source AgentDutyCode="7" AgentSine="{agent_sine}" AirlineVendorID="GF" ISOCountry="BH" PseudoCityCode="BAH" />
                </stl19:POS>
                <stl19:PassengerReservation>
                  <stl19:Passengers>
                    <stl19:Passenger nameType="I">
                      <stl19:LastName>SAMPLE</stl19:LastName>
                      <stl19:FirstName>TRAVELER</stl19:FirstName>
                    </stl19:Passenger>
                  </stl19:Passengers>
                  <stl19:Segments>
                    <stl19:Segment>
                      <stl19:Air>
                        <stl19:DepartureAirport>BOM</stl19:DepartureAirport>
                        <stl19:ArrivalAirport>DMM</stl19:ArrivalAirport>
                        <stl19:MarketingAirlineCode>GF</stl19:MarketingAirlineCode>
                        <stl19:FlightNumber>2057</stl19:FlightNumber>
                        <stl19:ClassOfService>V</stl19:ClassOfService>
                        <stl19:ActionCode>{action_code}</stl19:ActionCode>
                      </stl19:Air>
                    </stl19:Segment>
                  </stl19:Segments>
                </stl19:PassengerReservation>
              </stl19:Reservation>
            </stl19:GetReservationRS>
          </Reservation>
    """


def _synthetic_trip(reservations_xml, result_count):
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <Trip_SearchRS>
      <ReservationsList NumberResults="{result_count}">
        <Reservations>
          {reservations_xml}
        </Reservations>
      </ReservationsList>
    </Trip_SearchRS>
  </soap-env:Body>
</soap-env:Envelope>
"""
    return _convert(_parse_trip_search(xml))


def test_captured_gf2057_keeps_full_party_and_stores_segment_total():
    """ELUMFB in the captured Trip Search is 0 on this segment and party size 1."""
    body = _load_sample_body()
    totals = _raw_segment_totals(body)
    assert totals["ELUMFB"] == 0
    assert totals["FXXTVG"] == 1

    stored = _by_pnr(_convert(body))
    canceled = stored["ELUMFB"]
    # Full booking size stays. The on-flight total is the segment attribute.
    assert canceled["numberInParty"] == 1
    assert canceled["numberOfInfants"] == 1
    canceled_segment_total = canceled.get("numberInSegment")
    assert canceled_segment_total == 0
    assert [pax["nameType"] for pax in canceled["passengers"]] == ["I"]
    assert canceled["segments"][0]["flightNumber"] == "2057"
    assert canceled["segments"][0]["status"] == "IK"
    assert canceled["segments"][0]["marketingAirline"] == "GF"

    split_parent = stored["FXXTVG"]
    assert split_parent["numberInParty"] == 2
    split_parent_segment_total = split_parent.get("numberInSegment")
    assert split_parent_segment_total == 1


def test_party_size_insight_does_not_count_zero_segment_as_travelers():
    body = _load_sample_body()
    stored = _by_pnr(_convert(body))
    canceled = stored["ELUMFB"]
    live = stored["DQGZWU"]
    partial = stored["FXXTVG"]

    only_canceled = _insights([canceled])
    assert _traveler_total(only_canceled["pnrPartySize"]) == 0
    assert int(only_canceled["pnrPartySize"]["distribution"].get(1, 0)) == 0

    combined = _insights([canceled, live, partial])
    # Segment totals are 0 + 2 + 1. Party sizes are 1 + 2 + 2.
    # The size-2 bucket is only the live party. The partial booking's
    # segment total is 1, so it must not stay in the size-2 bucket.
    assert _traveler_total(combined["pnrPartySize"]) == 3
    assert int(combined["pnrPartySize"]["distribution"].get(2, 0)) == 1


def test_full_captured_flight_party_total_matches_segment_attributes():
    body = _load_sample_body()
    oracle = sum(_raw_segment_totals(body).values())
    insights = _insights(_convert(body)["reservations"])
    assert _traveler_total(insights["pnrPartySize"]) == oracle


def test_booking_channels_add_segment_total_not_full_party():
    """Every channel branch must add NumberInSegment, including a zero total.

    The captured ELUMFB row has an empty agent sine, so the channel loop skips
    it. These rows carry the same segment/party mismatch plus a sine, which is
    what that loop reads.
    """
    doc = _synthetic_trip(
        "".join([
            _reservation_xml("ZEROAG", 0, 1, 1, "C06", "IK"),
            _reservation_xml("ZEROST", 0, 4, 0, "STX9", "IK"),
            _reservation_xml("ZEROOT", 0, 3, 0, "CORPXX", "IK"),
            _reservation_xml("WEBSEG", 1, 2, 1, "WEB", "HK"),
            _reservation_xml("WEBLIV", 4, 4, 0, "WEB", "HK"),
        ]),
        5,
    )
    by_pnr = _by_pnr(doc)
    insights = _insights(doc["reservations"])
    categories = insights["bookingChannels"]["categories"]
    # C06 and STX9 are agent sines. CORPXX falls through to other.
    # WEBSEG contributes its segment total 1, not its party size 2.
    assert categories["agent"] == 0
    assert categories["other"] == 0
    assert categories["online"] == 5
    assert insights["bookingChannels"]["channels"].get("C06", 0) == 0
    assert insights["bookingChannels"]["channels"].get("STX9", 0) == 0
    assert insights["bookingChannels"]["channels"].get("CORPXX", 0) == 0
    assert insights["bookingChannels"]["channels"]["WEB"] == 5
    assert _traveler_total(insights["pnrPartySize"]) == 5
    assert by_pnr["ZEROAG"]["numberInParty"] == 1
    zero_segment_total = by_pnr["ZEROAG"].get("numberInSegment")
    partial_segment_total = by_pnr["WEBSEG"].get("numberInSegment")
    assert zero_segment_total == 0
    assert partial_segment_total == 1


def test_party_size_audit_calls_out_zero_segment_booking():
    body = _load_sample_body()
    stored = _by_pnr(_convert(body))
    canceled = stored["ELUMFB"]
    live = stored["DQGZWU"]
    # Two manifest rows match the live party's segment total. The canceled
    # PNR is absent, which is Sabre's CurrentNumberOfPax 00 on that split.
    manifest = [
        {"pnr": "DQGZWU", "lastName": "ONE", "firstName": "A", "cabin": "Y"},
        {"pnr": "DQGZWU", "lastName": "TWO", "firstName": "B", "cabin": "Y"},
    ]
    reservations = [canceled, live]

    direct = rule_party_size_mismatch(manifest, reservations)
    canceled_alerts = [alert for alert in direct if alert.get("pnr") == "ELUMFB"]
    live_alerts = [alert for alert in direct if alert.get("pnr") == "DQGZWU"]
    assert canceled_alerts, direct
    assert not live_alerts

    wired = run_audit(
        {"passengers": manifest, "cabinSummary": []},
        {"reservations": reservations},
        [],
    )
    wired_canceled = [alert for alert in wired["alerts"] if alert.get("pnr") == "ELUMFB"]
    wired_live = [alert for alert in wired["alerts"] if alert.get("pnr") == "DQGZWU"]
    assert wired_canceled, wired["alerts"]
    assert not wired_live


def test_reservation_diff_uses_segment_total_for_on_flight_party():
    body = _load_sample_body()
    canceled = _by_pnr(_convert(body))["ELUMFB"]
    assert canceled["numberInParty"] == 1

    added = diff_reservations(
        {"snapshotId": "before", "data": {"reservations": []}},
        {"snapshotId": "after", "data": {"reservations": [canceled]}},
        FLIGHT_INFO,
    )
    added_for_pnr = [
        change for change in added
        if change.get("changeType") == "RESERVATION_ADDED"
        and "ELUMFB" in str(change.get("newValue", ""))
    ]
    assert len(added_for_pnr) == 1
    assert added_for_pnr[0]["newValue"] == "pnr=ELUMFB party=0"

    previously_on_segment = dict(canceled)
    previously_on_segment["numberInSegment"] = 1
    previously_on_segment["numberInParty"] = canceled["numberInParty"]
    changed = diff_reservations(
        {"snapshotId": "before", "data": {"reservations": [previously_on_segment]}},
        {"snapshotId": "after", "data": {"reservations": [canceled]}},
        FLIGHT_INFO,
    )
    party_changes = [
        change for change in changed
        if "ELUMFB" in str(change.get("field", ""))
        or "ELUMFB" in str(change.get("oldValue", ""))
        or "ELUMFB" in str(change.get("newValue", ""))
    ]
    assert any(
        str(change.get("oldValue")) == "1" and str(change.get("newValue")) == "0"
        for change in party_changes
    ), party_changes
