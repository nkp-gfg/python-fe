"""Cabin non-revenue totals must include Sabre's through count.

These tests fail while convert_flight_status keeps only NonRevenueLocal.
They pass once each cabin stores NonRevenueLocal and NonRevenueThru
separately and sets nonRevenue to their sum, and once flight-status
comparison reports a through-count change the way it already reports
booked and on-board changes.
"""

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes import flights as flights_routes
from backend.feeder.converter import convert_flight_status
from backend.feeder.differ import diff_flight_status
from backend.sabre.client import SabreClient


def _cabin_xml(class_of_service, *, local_nr, thru_nr, include_thru_element=True):
    thru_line = (
        f"<NonRevenueThru>{thru_nr}</NonRevenueThru>"
        if include_thru_element
        else ""
    )
    return f"""<PassengerCounts classOfService="{class_of_service}">
        <Authorized>180</Authorized>
        <Booked>40</Booked>
        <Available>140</Available>
        <Thru>9</Thru>
        <Local>31</Local>
        <NonRevenueLocal>{local_nr}</NonRevenueLocal>
        {thru_line}
        <TotalOnBoard>36</TotalOnBoard>
        <TotalBoardingPassIssued>36</TotalBoardingPassIssued>
      </PassengerCounts>"""


def _flight_detail_soap(*cabin_blocks):
    """SOAP body shaped like the committed ACS_FlightDetailRS samples.

    No session token is included. The counts are the only payload that matters.
    """
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <ns3:ACS_FlightDetailRS xmlns:ns3="http://services.sabre.com/ACS/BSO/flightDetail/v3">
      <ItineraryResponseList>
        <ItineraryInfoResponse>
          <Airline>GF</Airline>
          <Flight>2057</Flight>
          <Origin>BOM</Origin>
          <ScheduledDepartureDate>2026-03-19</ScheduledDepartureDate>
          <FlightStatus>OPENCI</FlightStatus>
          <DepartureGate>B12</DepartureGate>
        </ItineraryInfoResponse>
      </ItineraryResponseList>
      {''.join(cabin_blocks)}
    </ns3:ACS_FlightDetailRS>
  </soap-env:Body>
</soap-env:Envelope>"""


def _parsed_body(xml_text):
    """Same parse and body extract get_flight_status uses before conversion."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(None, parsed, "ns3:ACS_FlightDetailRS")


def _convert(xml_text, flight_number="2057", origin="BOM", departure_date="2026-03-19"):
    raw = _parsed_body(xml_text)
    return convert_flight_status(raw, "GF", flight_number, origin, departure_date)


def _assert_non_revenue(cabin, local_nr, thru_nr):
    assert "nonRevenueLocal" in cabin, cabin
    assert "nonRevenueThru" in cabin, cabin
    assert cabin["nonRevenueLocal"] == local_nr, cabin
    assert cabin["nonRevenueThru"] == thru_nr, cabin
    assert cabin["nonRevenue"] == local_nr + thru_nr, cabin


class _FakeColl:
    def __init__(self, name, db):
        self.name = name
        self.db = db

    def find_one(self, query, sort=None):
        if self.name == "flight_status":
            return copy.deepcopy(self.db.status_doc)
        if self.name == "snapshots":
            return copy.deepcopy(self.db.snapshot)
        return None

    def aggregate(self, pipeline, allowDiskUse=False):
        if self.name != "flight_status" or not self.db.status_doc:
            return []
        doc = copy.deepcopy(self.db.status_doc)
        doc.pop("_raw", None)
        return [{
            "_id": {
                "airline": doc.get("airline", "GF"),
                "flightNumber": doc.get("flightNumber"),
                "origin": doc.get("origin", ""),
                "departureDate": doc.get("departureDate", ""),
            },
            "doc": doc,
        }]

    def find(self, query, projection=None):
        return []


class _FakeDB:
    def __init__(self, status_doc=None, snapshot=None):
        self.status_doc = status_doc
        self.snapshot = snapshot

    def __getitem__(self, name):
        return _FakeColl(name, self)


