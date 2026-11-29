"""Name association id must survive reservation conversion and the reservations API.

GF2057 BOM 2026-03-19 is a captured Sabre SOAP response. On the split PNR
DPHUDD, Trip Search keeps name id 01.01 and name association id 2 for
PANDIT/RUDOLPH. The passenger list for that booking stores association id 2.
The reservations list, the historical snapshot of that list, and the PNR
lookup must publish the association id next to the name id. Joining those
published records on record locator plus name association id must attach the
reservation passenger, including the reserved seat, to the manifest row.

These tests fail while convert_reservations leaves @nameAssocId unread and
ReservationPassenger has no association field.
"""

import os
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes import passengers, reservations
from backend.feeder.converter import (
    _ensure_list,
    _strip_ns,
    convert_passenger_list,
    convert_reservations,
)
from backend.sabre.client import SabreClient

_ROOT = Path(__file__).resolve().parents[2]
_TRIP_SEARCH = (
    _ROOT
    / "sample_data"
    / "sample_xmlfiles"
    / "Trip_SearchRS_GF2057_BOM_2026-03-19.xml"
)
_PASSENGER_LIST = (
    _ROOT
    / "sample_data"
    / "sample_xmlfiles"
    / "GetPassengerListRS_GF2057_BOM_2026-03-19.xml"
)

_FLIGHT = "2057"
_ORIGIN = "BOM"
_DATE = "2026-03-19"
_AIRLINE = "GF"
_SPLIT_PNR = "DPHUDD"
_SPLIT_LAST_NAME = "PANDIT"
_SPLIT_NAME_ID = "01.01"
_SPLIT_ASSOCIATION_ID = "2"
_SPLIT_SEAT = "33F"


class _Collection:
    def __init__(self, document):
        self._document = document

    def find_one(self, query, sort=None):
        return self._document


class _Database:
    def __init__(self, documents):
        self._documents = documents

    def __getitem__(self, name):
        return _Collection(self._documents.get(name))


def _sabre_body(path, response_key):
    """Parse a captured SOAP envelope the way SabreClient.get_* does.

    _extract_body does not read client credentials, so the instance argument
    is unused. SabreClient() itself reads credential environment variables.
    """
    parsed = SabreClient._parse_xml(path.read_text(encoding="utf-8"))
    return SabreClient._extract_body(object(), parsed, response_key)


def _source_passengers(reservation_body):
    """Passengers as xmltodict presents them to convert_reservations."""
    data = _strip_ns(reservation_body)
    raw_reservations = _ensure_list(
        (data.get("ReservationsList", {}).get("Reservations") or {}).get(
            "Reservation", []
        )
    )
    rows = []
    for reservation in raw_reservations:
        locator = reservation.get("@Locator", "")
        inner = reservation.get("GetReservationRS", {}).get("Reservation", {})
        passenger_reservation = inner.get("PassengerReservation", {})
        raw_passengers = _ensure_list(
            (passenger_reservation.get("Passengers") or {}).get("Passenger", [])
        )
        for passenger in raw_passengers:
            if not isinstance(passenger, dict):
                continue
            rows.append(
                {
                    "pnr": locator,
                    "lastName": passenger.get("LastName", ""),
                    "firstName": passenger.get("FirstName", ""),
                    "nameId": passenger.get("@nameId", ""),
                    "nameAssociationId": passenger.get("@nameAssocId", ""),
                }
            )
    return rows


def _load_documents():
    reservation_body = _sabre_body(_TRIP_SEARCH, "Trip_SearchRS")
    passenger_body = _sabre_body(_PASSENGER_LIST, "GetPassengerListRS")
    reservations_doc = convert_reservations(
        reservation_body, _AIRLINE, _FLIGHT, _ORIGIN, _DATE
    )
    passenger_doc = convert_passenger_list(
        passenger_body, _AIRLINE, _FLIGHT, _DATE, _ORIGIN
    )
    snapshot = {
        "flightNumber": _FLIGHT,
        "origin": _ORIGIN,
        "departureDate": _DATE,
        "snapshotType": "reservations",
        "sequenceNumber": 1,
        "capturedAt": "2026-03-19T13:55:50Z",
        "data": reservations_doc,
    }
    return reservation_body, reservations_doc, passenger_doc, snapshot


_RESERVATION_BODY, _RESERVATIONS_DOC, _PASSENGER_DOC, _SNAPSHOT = _load_documents()
_SOURCE_PASSENGERS = _source_passengers(_RESERVATION_BODY)


def _client():
    app = FastAPI()
    app.include_router(reservations.router)
    app.include_router(passengers.router)
    database = _Database(
        {
            "reservations": _RESERVATIONS_DOC,
            "passenger_list": _PASSENGER_DOC,
            "snapshots": _SNAPSHOT,
        }
    )
    reservations.get_db = lambda: database
    passengers.get_db = lambda: database
    return TestClient(app)


