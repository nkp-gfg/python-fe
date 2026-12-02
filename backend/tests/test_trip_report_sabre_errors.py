"""Trip report errors must not become a completed offload of zero.

These tests fail while Sabre Trip_ReportsRS bodies that contain Errors are
stored as cancelledCount 0 and everBookedCount 0 and shown as an available
offload. They pass once that response is marked failed and is not inserted.

Run:
    python -m unittest backend.tests.test_trip_report_sabre_errors
"""

import copy
import os
import sys
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

# Placeholders only. SabreClient reads these names at construction; the test
# never sends them to a network.
os.environ.setdefault("SABRE_BASE_URL", "https://sabre.invalid")
os.environ.setdefault("SABRE_CPAID", "GF")
os.environ.setdefault("SABRE_USERNAME", "placeholder-user")
os.environ.setdefault("SABRE_PASSWORD", "placeholder-password")
os.environ.setdefault("SABRE_PSEUDO_CITY_CODE", "XXX")
os.environ.setdefault("SABRE_ORGANIZATION", "GF")
os.environ.setdefault("SABRE_DOMAIN", "GF")

from fastapi import HTTPException

from backend.api.routes.flights import (
    _dashboard_cache,
    get_flight_dashboard,
    get_flight_tree,
)
from backend.api.routes.ingestion import SabreIngestRequest, ingest_flight
from backend.feeder import storage
from backend.feeder.runner import run_feeder
from backend.sabre.client import SabreClient


# SOAP envelope prefix taken from a captured Sabre response. The client looks
# up soap-env:Envelope / soap-env:Body and then Trip_ReportsRS.
def _envelope(body_xml):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap-env:Header>"
        '<eb:MessageHeader xmlns:eb="http://www.ebxml.org/namespaces/messageHeader" '
        'eb:version="1.0" soap-env:mustUnderstand="1">'
        "<eb:Action>Trip_ReportsRQ</eb:Action>"
        "</eb:MessageHeader>"
        "</soap-env:Header>"
        "<soap-env:Body>"
        f"{body_xml}"
        "</soap-env:Body>"
        "</soap-env:Envelope>"
    )


# Trip Reports user guide, authentication-error sample. The body is only Errors.
AUTH_ERROR_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="x.x.x">
<Errors>
<Error ErrorCode="301405" Severity="MODERATE" ErrorMessage="AUTHENTICATION ERROR"/>
</Errors>
</Trip_ReportsRS>"""

# Same element shape as the guide sample, with the flight-not-found code from
# the same error table. An ingest caller chooses the flight number and date.
FLIGHT_NOT_FOUND_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Errors>
<Error ErrorCode="301411" Severity="MODERATE" ErrorMessage="FLIGHT NOT FOUND"/>
</Errors>
</Trip_ReportsRS>"""

# TR_CommonTypes BaseTripResponse allows several Error children, and each Error
# may carry ErrorInfo/Message instead of the ErrorMessage attribute.
MULTI_ERROR_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Errors>
<Error ErrorCode="301411" Severity="MODERATE" ErrorMessage="FLIGHT NOT FOUND"/>
<Error ErrorCode="301404" Severity="MODERATE" ErrorMessage="INVALID FLIGHT NUMBER"/>
</Errors>
</Trip_ReportsRS>"""

ERROR_INFO_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Errors>
<Error>
<ErrorInfo><Message>FLIGHT NOT FOUND</Message></ErrorInfo>
</Error>
</Errors>
</Trip_ReportsRS>"""

# Success must not hide an Errors element.
SUCCESS_AND_ERROR_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Success>Success</Success>
<Errors>
<Error ErrorCode="301405" Severity="MODERATE" ErrorMessage="AUTHENTICATION ERROR"/>
</Errors>
</Trip_ReportsRS>"""

# Errors together with a passenger the converter already understands. The
# passenger must not be stored as a finished report.
ERROR_WITH_PASSENGER_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Errors>
<Error ErrorCode="301401" Severity="MODERATE" ErrorMessage="UNKNOWN REPORTS ERROR"/>
</Errors>
<PassengerList>
<Passenger>
<LastName>SMITH</LastName>
<FirstName>JOHN</FirstName>
<PNRLocator>ABC123</PNRLocator>
</Passenger>
</PassengerList>
</Trip_ReportsRS>"""

