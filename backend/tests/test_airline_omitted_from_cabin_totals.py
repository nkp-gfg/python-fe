"""Cabin totals must keep each airline's latest manifest.

These tests fail while passenger status distribution, the other passenger-list
rollups, and the flight passenger reads select one manifest by flight number
and origin only. A later ingest for another two-character airline, which the
ingest route accepts with no credential, then replaces the earlier carrier in
checked-in, boarded, and revenue totals.

They pass once each carrier's latest list is counted on its own, and an older
list for the same carrier is still ignored. No product code is changed here.
"""

import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

os.environ["SABRE_API_DELAY_SECONDS"] = "0"
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"
os.environ["POSTGRES_URI"] = ""
os.environ["REDIS_URL"] = "redis://127.0.0.1:6399/0"
os.environ["SABRE_CPAID"] = "TEST"
os.environ["SABRE_USERNAME"] = "placeholder-user"
os.environ["SABRE_PASSWORD"] = "placeholder"
os.environ["SABRE_PSEUDO_CITY_CODE"] = "TEST"
os.environ["SABRE_ORGANIZATION"] = "TEST"
os.environ["SABRE_DOMAIN"] = "TEST"

_AIRLINE_RE = re.compile(
    r"<(?:[A-Za-z0-9]+:)?Airline>([^<]+)</(?:[A-Za-z0-9]+:)?Airline>"
)


