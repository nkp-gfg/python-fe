"""Reservation infant-count changes must be written and shown on the timeline.

The ingestion path under test is the one the feeder runs for Trip Search:

  SabreClient._parse_xml
  -> SabreClient._extract_body(..., "Trip_SearchRS")
  -> convert_reservations
  -> storage._compute_checksum (a changed infant count is not a duplicate)
  -> detect_changes(..., snapshot_type="reservations")
  -> the same description the flight timeline builds for each stored change

convert_reservations stores numberOfInfants beside numberInParty. detect_changes
must write one RESERVATION_INFANT_CHANGE per record locator whose infant count
differs, including when numberInParty is unchanged. oldValue and newValue are
strings, matching _make_change. The field is
``reservation.{pnr}.numberOfInfants``. The timeline description must contain
``{old} → {new}``.

These tests fail while that change is omitted.

Passenger-list snapshots are a separate comparison: diff_passenger_list already
emits COUNT_CHANGE for infantCount. That path is not this bug and is not
covered here. RESERVATION_ADDED and RESERVATION_REMOVED still fire when the
locator itself appears or disappears; their text is not this spec.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes.changes import _describe_event
from backend.feeder.converter import convert_reservations
from backend.feeder.differ import detect_changes
from backend.feeder.storage import _compute_checksum
from backend.sabre.client import SabreClient


INFANT_CHANGE = "RESERVATION_INFANT_CHANGE"
PARTY_CHANGE = "RESERVATION_PARTY_CHANGE"


def _trip_search_xml(reservations):
    """SOAP Trip_SearchRS with the same reservation shape Sabre returns.

    Attributes live on the namespaced inner Reservation element, as in the
    committed Trip Search samples. No session material is included.
    """
    blocks = []
    for record in reservations:
        if record.get("omit_infants"):
            infant_attr = ""
        else:
            infant_attr = f' numberOfInfants="{record["infants"]}"'
        blocks.append(
            f"""
          <Reservation Locator="{record["pnr"]}">
            <stl19:GetReservationRS xmlns:stl19="http://webservices.sabre.com/pnrbuilder/v1_19" Version="1.19.0">
              <stl19:Reservation NumberInSegment="{record["party"]}" numberInParty="{record["party"]}"{infant_attr}>
                <stl19:BookingDetails>
                  <stl19:RecordLocator>{record["pnr"]}</stl19:RecordLocator>
                  <stl19:CreationTimestamp>2026-03-18T09:40:00</stl19:CreationTimestamp>
                  <stl19:UpdateTimestamp>2026-03-18T11:40:58</stl19:UpdateTimestamp>
                </stl19:BookingDetails>
              </stl19:Reservation>
            </stl19:GetReservationRS>
          </Reservation>"""
        )
    joined = "".join(blocks)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <Trip_SearchRS xmlns="http://webservices.sabre.com/triprecord" Version="4.5.0">
      <ReservationsList NumberResults="{len(reservations)}">
        <Reservations>
          {joined}
        </Reservations>
      </ReservationsList>
    </Trip_SearchRS>
  </soap-env:Body>
</soap-env:Envelope>"""


def _convert(reservations, flight):
    """Run the real Trip Search parse and reservation conversion."""
    parsed = SabreClient._parse_xml(_trip_search_xml(reservations))
    body = SabreClient._extract_body(None, parsed, "Trip_SearchRS")
    return convert_reservations(
        body,
        "GF",
        flight["flightNumber"],
        flight["origin"],
        flight["departureDate"],
    )


def _counts(doc):
    return {
        record["pnr"]: (record["numberInParty"], record["numberOfInfants"])
        for record in doc["reservations"]
    }


def _reservation_changes(before_rows, after_rows, flight):
    before = _convert(before_rows, flight)
    after = _convert(after_rows, flight)
    changes = detect_changes(
        {"snapshotId": "snap-before", "data": before},
        {"snapshotId": "snap-after", "data": after},
        "reservations",
        flight,
    )
    return before, after, changes


def _payload_checksum(doc):
    """Checksum of the stored reservation payload, ignoring fetch time and raw XML."""
    payload = {
        key: value
        for key, value in doc.items()
        if key not in ("fetchedAt", "_raw")
    }
    return _compute_checksum(payload)


