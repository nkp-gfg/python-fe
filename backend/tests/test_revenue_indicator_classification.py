"""Revenue-indicator classification.

These tests describe the passenger-list contract:

- A traveler is non-revenue only when the Sabre indicator list contains
  NonRevenue, or when passengerType is the employee code E.
- Check-in and boarding indicators, and a missing indicator list, leave
  isRevenue true. They do not make the traveler staff.
- Staff on the flight dashboard and in the passenger data audit is the
  employee passenger type. A false revenue flag is not a staff signal.

The assertions fail while conversion treats a missing Revenue indicator as
non-revenue and the dashboard and audit then count that traveler as staff.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.api.routes.data_audit import _aggregate_mongo_pax, _compare_passengers
from backend.api.routes.flights import (
    _analyze_passengers,
    _build_dashboard_payload,
    _compute_phase_summary,
)
from backend.api.routes.passengers import get_passenger_summary
from backend.feeder.converter import _strip_ns, convert_passenger_list
from backend.feeder.runner import _process_api_call
from backend.sabre.client import SabreClient

REPO = Path(__file__).resolve().parents[2]
VENDOR_SAMPLE = (
    REPO
    / "sabre_docs"
    / "GetPassengerListRQ-v4"
    / "GetPassengerListRQ_v4-0-0_Samples"
    / "GetPassengerListRQ_v4_SamplePayload_4_2_a.xml"
)
GULF_AIR_LIST = (
    REPO
    / "sample_data"
    / "sample_xmlfiles"
    / "GetPassengerListRS_GF2130_DMM_2026-03-18_3177934246.xml"
)

EMPLOYEE_TYPE = "E"


def _soap_response(body_xml: str) -> str:
    return (
        '<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap-env:Body>"
        f"{body_xml}"
        "</soap-env:Body>"
        "</soap-env:Envelope>"
    )


def _passenger_xml(
    last_name: str,
    indicators: list[str] | None,
    passenger_type: str | None = "F",
    cabin: str = "Y",
) -> str:
    indicator_xml = ""
    if indicators is not None:
        items = "".join(f"<Indicator>{item}</Indicator>" for item in indicators)
        indicator_xml = f"<Indicators>{items}</Indicators>"
    type_xml = (
        f"<PassengerType>{passenger_type}</PassengerType>" if passenger_type is not None else ""
    )
    return (
        "<PassengerInfo>"
        "<Name_Details>"
        f"<LastName>{last_name}</LastName><FirstName>TEST</FirstName>"
        "</Name_Details>"
        f"{type_xml}"
        f"<Cabin>{cabin}</Cabin>"
        "<CheckIn_Info><CheckInStatus>true</CheckInStatus></CheckIn_Info>"
        "<Boarding_Info><BoardStatus>false</BoardStatus></Boarding_Info>"
        f"{indicator_xml}"
        "</PassengerInfo>"
    )


def _list_xml(passengers: str, airline="GF", flight="100", origin="BAH", departure="2026-03-18") -> str:
    return _soap_response(
        '<GetPassengerListRS xmlns="http://services.sabre.com/checkin/getPassengerList/v4">'
        "<ItineraryInfo><Itinerary>"
        f"<Airline>{airline}</Airline><Flight>{flight}</Flight>"
        f"<DepartureDate>{departure}</DepartureDate><Origin>{origin}</Origin>"
        "<Destination>DXB</Destination>"
        "</Itinerary></ItineraryInfo>"
        f"<PassengerInfoList>{passengers}</PassengerInfoList>"
        "</GetPassengerListRS>"
    )


def _response_envelope_text(path: Path) -> str:
    """Return the SOAP response envelope a GetPassengerList call receives."""
    text = path.read_text(encoding="utf-8")
    marker = "<!--RESPONSE-->"
    if marker in text:
        text = text.split(marker, 1)[1]
    start = text.find("<soap-env:Envelope")
    end = text.find("</soap-env:Envelope>", start)
    if start < 0 or end < 0:
        raise AssertionError(f"no SOAP response envelope in {path.name}")
    return text[start : end + len("</soap-env:Envelope>")]


def _parse_passenger_list(xml_text: str) -> dict:
    """Same parse and body extraction as SabreClient.get_passenger_list."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(None, parsed, "GetPassengerListRS")


def _convert(raw: dict, airline="GF", flight="100", departure="2026-03-18", origin="BAH") -> dict:
    return convert_passenger_list(raw, airline, flight, departure, origin)