def _wait_for_a_new_fetch_second():
    """fetchedAt is stored at one-second resolution, so the next ingest must start later."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    deadline = time.time() + 3
    while datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") == stamp:
        if time.time() > deadline:
            break
        time.sleep(0.02)


def _envelope(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap-env:Body>{body}</soap-env:Body>"
        "</soap-env:Envelope>"
    )


def _passenger_list_response(passengers, cabin_counts) -> str:
    pax_xml = []
    for pax in passengers:
        revenue = (
            "<Indicators><Indicator>Revenue</Indicator></Indicators>"
            if pax["revenue"] else ""
        )
        pax_xml.append(
            "<PassengerInfo>"
            "<Name_Details>"
            f"<LastName>{pax['last']}</LastName>"
            f"<FirstName>{pax['first']}</FirstName>"
            "</Name_Details>"
            f"<PNRLocator>{pax['pnr']}</PNRLocator>"
            f"<PassengerID>{pax['id']}</PassengerID>"
            f"<BookingClass>{pax['bookingClass']}</BookingClass>"
            f"<Cabin>{pax['cabin']}</Cabin>"
            "<PassengerType>F</PassengerType>"
            f"{revenue}"
            "<CheckIn_Info>"
            f"<CheckInStatus>{'true' if pax['checkedIn'] else 'false'}</CheckInStatus>"
            "</CheckIn_Info>"
            "<Boarding_Info>"
            f"<BoardStatus>{'true' if pax['boarded'] else 'false'}</BoardStatus>"
            "</Boarding_Info>"
            "</PassengerInfo>"
        )
    cabins = []
    for cabin, count in cabin_counts.items():
        cabins.append(
            "<CabinInfo>"
            f"<Cabin>{cabin}</Cabin>"
            f"<Count>{count}</Count>"
            "<Authorized>100</Authorized>"
            f"<Available>{100 - count}</Available>"
            "</CabinInfo>"
        )
    # An extra child keeps PassengerInfoList a dict when the list itself is empty,
    # which is the shape convert_passenger_list reads.
    return _envelope(
        "<GetPassengerListRS>"
        "<ItineraryInfo>"
        "<Itinerary><Destination>BAH</Destination></Itinerary>"
        f"<CabinInfoList>{''.join(cabins)}<Unused>0</Unused></CabinInfoList>"
        "</ItineraryInfo>"
        "<PassengerInfoList>"
        f"{''.join(pax_xml)}<Unused>0</Unused>"
        "</PassengerInfoList>"
        "</GetPassengerListRS>"
    )


class _SabreStub(ThreadingHTTPServer):
    """Local stand-in for the SOAP endpoint SabreClient posts to.

    Responses follow the envelope and body keys extracted in
    backend/sabre/client.py. Passenger lists vary by the airline element the
    product puts in the request.
    """

    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _SabreHandler)
        self.manifests = {}
        self.passenger_airlines = []

    @property
    def base_url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"

    def response_for(self, action: str, request_xml: str) -> str:
        if action == "SessionCreateRQ":
            return (
                "<soap-env:Envelope xmlns:soap-env=\"http://schemas.xmlsoap.org/soap/envelope/\">"
                "<soap-env:Header><wsse:Security "
                "xmlns:wsse=\"http://schemas.xmlsoap.org/ws/2002/12/secext\">"
                "<wsse:BinarySecurityToken>placeholder-session-token"
                "</wsse:BinarySecurityToken></wsse:Security></soap-env:Header>"
                "<soap-env:Body/></soap-env:Envelope>"
            )
        if action == "SessionCloseRQ":
            return _envelope("<SessionCloseRS/>")
        if action == "ACS_FlightDetailRQ":
            return _envelope(
                "<ns3:ACS_FlightDetailRS>"
                "<Result><Status>Success</Status></Result>"
                "<ItineraryResponseList><ItineraryInfoResponse>"
                "<FlightStatus>OPEN</FlightStatus>"
                "</ItineraryInfoResponse></ItineraryResponseList>"
                "</ns3:ACS_FlightDetailRS>"
            )
        if action == "GetPassengerListRQ":
            match = _AIRLINE_RE.search(request_xml)
            airline = match.group(1) if match else ""
            self.passenger_airlines.append(airline)
            passengers, cabins = self.manifests.get(airline, ([], {}))
            return _passenger_list_response(passengers, cabins)
        if action == "Trip_SearchRQ":
            return _envelope(
                "<Trip_SearchRS><ReservationsList NumberResults=\"0\">"
                "<Unused>0</Unused></ReservationsList></Trip_SearchRS>"
            )
        if action == "Trip_ReportsRQ":
            return _envelope(
                "<Trip_ReportsRS><PassengerList><Unused>0</Unused></PassengerList>"
                "</Trip_ReportsRS>"
            )
        if action == "VerifyFlightDetailsLLSRQ":
            return _envelope(
                "<VerifyFlightDetailsRS>"
                "<ApplicationResults status=\"Incomplete\"/>"
                "</VerifyFlightDetailsRS>"
            )
        return _envelope(f"<UnhandledRS action=\"{action}\"/>")


class _SabreHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        action = (self.headers.get("SOAPAction") or "").strip().strip('"')
        payload = self.server.response_for(action, body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        return


@pytest.fixture(scope="module")
def api():
    from pymongo import MongoClient

    MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=3000).admin.command("ping")
    MongoClient(os.environ["MONGODB_URI"]).drop_database("falconeye")

    server = _SabreStub()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    os.environ["SABRE_BASE_URL"] = server.base_url

    from backend.api.main import app
    from starlette.testclient import TestClient

    with TestClient(app) as client:
        yield client, server
    server.shutdown()


def _pax(pnr, last, first, pid, cabin, checked_in, boarded, revenue):
    return {
        "pnr": pnr,
        "last": last,
        "first": first,
        "id": pid,
        "cabin": cabin,
        "bookingClass": cabin,
        "checkedIn": checked_in,
        "boarded": boarded,
        "revenue": revenue,
    }


def _ingest(client, server, airline, flight_number, departure_date, passengers, cabins):
    server.manifests[airline] = (passengers, cabins)
    response = client.post(
        "/flights/ingest",
        json={
            "airline": airline,
            "flightNumber": flight_number,
            "origin": "BAH",
            "departureDate": departure_date,
            "departureDateTime": f"{departure_date}T10:00:00",
        },
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    sent = {name.lower() for name in response.request.headers}
    assert "authorization" not in sent
    return response.json()


def _stored_passengers(departure_date, airline):
    from backend.api.database import get_db

    docs = list(
        get_db()["passenger_list"]
        .find({"departureDate": departure_date, "airline": airline})
        .sort("fetchedAt", -1)
    )
    assert docs, f"no passenger_list stored for {airline} {departure_date}"
    return docs[0]


def _mongo_value(rows, field):
    for row in rows:
        if row["field"] == field:
            return row["mongoValue"]
    raise AssertionError(f"{field} missing from {rows}")


def test_later_carrier_replaces_checked_in_boarded_and_revenue_totals(api):
    """A later other airline must not erase the replaced carrier's cabin totals.

    Gulf Air is ingested twice. Only its second manifest counts. A later BA
    ingest of the same flight number, origin, and date is stored from the
    Sabre passenger-list body and must be counted in addition to that second
    Gulf Air manifest.
    """
    client, server = api
    departure_date = "2026-11-29"
    flight_number = "2057"
    server.passenger_airlines.clear()

    _ingest(
        client, server, "GF", flight_number, departure_date,
        [
            _pax("GFOLD1", "OLDONE", "A", "1", "Y", True, True, True),
            _pax("GFOLD2", "OLDTWO", "B", "2", "Y", True, True, True),
        ],
        {"Y": 2},
    )
    _wait_for_a_new_fetch_second()
    _ingest(
        client, server, "GF", flight_number, departure_date,
        [
            _pax("GF1001", "HASSAN", "ALI", "11", "Y", True, True, True),
            _pax("GF1002", "KARIM", "SARA", "12", "Y", True, True, True),
            _pax("GF1003", "NOOR", "OMAR", "13", "Y", True, True, True),
        ],
        {"Y": 3},
    )
    _wait_for_a_new_fetch_second()
    _ingest(
        client, server, "BA", flight_number, departure_date,
        [
            _pax("BA9001", "SMITH", "JANE", "90", "J", False, False, False),
        ],
        {"J": 1},
    )

    assert server.passenger_airlines[:4] == ["GF", "GF", "GF", "GF"]
    assert "BA" in server.passenger_airlines
    latest_gf = _stored_passengers(departure_date, "GF")
    latest_ba = _stored_passengers(departure_date, "BA")
    assert [p["pnr"] for p in latest_gf["passengers"]] == ["GF1001", "GF1002", "GF1003"]
    assert [p["pnr"] for p in latest_ba["passengers"]] == ["BA9001"]
    assert latest_ba["fetchedAt"] > latest_gf["fetchedAt"]

    distribution = client.get(
        "/compare/status-distribution", params={"date": departure_date}
    )
    assert distribution.status_code == 200, distribution.text
    cabins = distribution.json()["byCabin"]
    assert distribution.json()["grandTotal"] == 4
    assert cabins["Y"] == {
        "total": 3, "checkedIn": 3, "boarded": 3, "revenue": 3, "flights": 1,
    }
    assert cabins["J"] == {
        "total": 1, "checkedIn": 0, "boarded": 0, "revenue": 0, "flights": 1,
    }

    passengers = client.get("/compare/passengers", params={"date": departure_date})
    assert passengers.status_code == 200, passengers.text
    passenger_body = passengers.json()
    assert passenger_body["summary"]["totalPax"] == 4
    flight_row = next(
        row for row in passenger_body["flights"] if row["flightNumber"] == flight_number
    )
    assert flight_row["checkedIn"] == 3
    assert flight_row["boarded"] == 3
    assert flight_row["totalPax"] == 4

    mismatches = client.get("/compare/pnr-mismatches", params={"date": departure_date})
    assert mismatches.status_code == 200, mismatches.text
    pnrs = set()
    for flight in mismatches.json()["flights"]:
        pnrs.update(flight.get("inPaxNotReservations") or [])
    assert pnrs == {"GF1001", "GF1002", "GF1003", "BA9001"}

    analytics = client.get(
        "/analytics/network",
        params={"date_from": departure_date, "date_to": departure_date},
    )
    assert analytics.status_code == 200, analytics.text
    analytics_body = analytics.json()
    assert analytics_body["overview"]["totalPassengers"] == 4
    assert analytics_body["overview"]["totalSouls"] == 4
    assert analytics_body["overview"]["economyPassengers"] == 3
    assert analytics_body["overview"]["businessPassengers"] == 1
    assert analytics_body["operationalRates"]["totalPassengers"] == 4
    assert analytics_body["operationalRates"]["checkedIn"] == 3
    assert analytics_body["operationalRates"]["boarded"] == 3
    assert analytics_body["operationalRates"]["revenue"] == 3
    route = next(
        row for row in analytics_body["routePerformance"] if row["origin"] == "BAH"
    )
    assert route["totalPassengers"] == 4
    assert route["flightCount"] == 2
    class_counts = {
        (row["cabin"], row["bookingClass"]): row["count"]
        for row in analytics_body["bookingClassDistribution"]
    }
    assert class_counts[("Y", "Y")] == 3
    assert class_counts[("J", "J")] == 1
    trend = next(
        row for row in analytics_body["dailyTrends"] if row["date"] == departure_date
    )
    assert trend["passengers"] == 4

    listed = client.get(
        f"/flights/{flight_number}/passengers",
        params={"origin": "BAH", "date": departure_date},
    )
    assert listed.status_code == 200, listed.text
    listed_pnrs = {pax["pnr"] for pax in listed.json()["passengers"]}
    assert {"GF1001", "GF1002", "GF1003"} <= listed_pnrs

    summary = client.get(
        f"/flights/{flight_number}/passengers/summary",
        params={"origin": "BAH", "date": departure_date},
    )
    assert summary.status_code == 200, summary.text
    summary_body = summary.json()
    assert summary_body["totalPassengers"] >= 3
    assert summary_body["checkedIn"] >= 3
    assert summary_body["boarded"] >= 3
    assert summary_body["revenue"] >= 3
    assert summary_body["cabinBreakdown"]["Y"]["total"] >= 3

    dashboard = client.get(
        f"/flights/{flight_number}/dashboard",
        params={"origin": "BAH", "date": departure_date},
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["overview"]["manifestRecords"] >= 3
    assert dashboard.json()["overview"]["economySouls"] >= 3

    audit = client.get(
        f"/flights/{flight_number}/audit",
        params={"origin": "BAH", "date": departure_date},
    )
    assert audit.status_code == 200, audit.text
    assert audit.json()["fetchedAt"] == latest_gf["fetchedAt"]

    compared = client.get(
        f"/data-audit/{flight_number}/passengers",
        params={"origin": "BAH", "date": departure_date},
    )
    assert compared.status_code == 200, compared.text
    rows = compared.json()["rows"]
    assert int(_mongo_value(rows, "Total Passengers")) >= 3
    assert int(_mongo_value(rows, "Boarded")) >= 3
    assert int(_mongo_value(rows, "Revenue Passengers")) >= 3
    assert int(_mongo_value(rows, "Economy Count")) >= 3


def test_later_empty_manifest_does_not_zero_the_replaced_carrier(api):
    """An empty later passenger-list body must not make the earlier flight look empty."""
    client, server = api
    departure_date = "2026-11-28"
    flight_number = "2058"

    _ingest(
        client, server, "GF", flight_number, departure_date,
        [
            _pax("GF2001", "YUSUF", "HANA", "21", "Y", True, True, True),
            _pax("GF2002", "FADHIL", "LAYLA", "22", "Y", True, True, True),
        ],
        {"Y": 2},
    )
    _wait_for_a_new_fetch_second()
    _ingest(client, server, "XX", flight_number, departure_date, [], {})

    latest_gf = _stored_passengers(departure_date, "GF")
    latest_xx = _stored_passengers(departure_date, "XX")
    assert latest_xx["passengers"] == []
    assert latest_xx["fetchedAt"] > latest_gf["fetchedAt"]

    distribution = client.get(
        "/compare/status-distribution", params={"date": departure_date}
    )
    assert distribution.status_code == 200, distribution.text
    body = distribution.json()
    assert body["grandTotal"] == 2
    assert body["byCabin"]["Y"]["total"] == 2
    assert body["byCabin"]["Y"]["checkedIn"] == 2
    assert body["byCabin"]["Y"]["boarded"] == 2
    assert body["byCabin"]["Y"]["revenue"] == 2

    passengers = client.get("/compare/passengers", params={"date": departure_date})
    assert passengers.status_code == 200, passengers.text
    assert passengers.json()["summary"]["totalPax"] == 2
    assert passengers.json()["flights"][0]["checkedIn"] == 2
    assert passengers.json()["flights"][0]["boarded"] == 2

    mismatches = client.get("/compare/pnr-mismatches", params={"date": departure_date})
    assert mismatches.status_code == 200, mismatches.text
    pnrs = set()
    for flight in mismatches.json()["flights"]:
        pnrs.update(flight.get("inPaxNotReservations") or [])
    assert pnrs == {"GF2001", "GF2002"}

    analytics = client.get(
        "/analytics/network",
        params={"date_from": departure_date, "date_to": departure_date},
    )
    assert analytics.status_code == 200, analytics.text
    analytics_body = analytics.json()
    assert analytics_body["overview"]["totalPassengers"] == 2
    assert analytics_body["overview"]["economyPassengers"] == 2
    assert analytics_body["operationalRates"]["totalPassengers"] == 2
    assert analytics_body["operationalRates"]["checkedIn"] == 2
    assert analytics_body["operationalRates"]["boarded"] == 2
    assert analytics_body["operationalRates"]["revenue"] == 2

    summary = client.get(
        f"/flights/{flight_number}/passengers/summary",
        params={"origin": "BAH", "date": departure_date},
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()["totalPassengers"] >= 2
    assert summary.json()["checkedIn"] >= 2
    assert summary.json()["revenue"] >= 2

    dashboard = client.get(
        f"/flights/{flight_number}/dashboard",
        params={"origin": "BAH", "date": departure_date},
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["overview"]["manifestRecords"] >= 2
