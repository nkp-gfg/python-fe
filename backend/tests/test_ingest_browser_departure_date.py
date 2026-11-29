"""Propagation of an ingest departure date into Sabre requests and stored flights.

The flight-board ingest panel can submit a departure date taken from the
browser's local calendar. This module runs that payload through the real
ingestion model, feeder, SOAP templates, and storage writes. Sabre HTTP and
MongoDB are replaced with stand-ins that record the bodies and documents the
product code already built. They do not invent a second date conversion.

Run via frontend/tests/run-ingest-browser-date.mjs, or directly:

    PYTHONPATH=/tmp/pydeps:. python backend/tests/test_ingest_browser_departure_date.py --propagate < payload.json
"""

from __future__ import annotations

import json
import os
import re
import sys
from types import SimpleNamespace

# Placeholders only. Real Sabre credentials must not be read or printed.
os.environ["SABRE_API_DELAY_SECONDS"] = "0"
os.environ["SABRE_BASE_URL"] = "https://sabre.invalid"
os.environ["SABRE_CPAID"] = "TEST"
os.environ["SABRE_USERNAME"] = "placeholder-user"
os.environ["SABRE_PASSWORD"] = "placeholder-not-a-secret"
os.environ["SABRE_PSEUDO_CITY_CODE"] = "TEST"
os.environ["SABRE_ORGANIZATION"] = "TEST"
os.environ["SABRE_DOMAIN"] = "TEST"

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class _Cursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def limit(self, count):
        self._docs = self._docs[:count]
        return self

    def __iter__(self):
        return iter(self._docs)


class _Collection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        self.docs.append(doc)
        return SimpleNamespace(inserted_id="test-id")

    def insert_many(self, docs):
        self.docs.extend(docs)
        return SimpleNamespace(inserted_ids=["test-id"] * len(docs))

    def find_one(self, query=None, projection=None, sort=None):
        return None

    def find(self, query=None, projection=None, sort=None):
        return _Cursor([])

    def update_one(self, filt, update, upsert=False):
        self.docs.append({"filter": filt, "update": update, "upsert": upsert})
        return SimpleNamespace(matched_count=0, modified_count=0, upserted_id="test-id")

    def index_information(self):
        return {}

    def create_index(self, *args, **kwargs):
        return "idx"

    def drop_index(self, *args, **kwargs):
        return None


class _Database(dict):
    def __getitem__(self, name):
        if name not in self:
            super().__setitem__(name, _Collection())
        return super().__getitem__(name)


def _response_xml(action: str) -> str:
    """Minimal SOAP bodies the real converters accept.

    The passenger and reservation names are markers so a stored snapshot can be
    tied to the reply for the date in the request, not to a second fixture.
    """
    if action == "SessionCreateRQ":
        return "<wsse:BinarySecurityToken>test-token</wsse:BinarySecurityToken>"
    if action == "SessionCloseRQ":
        return "<ok/>"

    inner = {
        "ACS_FlightDetailRQ": (
            "ns3:ACS_FlightDetailRS",
            "<ItineraryResponseList><ItineraryInfoResponse>"
            "<FlightStatus>OPEN</FlightStatus>"
            "</ItineraryInfoResponse></ItineraryResponseList>",
        ),
        "GetPassengerListRQ": (
            "GetPassengerListRS",
            "<PassengerInfoList><PassengerInfo>"
            "<PNRLocator>ABC123</PNRLocator><PassengerID>1</PassengerID>"
            "<Name_Details><LastName>WRONGDAY</LastName><FirstName>PAX</FirstName></Name_Details>"
            "</PassengerInfo></PassengerInfoList>",
        ),
        "Trip_SearchRQ": (
            "Trip_SearchRS",
            '<ReservationsList NumberResults="1"><Reservations>'
            '<Reservation Locator="ABC123"><GetReservationRS><Reservation>'
            "<PassengerReservation><Passengers><Passenger>"
            "<LastName>WRONGDAY</LastName><FirstName>PAX</FirstName>"
            "</Passenger></Passengers></PassengerReservation>"
            "</Reservation></GetReservationRS></Reservation>"
            "</Reservations></ReservationsList>",
        ),
        "Trip_ReportsRQ": ("Trip_ReportsRS", '<PassengerList present="1"/>'),
        "VerifyFlightDetailsLLSRQ": (
            "VerifyFlightDetailsRS",
            '<ApplicationResults status="Incomplete"/>',
        ),
    }[action]
    tag, body = inner
    return (
        "<soap-env:Envelope><soap-env:Body>"
        f"<{tag}>{body}</{tag}>"
        "</soap-env:Body></soap-env:Envelope>"
    )