def _raw_passengers(raw_body: dict) -> list[dict]:
    data = _strip_ns(raw_body)
    passengers = data.get("PassengerInfoList", {}).get("PassengerInfo", [])
    if isinstance(passengers, dict):
        passengers = [passengers]
    return passengers


def _indicator_values(passenger: dict) -> list[str]:
    values = (passenger.get("Indicators") or {}).get("Indicator", [])
    if values is None:
        values = []
    elif isinstance(values, str):
        values = [values]
    return list(values)


def _raw_indicators(raw_body: dict) -> dict[str, list[str]]:
    found = {}
    for passenger in _raw_passengers(raw_body):
        name = passenger.get("Name_Details", {}).get("LastName", "")
        found[name] = _indicator_values(passenger)
    return found


def _staff_total(analysis: dict) -> int:
    economy = analysis["economy"]["staff"]["total"]
    business = analysis["business"]["staff"]["total"]
    detail = 0
    for bucket in analysis["stateBreakdown"].values():
        detail += bucket["economyDetail"]["staff"]
        detail += bucket["businessDetail"]["staff"]
    assert detail == economy + business
    return economy + business


def _classification(doc: dict) -> dict:
    """Run every in-process consumer that counts revenue and staff."""
    passengers = doc["passengers"]
    analysis = _analyze_passengers(passengers)
    dashboard = _build_dashboard_payload(
        None, doc, doc.get("origin", ""), doc.get("departureDate", ""), {}
    )
    phase = _compute_phase_summary(passengers)
    stats = _aggregate_mongo_pax(doc)
    rows = {row.field: row.mongoValue for row in _compare_passengers(None, doc)}
    revenue_card = next(card for card in dashboard["tree"]["statusCards"] if card["id"] == "revenue")
    staff_nodes = [
        node["value"]
        for node in dashboard["tree"]["nodes"]
        if node["id"] in ("econStaff", "bizStaff")
    ]
    return {
        "flags": [(p["lastName"], p["passengerType"], p["isRevenue"]) for p in passengers],
        "dashboardRevenue": analysis["revenue"],
        "dashboardNonRevenue": analysis["nonRevenue"],
        "dashboardStaff": _staff_total(analysis),
        "dashboardPassengerSlots": (
            analysis["economy"]["passengers"]["total"] + analysis["business"]["passengers"]["total"]
        ),
        "payloadRevenue": dashboard["analysis"]["revenue"],
        "payloadNonRevenue": dashboard["stateSummary"]["others"]["nonRevenue"],
        "payloadStaff": _staff_total(dashboard["analysis"]),
        "staffNodes": staff_nodes,
        "revenueCard": revenue_card["value"],
        "revenueCardLabel": revenue_card["subLabel"],
        "phaseRevenue": phase["revenue"],
        "phaseNonRevenue": phase["nonRevenue"],
        "phaseStaff": phase["economy"]["staff"]["total"] + phase["business"]["staff"]["total"],
        "auditRevenue": stats["revenue"],
        "auditNonRevenue": stats["nonRevenue"],
        "auditStaff": stats["staff"],
        "comparisonRevenue": rows["Revenue Passengers"],
        "comparisonNonRevenueStaff": rows["Non-Revenue / Staff"],
    }


def _assert_revenue_travelers(doc: dict, expected: int) -> None:
    passengers = doc["passengers"]
    assert len(passengers) == expected
    for passenger in passengers:
        assert passenger["passengerType"] != EMPLOYEE_TYPE
    observed = _classification(doc)
    expected_flags = [(p["lastName"], p["passengerType"], True) for p in passengers]
    assert observed == {
        "flags": expected_flags,
        "dashboardRevenue": expected,
        "dashboardNonRevenue": 0,
        "dashboardStaff": 0,
        "dashboardPassengerSlots": expected,
        "payloadRevenue": expected,
        "payloadNonRevenue": 0,
        "payloadStaff": 0,
        "staffNodes": [0, 0],
        "revenueCard": expected,
        "revenueCardLabel": "0 non-rev",
        "phaseRevenue": expected,
        "phaseNonRevenue": 0,
        "phaseStaff": 0,
        "auditRevenue": expected,
        "auditNonRevenue": 0,
        "auditStaff": 0,
        "comparisonRevenue": str(expected),
        "comparisonNonRevenueStaff": "0",
    }


class _Collection:
    def __init__(self, document):
        self.document = document

    def find_one(self, query, sort=None):
        return self.document


class _Database:
    def __init__(self, document):
        self.document = document

    def __getitem__(self, name):
        return _Collection(self.document)


