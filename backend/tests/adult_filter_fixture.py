"""Build the passenger lists the adult-count click tests render.

The lists are produced by the same parse and count path the product uses
for a GetPassengerListRS body:

  SabreClient._parse_xml
  SabreClient._extract_body
  convert_passenger_list
  _analyze_passengers

Nothing in this file is a stand-in for those functions. The script prints
one JSON document to stdout and does not print the source XML.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.api.routes.flights import _analyze_passengers
from backend.feeder.converter import convert_passenger_list
from backend.sabre.client import SabreClient

SAMPLE_XML = (
    REPO_ROOT
    / "sample_data"
    / "sample_xmlfiles"
    / "GetPassengerListRS_GF2056_DMM_2026-03-16.xml"
)

CARD_TITLES = {
    "booked": "Booked",
    "checkedIn": "Checked-In",
    "boarded": "Boarded",
}
CABIN_LABELS = {"Y": "Economy", "J": "Business"}


def parse_passenger_list(xml_text: str, airline: str, flight_number: str, departure_date: str, origin: str):
    """Run the product SOAP parse and passenger-list conversion."""
    parsed = SabreClient._parse_xml(xml_text)
    # _extract_body does not read instance state; it only walks the parsed envelope.
    body = SabreClient._extract_body(None, parsed, "GetPassengerListRS")
    document = convert_passenger_list(body, airline, flight_number, departure_date, origin)
    passengers = document["passengers"]
    return passengers


def is_staff(passenger: dict) -> bool:
    """Same staff rule as _analyze_passengers."""
    return passenger.get("passengerType") == "E" or not passenger.get("isRevenue", True)


def status_of(passenger: dict) -> str:
    """Same exclusive status bucket as _analyze_passengers."""
    if passenger.get("isBoarded"):
        return "boarded"
    if passenger.get("isCheckedIn"):
        return "checkedIn"
    return "booked"


def is_detail_adult(passenger: dict) -> bool:
    """Rows that increment economyDetail/businessDetail adults.

    Staff is counted first, then children. A staff child is staff, not an adult
    and not a cabin child. Lap infants are not their own rows; the parent stays
    an adult when the parent is not a child and not staff.
    """
    if is_staff(passenger):
        return False
    if passenger.get("isChild", False):
        return False
    return True


def display_name(passenger: dict) -> str:
    return f"{passenger.get('lastName', '')}, {passenger.get('firstName', '')}"


def state_summary(passengers: list[dict]) -> dict:
    """Assemble the stateSummary object the operations cards read.

    The buckets come from _analyze_passengers. The others block matches the
    manifest-only dashboard payload (no trip-report offload or no-show).
    """
    analysis = _analyze_passengers(passengers)
    breakdown = analysis["stateBreakdown"]
    return {
        "booked": breakdown["booked"],
        "checkedIn": breakdown["checkedIn"],
        "boarded": breakdown["boarded"],
        "others": {
            "jumpSeat": 0,
            "nonRevenue": analysis["nonRevenue"],
            "offloaded": None,
            "noShow": None,
            "offloadedAvailable": False,
            "noShowAvailable": False,
            "notCheckedIn": breakdown["booked"]["totalPassengers"],
            "checkedInNotBoarded": breakdown["checkedIn"]["totalPassengers"],
            "flightClosed": False,
        },
    }


def _names_for(passengers: list[dict], *, status: str, cabin: str | None, adult: bool) -> list[str]:
    chosen = []
    for passenger in passengers:
        if status_of(passenger) != status:
            continue
        if cabin is not None and passenger.get("cabin") != cabin:
            continue
        if adult and not is_detail_adult(passenger):
            continue
        chosen.append(display_name(passenger))
    return sorted(chosen)


def _assert_counts_match(passengers: list[dict], summary: dict) -> None:
    """Fail the fixture if the adult-name rule drifts from the backend counts."""
    for status in ("booked", "checkedIn", "boarded"):
        bucket = summary[status]
        for cabin, detail_key in (("Y", "economyDetail"), ("J", "businessDetail")):
            expected = _names_for(passengers, status=status, cabin=cabin, adult=True)
            shown = bucket[detail_key]["adults"]
            if len(expected) != shown:
                raise SystemExit(
                    f"{status} {cabin} detail adults {shown} != name rule {len(expected)}"
                )
        footer = bucket["economyDetail"]["adults"] + bucket["businessDetail"]["adults"]
        footer_names = _names_for(passengers, status=status, cabin=None, adult=True)
        if len(footer_names) != footer:
            raise SystemExit(
                f"{status} footer adults {footer} != name rule {len(footer_names)}"
            )


def adult_clicks(passengers: list[dict], summary: dict) -> list[dict]:
    clicks = []
    for status, title in CARD_TITLES.items():
        bucket = summary[status]
        footer_names = _names_for(passengers, status=status, cabin=None, adult=True)
        clicks.append(
            {
                "card": title,
                "target": "footer",
                "shownCount": bucket["economyDetail"]["adults"] + bucket["businessDetail"]["adults"],
                "expectedNames": footer_names,
            }
        )
        for cabin, label in CABIN_LABELS.items():
            detail_key = "economyDetail" if cabin == "Y" else "businessDetail"
            clicks.append(
                {
                    "card": title,
                    "target": "cabin",
                    "cabin": label,
                    "shownCount": bucket[detail_key]["adults"],
                    "expectedNames": _names_for(passengers, status=status, cabin=cabin, adult=True),
                }
            )
    return clicks


def _passenger_xml(
    *,
    last: str,
    first: str,
    pnr: str,
    passenger_id: str,
    cabin: str,
    seat: str,
    passenger_type: str,
    revenue: bool,
    checked_in: bool,
    boarded: bool,
    edit_codes: list[str],
) -> str:
    indicators = []
    if revenue:
        indicators.append("Revenue")
    if checked_in or boarded:
        indicators.append("CheckedIn")
    if boarded:
        indicators.append("Boarded")
    indicator_xml = "".join(f"<Indicator>{item}</Indicator>" for item in indicators)
    edit_xml = "".join(f"<EditCode>{code}</EditCode>" for code in edit_codes)
    check_in_status = "true" if checked_in or boarded else "false"
    board_status = "true" if boarded else "false"
    return f"""
        <PassengerInfo>
          <Name_Details>
            <LastName>{last}</LastName>
            <FirstName>{first}</FirstName>
          </Name_Details>
          <PNRLocator nameAssociationID="1">{pnr}</PNRLocator>
          <PassengerID>{passenger_id}</PassengerID>
          <LineNumber>1</LineNumber>
          <BookingClass>Y</BookingClass>
          <Cabin>{cabin}</Cabin>
          <Seat>{seat}</Seat>
          <Destination>BOM</Destination>
          <PassengerType>{passenger_type}</PassengerType>
          <BagCount>0</BagCount>
          <Indicators>{indicator_xml}</Indicators>
          <CheckIn_Info>
            <CheckInStatus>{check_in_status}</CheckInStatus>
          </CheckIn_Info>
          <Boarding_Info>
            <BoardStatus>{board_status}</BoardStatus>
          </Boarding_Info>
          <EditCodeList>{edit_xml}</EditCodeList>
        </PassengerInfo>
    """


def synthetic_manifest_xml() -> str:
    """A GetPassengerListRS body in the same shape the converter reads.

    Every status and cabin has a revenue adult, a revenue adult with a lap
    infant, a CHD child, a non-revenue adult, a revenue employee (type E),
    and a CHD employee. No credentials are included.
    """
    statuses = (
        ("booked", False, False),
        ("checkedIn", True, False),
        ("boarded", True, True),
    )
    kinds = (
        ("REV", "F", True, []),
        ("LAP", "F", True, ["INF"]),
        ("CHD", "F", True, ["CHD"]),
        ("NR", "F", False, []),
        ("EMP", "E", True, []),
        ("EMPCHD", "E", True, ["CHD"]),
    )
    blocks = []
    serial = 1
    for status, checked_in, boarded in statuses:
        for cabin in ("Y", "J"):
            for kind, passenger_type, revenue, edit_codes in kinds:
                blocks.append(
                    _passenger_xml(
                        last=kind,
                        first=f"{cabin}-{status}",
                        pnr=f"P{serial:04d}",
                        passenger_id=f"ID{serial:04d}",
                        cabin=cabin,
                        seat=f"{serial}A",
                        passenger_type=passenger_type,
                        revenue=revenue,
                        checked_in=checked_in,
                        boarded=boarded,
                        edit_codes=edit_codes,
                    )
                )
                serial += 1
    body = "\n".join(blocks)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <GetPassengerListRS>
      <ItineraryInfo>
        <Itinerary>
          <Airline>GF</Airline>
          <Flight>9999</Flight>
          <Origin>DMM</Origin>
          <Destination>BOM</Destination>
        </Itinerary>
      </ItineraryInfo>
      <PassengerInfoList>
        {body}
      </PassengerInfoList>
    </GetPassengerListRS>
  </soap-env:Body>
</soap-env:Envelope>
"""