def _dates_in_request(action: str, body: str) -> dict:
    """Pull departure values out of the SOAP the real client formatted."""
    departure_dates = re.findall(r"<DepartureDate>([^<]+)</DepartureDate>", body)
    departure_dates += re.findall(r"<v4:DepartureDate>([^<]+)</v4:DepartureDate>", body)
    exact = re.findall(r'<DepartureDateTime Is="([^"]+)"', body)
    element_datetimes = re.findall(r"<DepartureDateTime>([^<]+)</DepartureDateTime>", body)
    attribute_datetimes = re.findall(r'DepartureDateTime="([^"]+)"', body)
    return {
        "action": action,
        "departureDates": departure_dates,
        "exactDepartureDateTimes": exact,
        "departureDateTimeElements": element_datetimes,
        "departureDateTimeAttributes": attribute_datetimes,
    }


def propagate(payload: dict) -> dict:
    """Validate one ingest payload and run the feeder. Return dates used."""
    from backend.api.routes.ingestion import SabreIngestRequest
    from backend.feeder import storage
    from backend.feeder.runner import run_feeder
    from backend.sabre.client import SabreClient

    recorded = []

    def fake_post(self, action, body, timeout=30, endpoint=None):
        if action not in ("SessionCreateRQ", "SessionCloseRQ"):
            recorded.append(_dates_in_request(action, body))
        return _response_xml(action), 200, 1, body

    SabreClient._post = fake_post
    storage.init_db(_Database())

    feeder_payload = SabreIngestRequest.model_validate(payload).model_dump(mode="json")
    result = run_feeder([feeder_payload])
    flight_result = result["results"][0]
    db = storage.get_db()

    snapshot_dates = []
    passenger_names = []
    for doc in db["snapshots"].docs:
        snapshot_dates.append({
            "snapshotType": doc.get("snapshotType"),
            "departureDate": doc.get("departureDate"),
        })
        data = doc.get("data") or {}
        for passenger in data.get("passengers") or []:
            last_name = passenger.get("lastName")
            if last_name:
                passenger_names.append({
                    "snapshotType": doc.get("snapshotType"),
                    "lastName": last_name,
                    "departureDate": doc.get("departureDate"),
                })

    reservation_rows = []
    for doc in db["reservations"].docs:
        reservation_rows.append({
            "departureDate": doc.get("departureDate"),
            "pnrs": [item.get("pnr") for item in doc.get("reservations") or []],
            "passengerLastNames": [
                passenger.get("lastName")
                for item in doc.get("reservations") or []
                for passenger in item.get("passengers") or []
            ],
        })

    flight_keys = []
    for doc in db["flights"].docs:
        filt = doc.get("filter") or {}
        flight_keys.append({
            "airline": filt.get("airline"),
            "flightNumber": filt.get("flightNumber"),
            "origin": filt.get("origin"),
            "departureDate": filt.get("departureDate"),
        })

    apis = flight_result.get("apis") or {}
    return {
        "feederPayload": {
            "departureDate": feeder_payload.get("departureDate"),
            "departureDateTime": feeder_payload.get("departureDateTime"),
        },
        "flight": {
            "departureDate": flight_result["flight"].get("departureDate"),
            "departureDateTime": flight_result["flight"].get("departureDateTime"),
            "success": flight_result.get("success"),
            "apiStatus": {name: (apis.get(name) or {}).get("status") for name in apis},
            "apiErrors": {
                name: (apis.get(name) or {}).get("error")
                for name in apis
                if (apis.get(name) or {}).get("error")
            },
        },
        "soap": recorded,
        "stored": {
            "flightKeys": flight_keys,
            "snapshots": snapshot_dates,
            "passengers": passenger_names,
            "reservations": reservation_rows,
        },
    }


def main(argv: list[str]) -> int:
    if argv[1:] != ["--propagate"]:
        print(
            "Usage: python backend/tests/test_ingest_browser_departure_date.py --propagate < payload.json",
            file=sys.stderr,
        )
        return 2
    payload = json.load(sys.stdin)
    effect = propagate(payload)
    sys.stdout.write("__INGEST_EFFECT__" + json.dumps(effect) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
