"""Tests for standby classification in the passenger list converter."""

import pytest

from backend.api.routes.flights import _build_dashboard_payload
from backend.feeder.converter import convert_passenger_list


def _pax(last_name, passenger_type, priority_code, indicators):
    pax = {
        "Name_Details": {"LastName": last_name, "FirstName": "TEST"},
        "PassengerType": passenger_type,
        "Cabin": "Y",
        "Indicators": {"Indicator": indicators},
    }
    if priority_code is not None:
        pax["PriorityCode"] = priority_code
    return pax


def _convert(passengers):
    data = {
        "ItineraryInfo": {"Itinerary": {}},
        "PassengerInfoList": {"PassengerInfo": passengers},
    }
    doc = convert_passenger_list(data, "GF", "1", "2026-03-19", "BOM")
    return doc, {p["lastName"]: p for p in doc["passengers"]}


@pytest.mark.parametrize(
    "passenger_type, priority_code, indicators, expected",
    [
        ("E", "B13", ["CheckedIn", "NonRevenue"], True),
        ("F", "B01", ["NonRevenue"], True),
        ("E", " b3 ", "NonRevenue", True),
        ("S", "RV", ["Revenue"], True),
        ("s", None, ["Revenue"], True),
        ("F", None, ["Revenue"], False),
        ("F", "UPG", ["Revenue"], False),
        ("E", "upg", ["NonRevenue"], False),
        ("F", "OS", ["Revenue"], False),
        ("F", "B3", ["Revenue"], False),
        ("E", "", ["NonRevenue"], False),
        ("E", None, ["NonRevenue"], False),
    ],
)
def test_is_standby_from_type_priority_and_revenue(
    passenger_type, priority_code, indicators, expected
):
    _doc, by_name = _convert([_pax("PAX", passenger_type, priority_code, indicators)])
    assert by_name["PAX"]["isStandby"] is expected


def test_dashboard_counts_nonrevenue_priority_passengers_as_standby():
    doc, _ = _convert([
        _pax("FARE", "F", None, ["Revenue"]),
        _pax("STAFF", "E", "B13", ["NonRevenue"]),
        _pax("FULLFARE", "F", "B01", ["NonRevenue"]),
        _pax("TYPED", "S", "RV", ["Revenue"]),
        _pax("UPGRADE", "F", "UPG", ["Revenue"]),
        _pax("OVERSALE", "F", "OS", ["Revenue"]),
        _pax("CONFIRMED", "E", None, ["NonRevenue"]),
        _pax("UPGRADESTAFF", "E", "UPG", ["NonRevenue"]),
    ])
    payload = _build_dashboard_payload(
        None, doc, "BOM", "2026-03-19", {}, None, None, None
    )
    standby = payload["insights"]["standbyUpgrade"]
    assert standby["standbyTotal"] == 3
    assert standby["standbyCabins"] == {"Y": 3}
    assert standby["upgradeTotal"] == 2