class NonRevenueThruTests(unittest.TestCase):
    def test_multi_cabin_soap_sums_local_and_through_non_revenue(self):
        xml_text = _flight_detail_soap(
            _cabin_xml("Y", local_nr=2, thru_nr=4),
            _cabin_xml("J", local_nr=0, thru_nr=3),
        )
        raw = _parsed_body(xml_text)
        counts = raw["PassengerCounts"]
        self.assertIsInstance(counts, list)
        self.assertEqual(counts[0]["NonRevenueThru"], "4")
        self.assertEqual(counts[1]["NonRevenueThru"], "3")

        doc = convert_flight_status(raw, "GF", "2057", "BOM", "2026-03-19")
        _assert_non_revenue(doc["passengerCounts"]["Y"], 2, 4)
        _assert_non_revenue(doc["passengerCounts"]["J"], 0, 3)

    def test_single_cabin_element_still_includes_through_count(self):
        xml_text = _flight_detail_soap(_cabin_xml("Y", local_nr=0, thru_nr=5))
        raw = _parsed_body(xml_text)
        self.assertIsInstance(raw["PassengerCounts"], dict)
        self.assertEqual(raw["PassengerCounts"]["NonRevenueThru"], "5")

        doc = _convert(xml_text)
        _assert_non_revenue(doc["passengerCounts"]["Y"], 0, 5)

    def test_missing_through_element_counts_as_zero(self):
        xml_text = _flight_detail_soap(
            _cabin_xml("Y", local_nr=3, thru_nr=0, include_thru_element=False)
        )
        doc = _convert(xml_text)
        _assert_non_revenue(doc["passengerCounts"]["Y"], 3, 0)

    def test_status_route_returns_combined_cabin_non_revenue(self):
        doc = _convert(_flight_detail_soap(_cabin_xml("Y", local_nr=1, thru_nr=6)))
        db = _FakeDB(
            status_doc=doc,
            snapshot={
                "data": doc,
                "sequenceNumber": 1,
                "capturedAt": "2026-03-19T00:00:00Z",
            },
        )
        original = flights_routes.get_db
        flights_routes.get_db = lambda: db
        try:
            latest = flights_routes.get_flight_status("2057", origin="BOM", date="2026-03-19")
            historical = flights_routes.get_flight_status(
                "2057",
                origin="BOM",
                date="2026-03-19",
                snapshot_sequence=1,
            )
        finally:
            flights_routes.get_db = original

        self.assertNotIn("_raw", latest)
        _assert_non_revenue(latest["passengerCounts"]["Y"], 1, 6)
        _assert_non_revenue(historical["passengerCounts"]["Y"], 1, 6)

    def test_flight_list_returns_combined_cabin_non_revenue(self):
        doc = _convert(_flight_detail_soap(
            _cabin_xml("Y", local_nr=2, thru_nr=4),
            _cabin_xml("J", local_nr=0, thru_nr=3),
        ))
        db = _FakeDB(status_doc=doc)
        original = flights_routes.get_db
        flights_routes.get_db = lambda: db
        try:
            listed = flights_routes.list_flights(date="2026-03-19")
        finally:
            flights_routes.get_db = original

        self.assertEqual(len(listed), 1)
        counts = listed[0]["passengerCounts"]
        _assert_non_revenue(counts["Y"], 2, 4)
        _assert_non_revenue(counts["J"], 0, 3)

    def test_status_diff_reports_through_non_revenue_change(self):
        before_doc = _convert(_flight_detail_soap(_cabin_xml("Y", local_nr=2, thru_nr=0)))
        after_doc = _convert(_flight_detail_soap(_cabin_xml("Y", local_nr=2, thru_nr=4)))
        flight_info = {
            "flightNumber": "2057",
            "origin": "BOM",
            "departureDate": "2026-03-19",
        }
        changes = diff_flight_status(
            {"snapshotId": "snap-before", "data": before_doc},
            {"snapshotId": "snap-after", "data": after_doc},
            flight_info,
        )
        counted = [
            change for change in changes
            if change.get("changeType") == "COUNT_CHANGE"
            and change.get("field", "").startswith("passengerCounts.Y.")
            and "nonRevenue" in change.get("field", "")
        ]
        self.assertTrue(counted, changes)
        matched = False
        for change in counted:
            old = int(change["oldValue"])
            new = int(change["newValue"])
            field = change["field"]
            if field == "passengerCounts.Y.nonRevenue" and old == 2 and new == 6:
                matched = True
            if field == "passengerCounts.Y.nonRevenueThru" and old == 0 and new == 4:
                matched = True
        self.assertTrue(matched, counted)


if __name__ == "__main__":
    unittest.main()
