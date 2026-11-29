"""Booking timestamps from Trip_Search must reach the reservation list intact.

CreationTimestamp and UpdateTimestamp are full date-times. The list response
model keeps them, including the ModificationTimestamp fallback for updatedAt.
Date of birth stays a calendar date. The reservation card test renders these
values and requires the clock to remain visible.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(
    0,
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")),
)

from pathlib import Path

from backend.feeder.converter import convert_reservations
from backend.sabre.client import SabreClient
from backend.sabre.models import ReservationsResponse

SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "sample_xmlfiles"
    / "Trip_SearchRS_GF2057_BOM_2026-03-18.xml"
)


def _trip_search_body(xml_text: str):
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(None, parsed, "Trip_SearchRS")


def _api_reservations(raw, flight_number="2057"):
    doc = convert_reservations(raw, "GF", flight_number, "BOM", "2026-03-18")
    return ReservationsResponse.model_validate(doc).model_dump()["reservations"]


def wufold_from_sample():
    raw = _trip_search_body(SAMPLE.read_text(encoding="utf-8"))
    return next(r for r in _api_reservations(raw) if r["pnr"] == "WUFOLD")


def modification_timestamp_record():
    """Same-day update carried only in ModificationTimestamp."""
    raw = {
        "ReservationsList": {
            "@NumberResults": "1",
            "Reservations": {
                "Reservation": {
                    "@Locator": "MODONLY",
                    "GetReservationRS": {
                        "Reservation": {
                            "@numberInParty": "1",
                            "@numberOfInfants": "0",
                            "BookingDetails": {
                                "CreationTimestamp": "2026-03-18T09:10:00",
                                "ModificationTimestamp": "2026-03-18T09:14:12",
                            },
                            "PassengerReservation": {
                                "Passengers": {
                                    "Passenger": {
                                        "@nameId": "01.01",
                                        "@nameType": "S",
                                        "LastName": "HOLDER",
                                        "FirstName": "BOOKING",
                                    }
                                }
                            },
                        }
                    },
                }
            },
        }
    }
    return _api_reservations(raw)[0]


def test_sample_wufold_keeps_full_booking_timestamps_through_the_list_model():
    record = wufold_from_sample()
    assert record["createdAt"] == "2026-03-18T02:27:00"
    assert record["updatedAt"] == "2026-03-18T02:33:46"
    assert record["createdAt"] != record["updatedAt"]
    dob = record["passengers"][0]["dateOfBirth"]
    assert dob == "1996-04-18"
    assert "T" not in dob


def test_update_timestamp_falls_back_to_modification_timestamp():
    record = modification_timestamp_record()
    assert record["pnr"] == "MODONLY"
    assert record["createdAt"] == "2026-03-18T09:10:00"
    assert record["updatedAt"] == "2026-03-18T09:14:12"
    assert record["createdAt"] != record["updatedAt"]


def card_payload():
    wufold = wufold_from_sample()
    fallback = modification_timestamp_record()
    return {
        "wufold": {
            "pnr": wufold["pnr"],
            "createdAt": wufold["createdAt"],
            "updatedAt": wufold["updatedAt"],
            "dateOfBirth": wufold["passengers"][0]["dateOfBirth"],
            "numberInParty": wufold["numberInParty"],
            "numberOfInfants": wufold["numberOfInfants"],
        },
        "modificationFallback": {
            "pnr": fallback["pnr"],
            "createdAt": fallback["createdAt"],
            "updatedAt": fallback["updatedAt"],
            "dateOfBirth": "1990-01-02",
            "numberInParty": fallback["numberInParty"],
            "numberOfInfants": fallback["numberOfInfants"],
        },
    }


if __name__ == "__main__":
    if "--emit-card-payload" in sys.argv:
        json.dump(card_payload(), sys.stdout)
        sys.stdout.write("\n")