PASSENGER_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Success>Success</Success>
<PassengerList>
<Passenger>
<LastName>REMOVED</LastName>
<FirstName>B</FirstName>
<PNRLocator>CANC01</PNRLocator>
</Passenger>
</PassengerList>
</Trip_ReportsRS>"""

EVER_BOOKED_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Success>Success</Success>
<PassengerList>
<Passenger>
<LastName>MISSING</LastName>
<FirstName>C</FirstName>
<PNRLocator>NOSH01</PNRLocator>
</Passenger>
</PassengerList>
</Trip_ReportsRS>"""

# No Errors element and no passengers: a real empty report.
EMPTY_SUCCESS_BODY = """<Trip_ReportsRS xmlns="http://webservices.sabre.com/triprecord" Version="1.3.0">
<Success>Success</Success>
</Trip_ReportsRS>"""

# User guide invalid-security-token sample. This is a SOAP Fault, not Errors.
FAULT_BODY = """<soap-env:Fault>
<faultcode>soap-env:Client.InvalidSecurityToken</faultcode>
<faultstring>Invalid or Expired binary security token</faultstring>
<detail>
<StackTrace>com.sabre.universalservices.base.session.SessionException: errors.session.USG_INVALID_SECURITY_TOKEN</StackTrace>
</detail>
</soap-env:Fault>"""

SESSION_XML = _envelope(
    "<SessionCreateRS>"
    '<wsse:Security xmlns:wsse="http://schemas.xmlsoap.org/ws/2002/12/secext">'
    "<wsse:BinarySecurityToken>PLACEHOLDER-SESSION-TOKEN</wsse:BinarySecurityToken>"
    "</wsse:Security>"
    "</SessionCreateRS>"
)


class _Response:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


class _InsertResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, key, direction=None):
        if isinstance(key, list):
            specs = list(key)
        else:
            specs = [(key, direction)]
        for field, way in reversed(specs):
            self._docs.sort(
                key=lambda doc, name=field: _sort_value(doc.get(name)),
                reverse=way < 0,
            )
        return self

    def limit(self, count):
        self._docs = self._docs[:count]
        return self

    def __iter__(self):
        return iter(self._docs)


def _sort_value(value):
    if value is None:
        return ""
    return value


def _matches(doc, query):
    for key, expected in (query or {}).items():
        if doc.get(key) != expected:
            return False
    return True


def _project(doc, projection):
    if not projection:
        return doc
    included = {key for key, flag in projection.items() if flag}
    included.add("_id")
    return {key: value for key, value in doc.items() if key in included}


class MemoryCollection:
    """Just enough of a Mongo collection for insert and latest-document reads."""

    def __init__(self):
        self.docs = []
        self.inserted = []
        self._next_id = 1

    def insert_one(self, doc):
        stored = copy.deepcopy(doc)
        stored["_id"] = self._next_id
        self._next_id += 1
        self.docs.append(stored)
        self.inserted.append(copy.deepcopy(stored))
        return _InsertResult(stored["_id"])

    def find_one(self, query=None, projection=None, sort=None):
        matches = [copy.deepcopy(doc) for doc in self.docs if _matches(doc, query)]
        if sort:
            for field, way in reversed(sort):
                matches.sort(
                    key=lambda doc, name=field: _sort_value(doc.get(name)),
                    reverse=way < 0,
                )
        if not matches:
            return None
        return _project(matches[0], projection)

    def find(self, query=None, projection=None):
        docs = [
            _project(copy.deepcopy(doc), projection)
            for doc in self.docs
            if _matches(doc, query)
        ]
        return _Cursor(docs)