def test_vendor_sample_omits_revenue_and_non_revenue_indicators():
    """The published GetPassengerList sample never sends Revenue or NonRevenue."""
    raw = _parse_passenger_list(_response_envelope_text(VENDOR_SAMPLE))
    indicators = _raw_indicators(raw)
    assert indicators["PADRON"] == ["CheckedIn", "NotBoarded"]
    assert indicators
    for name, values in indicators.items():
        assert "Revenue" not in values, name
        assert "NonRevenue" not in values, name


def test_vendor_sample_passengers_stay_revenue_and_are_not_staff(monkeypatch):
    """Checked-in sample travelers are revenue passengers, not staff."""
    raw = _parse_passenger_list(_response_envelope_text(VENDOR_SAMPLE))
    doc = _convert(raw, airline="EY", flight="286", departure="2017-10-25", origin="AUH")
    count = len(doc["passengers"])
    padron = next(passenger for passenger in doc["passengers"] if passenger["lastName"] == "PADRON")
    assert padron["passengerType"] == ""
    assert padron["isCheckedIn"] is True
    observed = _classification(doc)

    import backend.api.routes.passengers as passengers_route

    monkeypatch.setattr(passengers_route, "get_db", lambda: _Database(doc))
    summary = get_passenger_summary("286", origin="AUH", date="2017-10-25")

    import backend.feeder.storage as storage

    captured = {}

    def store_raw_request(**kwargs):
        return "request-id"

    def store_snapshot(**kwargs):
        return ("snapshot-id", "checksum", False)

    def store_passenger_list(stored):
        captured["passengers"] = stored["passengers"]
        return "inserted"

    def get_previous_snapshot(*args, **kwargs):
        return None

    def update_flight_state(*args, **kwargs):
        captured["summary"] = args[6]

    monkeypatch.setattr(storage, "store_raw_request", store_raw_request)
    monkeypatch.setattr(storage, "store_snapshot", store_snapshot)
    monkeypatch.setattr(storage, "store_passenger_list", store_passenger_list)
    monkeypatch.setattr(storage, "get_previous_snapshot", get_previous_snapshot)
    monkeypatch.setattr(storage, "update_flight_state", update_flight_state)

    _process_api_call(
        "PassengerList",
        "passenger_list",
        {
            "airline": "EY",
            "flightNumber": "286",
            "origin": "AUH",
            "departureDate": "2017-10-25",
        },
        raw,
        "<GetPassengerListRS/>",
        {
            "requestXml": "<GetPassengerListRQ/>",
            "httpStatus": 200,
            "durationMs": 1,
        },
        convert_passenger_list,
        (raw, "EY", "286", "2017-10-25", "AUH"),
    )
    observed["summaryRevenue"] = summary["revenue"]
    observed["summaryNonRevenue"] = summary["nonRevenue"]
    observed["storedFlags"] = [passenger["isRevenue"] for passenger in captured["passengers"]]
    observed["flightStateRevenue"] = captured["summary"]["revenue"]
    assert observed == {
        "flags": [(p["lastName"], p["passengerType"], True) for p in doc["passengers"]],
        "dashboardRevenue": count,
        "dashboardNonRevenue": 0,
        "dashboardStaff": 0,
        "dashboardPassengerSlots": count,
        "payloadRevenue": count,
        "payloadNonRevenue": 0,
        "payloadStaff": 0,
        "staffNodes": [0, 0],
        "revenueCard": count,
        "revenueCardLabel": "0 non-rev",
        "phaseRevenue": count,
        "phaseNonRevenue": 0,
        "phaseStaff": 0,
        "auditRevenue": count,
        "auditNonRevenue": 0,
        "auditStaff": 0,
        "comparisonRevenue": str(count),
        "comparisonNonRevenueStaff": "0",
        "summaryRevenue": count,
        "summaryNonRevenue": 0,
        "storedFlags": [True] * count,
        "flightStateRevenue": count,
    }


def test_missing_indicator_list_stays_revenue():
    raw = _parse_passenger_list(
        _list_xml(_passenger_xml("NOINDICATOR", None, passenger_type="F"))
    )
    assert "NOINDICATOR" not in _raw_indicators(raw) or _raw_indicators(raw)["NOINDICATOR"] == []
    doc = _convert(raw)
    _assert_revenue_travelers(doc, 1)