def _infant_changes(changes, pnr):
    field = f"reservation.{pnr}.numberOfInfants"
    return [change for change in changes if change.get("field") == field]


def _assert_infant_change(test, changes, flight, pnr, old, new):
    matches = _infant_changes(changes, pnr)
    test.assertEqual(
        len(matches),
        1,
        f"expected one infant change for {pnr} {old} -> {new}, got {changes}",
    )
    change = matches[0]
    test.assertEqual(change["changeType"], INFANT_CHANGE)
    test.assertEqual(change["oldValue"], str(old))
    test.assertEqual(change["newValue"], str(new))
    test.assertEqual(change["flightNumber"], flight["flightNumber"])
    test.assertEqual(change["origin"], flight["origin"])
    test.assertEqual(change["departureDate"], flight["departureDate"])
    test.assertEqual(change["beforeSnapshotId"], "snap-before")
    test.assertEqual(change["afterSnapshotId"], "snap-after")
    description = _describe_event(change)
    test.assertIn(f"{old} → {new}", description)


class ReservationInfantCountTests(unittest.TestCase):
    def test_trip_search_stores_infant_count_beside_party_size(self):
        """Shapes taken from the committed GF2057 and GF2274 Trip Search responses."""
        flight = {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-19",
        }
        doc = _convert(
            [
                {"pnr": "ELUMFB", "party": 1, "infants": 1},
                {"pnr": "FXXTVG", "party": 2, "infants": 1},
                {"pnr": "IQOWOH", "party": 94, "infants": 4},
                {"pnr": "LACREE", "party": 92, "infants": 2},
            ],
            flight,
        )
        self.assertEqual(
            _counts(doc),
            {
                "ELUMFB": (1, 1),
                "FXXTVG": (2, 1),
                "IQOWOH": (94, 4),
                "LACREE": (92, 2),
            },
        )

    def test_removing_lap_infant_with_unchanged_party_is_recorded(self):
        flight = {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-19",
        }
        before_rows = [
            {"pnr": "ELUMFB", "party": 1, "infants": 1},
            {"pnr": "LACREE", "party": 92, "infants": 2},
        ]
        after_rows = [
            {"pnr": "ELUMFB", "party": 1, "infants": 0},
            {"pnr": "LACREE", "party": 92, "infants": 2},
        ]
        before, after, changes = _reservation_changes(before_rows, after_rows, flight)

        self.assertEqual(_counts(before)["ELUMFB"], (1, 1))
        self.assertEqual(_counts(after)["ELUMFB"], (1, 0))
        self.assertNotEqual(_payload_checksum(before), _payload_checksum(after))
        self.assertFalse(
            any(change.get("changeType") == PARTY_CHANGE for change in changes)
        )
        _assert_infant_change(self, changes, flight, "ELUMFB", 1, 0)
        self.assertEqual(_infant_changes(changes, "LACREE"), [])

    def test_adding_lap_infant_with_unchanged_party_is_recorded(self):
        flight = {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-19",
        }
        _, _, changes = _reservation_changes(
            [
                {"pnr": "ELUMFB", "party": 1, "infants": 0},
                {"pnr": "FXXTVG", "party": 2, "infants": 1},
            ],
            [
                {"pnr": "ELUMFB", "party": 1, "infants": 1},
                {"pnr": "FXXTVG", "party": 2, "infants": 1},
            ],
            flight,
        )
        self.assertFalse(
            any(change.get("changeType") == PARTY_CHANGE for change in changes)
        )
        _assert_infant_change(self, changes, flight, "ELUMFB", 0, 1)
        self.assertEqual(_infant_changes(changes, "FXXTVG"), [])

    def test_group_booking_infant_change_does_not_require_party_change(self):
        """GF2274 shape: infant count is smaller than party size and moves on its own."""
        flight = {
            "flightNumber": "2274",
            "origin": "DMM",
            "departureDate": "2026-03-19",
        }
        before, after, changes = _reservation_changes(
            [
                {"pnr": "IQOWOH", "party": 94, "infants": 4},
                {"pnr": "LACREE", "party": 92, "infants": 2},
            ],
            [
                {"pnr": "IQOWOH", "party": 94, "infants": 2},
                {"pnr": "LACREE", "party": 92, "infants": 2},
            ],
            flight,
        )
        self.assertEqual(_counts(before)["IQOWOH"], (94, 4))
        self.assertEqual(_counts(after)["IQOWOH"], (94, 2))
        self.assertNotEqual(_payload_checksum(before), _payload_checksum(after))
        self.assertFalse(
            any(change.get("changeType") == PARTY_CHANGE for change in changes)
        )
        _assert_infant_change(self, changes, flight, "IQOWOH", 4, 2)
        self.assertEqual(_infant_changes(changes, "LACREE"), [])

    def test_omitted_infant_attribute_then_a_later_infant_is_recorded(self):
        flight = {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-19",
        }
        before, after, changes = _reservation_changes(
            [{"pnr": "ELUMFB", "party": 1, "omit_infants": True}],
            [{"pnr": "ELUMFB", "party": 1, "infants": 1}],
            flight,
        )
        self.assertEqual(_counts(before)["ELUMFB"], (1, 0))
        self.assertEqual(_counts(after)["ELUMFB"], (1, 1))
        _assert_infant_change(self, changes, flight, "ELUMFB", 0, 1)

    def test_locators_record_infant_changes_independently(self):
        flight = {
            "flightNumber": "2274",
            "origin": "DMM",
            "departureDate": "2026-03-19",
        }
        _, _, changes = _reservation_changes(
            [
                {"pnr": "ELUMFB", "party": 1, "infants": 1},
                {"pnr": "IQOWOH", "party": 94, "infants": 4},
                {"pnr": "LACREE", "party": 92, "infants": 2},
            ],
            [
                {"pnr": "ELUMFB", "party": 1, "infants": 0},
                {"pnr": "IQOWOH", "party": 94, "infants": 6},
                {"pnr": "LACREE", "party": 92, "infants": 2},
            ],
            flight,
        )
        self.assertFalse(
            any(change.get("changeType") == PARTY_CHANGE for change in changes)
        )
        _assert_infant_change(self, changes, flight, "ELUMFB", 1, 0)
        _assert_infant_change(self, changes, flight, "IQOWOH", 4, 6)
        self.assertEqual(_infant_changes(changes, "LACREE"), [])

    def test_party_change_and_infant_change_are_both_recorded(self):
        flight = {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-19",
        }
        _, _, changes = _reservation_changes(
            [{"pnr": "FXXTVG", "party": 2, "infants": 1}],
            [{"pnr": "FXXTVG", "party": 3, "infants": 0}],
            flight,
        )
        party = [
            change for change in changes if change.get("changeType") == PARTY_CHANGE
        ]
        self.assertEqual(len(party), 1)
        self.assertEqual(party[0]["field"], "reservation.FXXTVG.numberInParty")
        self.assertEqual(party[0]["oldValue"], "2")
        self.assertEqual(party[0]["newValue"], "3")
        _assert_infant_change(self, changes, flight, "FXXTVG", 1, 0)

    def test_unchanged_infant_count_writes_no_infant_change(self):
        flight = {
            "flightNumber": "2274",
            "origin": "DMM",
            "departureDate": "2026-03-19",
        }
        _, _, changes = _reservation_changes(
            [
                {"pnr": "IQOWOH", "party": 94, "infants": 4},
                {"pnr": "LACREE", "party": 92, "infants": 2},
            ],
            [
                {"pnr": "IQOWOH", "party": 94, "infants": 4},
                {"pnr": "LACREE", "party": 92, "infants": 2},
            ],
            flight,
        )
        self.assertEqual(_infant_changes(changes, "IQOWOH"), [])
        self.assertEqual(_infant_changes(changes, "LACREE"), [])
        self.assertFalse(
            any(change.get("changeType") == PARTY_CHANGE for change in changes)
        )

    def test_party_only_change_does_not_invent_an_infant_change(self):
        flight = {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-19",
        }
        _, _, changes = _reservation_changes(
            [{"pnr": "FXXTVG", "party": 2, "infants": 1}],
            [{"pnr": "FXXTVG", "party": 3, "infants": 1}],
            flight,
        )
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["changeType"], PARTY_CHANGE)
        self.assertEqual(changes[0]["oldValue"], "2")
        self.assertEqual(changes[0]["newValue"], "3")
        self.assertEqual(_infant_changes(changes, "FXXTVG"), [])


if __name__ == "__main__":
    unittest.main()