class MemoryDB:
    def __init__(self):
        self._collections = {}

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = MemoryCollection()
        return self._collections[name]


class TripReportErrorTests(unittest.TestCase):
    def setUp(self):
        self.db = MemoryDB()
        storage.init_db(self.db)
        self._previous_delay = SabreClient.API_CALL_DELAY
        SabreClient.API_CALL_DELAY = 0
        _dashboard_cache.clear()
        self._post_patch = mock.patch(
            "backend.sabre.client.requests.post",
            side_effect=self._post,
        )
        self._db_patch = mock.patch(
            "backend.api.routes.flights.get_db",
            return_value=self.db,
        )
        self._post_patch.start()
        self._db_patch.start()
        self.mlx_body = AUTH_ERROR_BODY
        self.mlc_body = AUTH_ERROR_BODY
        self.addCleanup(self._post_patch.stop)
        self.addCleanup(self._db_patch.stop)
        self.addCleanup(_dashboard_cache.clear)
        self.addCleanup(self._restore_delay)
        self.addCleanup(self._release_db)

    def _restore_delay(self):
        SabreClient.API_CALL_DELAY = self._previous_delay

    def _release_db(self):
        storage._db = None
        storage._owns_connection = False

    def _post(self, url, data=None, headers=None, timeout=None):
        action = (headers or {}).get("SOAPAction", "")
        body = data.decode() if isinstance(data, bytes) else (data or "")
        if action == "SessionCreateRQ":
            return _Response(SESSION_XML)
        if action == "SessionCloseRQ":
            return _Response(_envelope("<SessionCloseRS/>"))
        if action == "Trip_ReportsRQ":
            if "<ReportName>MLX</ReportName>" in body:
                return _Response(_envelope(self.mlx_body))
            if "<ReportName>MLC</ReportName>" in body:
                return _Response(_envelope(self.mlc_body))
        return _Response(_envelope(FAULT_BODY))

    def _seed_manifest(self, flight_number):
        self.db["flight_status"].insert_one({
            "airline": "GF",
            "flightNumber": flight_number,
            "origin": "BAH",
            "departureDate": "2026-03-19",
            "fetchedAt": "2026-03-19T00:00:00Z",
            "status": "FINAL",
            "legs": [],
        })
        self.db["passenger_list"].insert_one({
            "airline": "GF",
            "flightNumber": flight_number,
            "origin": "BAH",
            "departureDate": "2026-03-19",
            "fetchedAt": "2026-03-19T00:00:00Z",
            "totalPassengers": 1,
            "passengers": [{
                "pnr": "KEEP01",
                "lastName": "ONSITE",
                "firstName": "A",
                "cabin": "Y",
                "isCheckedIn": True,
                "isBoarded": True,
                "isRevenue": True,
                "passengerType": "F",
                "editCodes": [],
            }],
        })

    def _seed_prior_report(self, flight_number):
        self.db["trip_reports"].insert_one({
            "airline": "GF",
            "flightNumber": flight_number,
            "origin": "BAH",
            "departureDate": "2026-03-19",
            "fetchedAt": "2026-03-19T00:00:00Z",
            "cancelledPassengers": [{
                "pnr": "CANC01",
                "lastName": "REMOVED",
                "firstName": "B",
            }],
            "cancelledCount": 1,
            "everBookedPassengers": [{
                "pnr": "NOSH01",
                "lastName": "MISSING",
                "firstName": "C",
            }],
            "everBookedCount": 1,
        })

    def _payload(self, flight_number):
        return {
            "airline": "GF",
            "flightNumber": flight_number,
            "origin": "BAH",
            "departureDate": "2026-03-19",
            "departureDateTime": "2026-03-19T08:00:00",
        }

    def _trip_inserts(self):
        # The seed insert is first when a prior report exists. Ignore that one
        # by comparing against inserts made after seeding; callers snapshot the
        # count themselves.
        return self.db["trip_reports"].inserted

    def _run(self, flight_number):
        before = len(self._trip_inserts())
        result = run_feeder([self._payload(flight_number)])
        new_inserts = self._trip_inserts()[before:]
        flight = result["results"][0]
        return flight, new_inserts

    def _dashboard(self, flight_number):
        _dashboard_cache.clear()
        dashboard = get_flight_dashboard(
            flight_number, origin="BAH", date="2026-03-19", snapshot_sequence=None,
        )
        _dashboard_cache.clear()
        tree = get_flight_tree(
            flight_number, origin="BAH", date="2026-03-19", snapshot_sequence=None,
        )
        others = dashboard["stateSummary"]["others"]
        cards = {card["id"]: card for card in tree["statusCards"]}
        return others, cards

    def _assert_rejected(self, flight_number, seed_prior):
        self._seed_manifest(flight_number)
        if seed_prior:
            self._seed_prior_report(flight_number)
        flight, new_inserts = self._run(flight_number)
        trip = flight["apis"]["tripReports"]
        self.assertEqual(trip.get("status"), "error", trip)
        self.assertNotIn("cancelledCount", trip)
        self.assertNotIn("everBookedCount", trip)
        self.assertEqual(
            new_inserts,
            [],
            "an Errors response was inserted into trip_reports",
        )
        others, cards = self._dashboard(flight_number)
        if seed_prior:
            self.assertTrue(others["offloadedAvailable"])
            self.assertEqual(others["offloaded"], 1)
            self.assertTrue(others["noShowAvailable"])
            self.assertEqual(others["noShow"], 1)
            self.assertEqual(cards["offloaded"]["value"], 1)
            self.assertEqual(cards["offloaded"]["subLabel"], "MLX report")
            self.assertEqual(cards["noShow"]["value"], 1)
            self.assertEqual(cards["noShow"]["subLabel"], "MLC vs manifest")
        else:
            self.assertFalse(others["offloadedAvailable"])
            self.assertIsNone(others["offloaded"])
            self.assertFalse(others["noShowAvailable"])
            self.assertIsNone(others["noShow"])
            self.assertNotEqual(cards["offloaded"]["subLabel"], "MLX report")
            self.assertNotEqual(cards["noShow"]["subLabel"], "MLC vs manifest")

    def test_authentication_error_does_not_replace_a_real_offload(self):
        self.mlx_body = AUTH_ERROR_BODY
        self.mlc_body = AUTH_ERROR_BODY
        self._assert_rejected("2057", seed_prior=True)

    def test_authentication_error_is_not_a_completed_zero_offload(self):
        self.mlx_body = AUTH_ERROR_BODY
        self.mlc_body = AUTH_ERROR_BODY
        self._assert_rejected("2058", seed_prior=False)

    def test_flight_not_found_error_is_not_stored(self):
        self.mlx_body = FLIGHT_NOT_FOUND_BODY
        self.mlc_body = FLIGHT_NOT_FOUND_BODY
        self._assert_rejected("2059", seed_prior=True)

    def test_repeated_error_elements_are_not_stored(self):
        self.mlx_body = MULTI_ERROR_BODY
        self.mlc_body = MULTI_ERROR_BODY
        self._assert_rejected("2060", seed_prior=False)

    def test_error_info_message_is_not_stored(self):
        self.mlx_body = ERROR_INFO_BODY
        self.mlc_body = ERROR_INFO_BODY
        self._assert_rejected("2061", seed_prior=False)

    def test_success_element_does_not_override_errors(self):
        self.mlx_body = SUCCESS_AND_ERROR_BODY
        self.mlc_body = SUCCESS_AND_ERROR_BODY
        self._assert_rejected("2062", seed_prior=True)

    def test_passengers_alongside_errors_are_not_stored(self):
        self.mlx_body = ERROR_WITH_PASSENGER_BODY
        self.mlc_body = ERROR_WITH_PASSENGER_BODY
        self._assert_rejected("2063", seed_prior=True)

    def test_mlx_error_does_not_store_a_zero_cancelled_count(self):
        self.mlx_body = AUTH_ERROR_BODY
        self.mlc_body = EVER_BOOKED_BODY
        self._assert_rejected("2064", seed_prior=True)

    def test_mlc_error_does_not_store_a_zero_ever_booked_count(self):
        self.mlx_body = PASSENGER_BODY
        self.mlc_body = FLIGHT_NOT_FOUND_BODY
        self._assert_rejected("2065", seed_prior=True)

    def test_empty_report_without_errors_stays_a_zero_offload(self):
        self.mlx_body = EMPTY_SUCCESS_BODY
        self.mlc_body = EMPTY_SUCCESS_BODY
        flight_number = "2066"
        self._seed_manifest(flight_number)
        flight, new_inserts = self._run(flight_number)
        trip = flight["apis"]["tripReports"]
        self.assertEqual(trip.get("status"), "success", trip)
        self.assertEqual(trip.get("cancelledCount"), 0)
        self.assertEqual(trip.get("everBookedCount"), 0)
        self.assertEqual(len(new_inserts), 1)
        self.assertEqual(new_inserts[0]["cancelledPassengers"], [])
        self.assertEqual(new_inserts[0]["everBookedPassengers"], [])
        others, cards = self._dashboard(flight_number)
        self.assertTrue(others["offloadedAvailable"])
        self.assertEqual(others["offloaded"], 0)
        self.assertTrue(others["noShowAvailable"])
        self.assertEqual(others["noShow"], 0)
        self.assertEqual(cards["offloaded"]["value"], 0)
        self.assertEqual(cards["offloaded"]["subLabel"], "MLX report")

    def test_passenger_report_without_errors_is_stored(self):
        self.mlx_body = PASSENGER_BODY
        self.mlc_body = EVER_BOOKED_BODY
        flight_number = "2067"
        self._seed_manifest(flight_number)
        flight, new_inserts = self._run(flight_number)
        trip = flight["apis"]["tripReports"]
        self.assertEqual(trip.get("status"), "success", trip)
        self.assertEqual(trip.get("cancelledCount"), 1)
        self.assertEqual(trip.get("everBookedCount"), 1)
        self.assertEqual(len(new_inserts), 1)
        self.assertEqual(new_inserts[0]["cancelledPassengers"][0]["pnr"], "CANC01")
        self.assertEqual(new_inserts[0]["everBookedPassengers"][0]["pnr"], "NOSH01")
        others, cards = self._dashboard(flight_number)
        self.assertEqual(others["offloaded"], 1)
        self.assertTrue(others["offloadedAvailable"])
        self.assertEqual(others["noShow"], 1)
        self.assertTrue(others["noShowAvailable"])
        self.assertEqual(cards["offloaded"]["value"], 1)
        self.assertEqual(cards["noShow"]["value"], 1)

    def test_soap_fault_is_not_stored_as_an_offload(self):
        self.mlx_body = FAULT_BODY
        self.mlc_body = FAULT_BODY
        self._assert_rejected("2068", seed_prior=True)

    def test_ingest_endpoint_does_not_persist_an_error_report(self):
        self.mlx_body = AUTH_ERROR_BODY
        self.mlc_body = AUTH_ERROR_BODY
        flight_number = "2069"
        self._seed_manifest(flight_number)
        self._seed_prior_report(flight_number)
        before = len(self._trip_inserts())
        request = SabreIngestRequest(
            airline="GF",
            flightNumber=flight_number,
            origin="BAH",
            departureDate=date(2026, 3, 19),
            departureDateTime=datetime(2026, 3, 19, 8, 0, 0),
        )
        import asyncio
        with self.assertRaises(HTTPException) as caught:
            asyncio.run(ingest_flight(request))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self._trip_inserts()[before:], [])
        others, _cards = self._dashboard(flight_number)
        self.assertEqual(others["offloaded"], 1)
        self.assertTrue(others["offloadedAvailable"])


if __name__ == "__main__":
    unittest.main()