def test_checkin_and_boarding_indicators_only_stay_revenue():
    raw = _parse_passenger_list(
        _list_xml(
            _passenger_xml("CHECKED", ["CheckedIn", "Boarded"], passenger_type="F", cabin="J")
            + _passenger_xml("SINGLE", ["NotBoarded"], passenger_type=None, cabin="Y")
        )
    )
    assert _raw_indicators(raw)["CHECKED"] == ["CheckedIn", "Boarded"]
    assert _raw_indicators(raw)["SINGLE"] == ["NotBoarded"]
    doc = _convert(raw)
    single = next(passenger for passenger in doc["passengers"] if passenger["lastName"] == "SINGLE")
    assert single["passengerType"] == ""
    _assert_revenue_travelers(doc, 2)
    business = _analyze_passengers(doc["passengers"])
    assert business["business"]["passengers"]["total"] == 1
    assert business["business"]["staff"]["total"] == 0
    assert business["economy"]["staff"]["total"] == 0


def test_explicit_revenue_indicator_stays_revenue_and_not_staff():
    raw = _parse_passenger_list(
        _list_xml(_passenger_xml("FARE", ["CheckedIn", "Boarded", "Revenue"], passenger_type="F"))
    )
    doc = _convert(raw)
    _assert_revenue_travelers(doc, 1)


def test_explicit_non_revenue_indicator_is_non_revenue_staff():
    """NonRevenue is non-revenue. The dashboard still counts that indicator as staff."""
    raw = _parse_passenger_list(
        _list_xml(_passenger_xml("IDSTAFF", ["NonRevenue", "NotBoarded"], passenger_type="F"))
    )
    assert _raw_indicators(raw)["IDSTAFF"] == ["NonRevenue", "NotBoarded"]
    doc = _convert(raw)
    passenger = doc["passengers"][0]
    assert passenger["passengerType"] == "F"
    assert passenger["isRevenue"] is False

    analysis = _analyze_passengers(doc["passengers"])
    assert analysis["revenue"] == 0
    assert analysis["nonRevenue"] == 1
    assert _staff_total(analysis) == 1

    stats = _aggregate_mongo_pax(doc)
    assert stats["revenue"] == 0
    assert stats["nonRevenue"] == 1
    assert stats["staff"] == 1
    rows = {row.field: row.mongoValue for row in _compare_passengers(None, doc)}
    assert rows["Revenue Passengers"] == "0"
    assert rows["Non-Revenue / Staff"] == "1"


def test_employee_type_is_staff_even_when_revenue_indicator_is_present():
    raw = _parse_passenger_list(
        _list_xml(
            _passenger_xml("EMPLOYEE", ["CheckedIn", "Revenue"], passenger_type=EMPLOYEE_TYPE)
        )
    )
    doc = _convert(raw)
    observed = _classification(doc)
    assert observed["flags"] == [("EMPLOYEE", EMPLOYEE_TYPE, False)]
    assert observed["dashboardRevenue"] == 0
    assert observed["dashboardNonRevenue"] == 1
    assert observed["dashboardStaff"] == 1
    assert observed["dashboardPassengerSlots"] == 0
    assert observed["auditRevenue"] == 0
    assert observed["auditNonRevenue"] == 1
    assert observed["auditStaff"] == 1
    assert observed["comparisonNonRevenueStaff"] == "1"


def test_employee_type_without_indicators_is_staff():
    raw = _parse_passenger_list(
        _list_xml(_passenger_xml("EMPLOYEE", None, passenger_type=EMPLOYEE_TYPE))
    )
    doc = _convert(raw)
    passenger = doc["passengers"][0]
    assert passenger["isRevenue"] is False
    analysis = _analyze_passengers(doc["passengers"])
    assert analysis["nonRevenue"] == 1
    assert analysis["economy"]["staff"]["total"] == 1
    stats = _aggregate_mongo_pax(doc)
    assert stats["staff"] == 1
    assert stats["nonRevenue"] == 1
    assert stats["revenue"] == 0


def test_gulf_air_list_that_sends_revenue_stays_revenue():
    """Captured lists that still include Revenue are not the miscount."""
    raw = _parse_passenger_list(_response_envelope_text(GULF_AIR_LIST))
    raw_passengers = _raw_passengers(raw)
    doc = _convert(raw, airline="GF", flight="2130", departure="2026-03-18", origin="DMM")
    assert len(doc["passengers"]) == len(raw_passengers)
    revenue_seen = 0
    for source, converted in zip(raw_passengers, doc["passengers"]):
        values = _indicator_values(source)
        if "Revenue" not in values or "NonRevenue" in values:
            continue
        if converted["passengerType"] == EMPLOYEE_TYPE:
            continue
        revenue_seen += 1
        assert converted["isRevenue"] is True
    assert revenue_seen > 0