def _public_passenger(passenger: dict) -> dict:
    """Drop nested blobs the table filter does not read."""
    keep = (
        "lastName",
        "firstName",
        "pnr",
        "passengerId",
        "lineNumber",
        "priorityCode",
        "bookingClass",
        "desiredBookingClass",
        "cabin",
        "seat",
        "destination",
        "passengerType",
        "isStandby",
        "corpId",
        "seniorityDate",
        "bagCount",
        "isCheckedIn",
        "isBoarded",
        "boardingPassIssued",
        "checkInSequence",
        "checkInDate",
        "checkInTime",
        "isRevenue",
        "isThru",
        "isChild",
        "hasInfant",
        "vcrType",
        "ticketNumber",
        "editCodes",
        "groupCode",
        "isGroup",
        "isUnnamedGroup",
        "nameAssociationId",
        "nationality",
    )
    return {key: passenger.get(key) for key in keep}


def scenario(passengers: list[dict], *, flight_number: str, origin: str, date: str, scenario_id: str) -> dict:
    summary = state_summary(passengers)
    _assert_counts_match(passengers, summary)
    public = [_public_passenger(passenger) for passenger in passengers]
    return {
        "id": scenario_id,
        "flightNumber": flight_number,
        "origin": origin,
        "date": date,
        "passengers": public,
        "stateSummary": summary,
        "adultClicks": adult_clicks(public, summary),
        "childNames": sorted(display_name(p) for p in public if p.get("isChild")),
        "staffNames": sorted(display_name(p) for p in public if is_staff(p)),
    }


def build() -> dict:
    sample_xml = SAMPLE_XML.read_text(encoding="utf-8")
    sample_passengers = parse_passenger_list(sample_xml, "GF", "2056", "2026-03-16", "DMM")
    if not any(p.get("isChild") for p in sample_passengers):
        raise SystemExit("sample manifest produced no isChild rows from CHD")
    synthetic_passengers = parse_passenger_list(
        synthetic_manifest_xml(), "GF", "9999", "2026-03-16", "DMM"
    )
    return {
        "scenarios": [
            scenario(
                sample_passengers,
                flight_number="2056",
                origin="DMM",
                date="2026-03-16",
                scenario_id="gf2056-sample",
            ),
            scenario(
                synthetic_passengers,
                flight_number="9999",
                origin="DMM",
                date="2026-03-16",
                scenario_id="synthetic-every-card",
            ),
        ]
    }


def main() -> None:
    json.dump(build(), sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