def _published_passengers(payload):
    rows = []
    for reservation in payload["reservations"]:
        for passenger in reservation["passengers"]:
            rows.append((reservation["pnr"], passenger))
    return rows


def _match_source(published):
    matched = []
    pool = list(_SOURCE_PASSENGERS)
    for pnr, passenger in published:
        for index, source in enumerate(pool):
            if (
                source["pnr"] == pnr
                and source["lastName"] == passenger.get("lastName", "")
                and source["firstName"] == passenger.get("firstName", "")
                and source["nameId"] == passenger.get("nameId", "")
            ):
                matched.append((passenger, pool.pop(index)))
                break
        else:
            raise AssertionError(
                f"published passenger {pnr} {passenger.get('lastName')} "
                f"nameId {passenger.get('nameId')} is not in the Sabre body"
            )
    return matched


def _assert_association_ids(payload, pnr=None):
    published = _published_passengers(payload)
    expected = [
        row for row in _SOURCE_PASSENGERS if pnr is None or row["pnr"] == pnr
    ]
    assert published, "response contained no reservation passengers"
    assert len(published) == len(expected)
    for passenger, source in _match_source(published):
        assert passenger.get("nameAssociationId", "") == source["nameAssociationId"]
        assert passenger.get("nameId", "") == source["nameId"]


def _join_on_locator_and_association(manifest_rows, reservation_payload):
    """The join the reservations and manifest records must support."""
    by_key = {}
    for pnr, passenger in _published_passengers(reservation_payload):
        by_key[(pnr, passenger.get("nameAssociationId", ""))] = passenger
    attached = {}
    for row in manifest_rows:
        key = (row.get("pnr", ""), row.get("nameAssociationId", ""))
        attached[key] = by_key.get(key)
    return attached


def test_sabre_split_passenger_carries_both_identifiers():
    """The captured Trip Search body really does disagree on the two ids."""
    split = [
        row
        for row in _SOURCE_PASSENGERS
        if row["pnr"] == _SPLIT_PNR and row["lastName"] == _SPLIT_LAST_NAME
    ]
    assert len(split) == 1
    assert split[0]["nameId"] == _SPLIT_NAME_ID
    assert split[0]["nameAssociationId"] == _SPLIT_ASSOCIATION_ID
    assert split[0]["nameId"] != split[0]["nameAssociationId"]


def test_reservations_list_publishes_name_association_id():
    client = _client()
    response = client.get(
        f"/flights/{_FLIGHT}/reservations",
        params={"origin": _ORIGIN, "date": _DATE},
    )
    assert response.status_code == 200
    _assert_association_ids(response.json())


def test_reservation_snapshot_publishes_name_association_id():
    client = _client()
    response = client.get(
        f"/flights/{_FLIGHT}/reservations",
        params={"origin": _ORIGIN, "date": _DATE, "snapshot_sequence": 1},
    )
    assert response.status_code == 200
    _assert_association_ids(response.json())


def test_reservation_by_pnr_publishes_name_association_id():
    client = _client()
    response = client.get(
        f"/flights/{_FLIGHT}/reservations/{_SPLIT_PNR}",
        params={"date": _DATE},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["reservations"]
    _assert_association_ids(payload, pnr=_SPLIT_PNR)


def test_split_traveler_seat_joins_on_record_locator_and_association_id():
    client = _client()
    reservations = client.get(
        f"/flights/{_FLIGHT}/reservations",
        params={"origin": _ORIGIN, "date": _DATE},
    )
    manifest = client.get(
        f"/flights/{_FLIGHT}/passengers",
        params={"origin": _ORIGIN, "date": _DATE},
    )
    assert reservations.status_code == 200
    assert manifest.status_code == 200
    manifest_rows = manifest.json()["passengers"]
    split_rows = [
        row
        for row in manifest_rows
        if row.get("pnr") == _SPLIT_PNR and row.get("lastName") == _SPLIT_LAST_NAME
    ]
    assert len(split_rows) == 1
    assert split_rows[0]["nameAssociationId"] == _SPLIT_ASSOCIATION_ID

    attached = _join_on_locator_and_association(split_rows, reservations.json())
    passenger = attached[(_SPLIT_PNR, _SPLIT_ASSOCIATION_ID)]
    assert passenger is not None
    assert passenger["nameId"] == _SPLIT_NAME_ID
    assert passenger["nameAssociationId"] == _SPLIT_ASSOCIATION_ID
    assert passenger["lastName"] == _SPLIT_LAST_NAME
    assert passenger["seatNumber"] == _SPLIT_SEAT

    # name id 01.01 is not the manifest association id, so that join misses.
    by_name_id = {}
    for pnr, published in _published_passengers(reservations.json()):
        by_name_id[(pnr, published.get("nameId", ""))] = published
    assert (_SPLIT_PNR, _SPLIT_ASSOCIATION_ID) not in by_name_id
