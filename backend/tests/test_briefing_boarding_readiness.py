"""Departure briefing must score boarding from passengers who boarded.

The dashboard already returns boarding-pass issuance and boarded passengers
as separate figures. These tests render the briefing surfaces with that
payload and require the Boarding bar, its bar width, and the 25 percent
weight inside Departure Readiness to follow the boarded percentage. The
issuance figure has to stay visible under a passes-issued label, and the
Boarded snapshot has to keep showing the boarded percentage.

They fail while issuance is copied into the Boarding bar.
"""

import json
import os
import subprocess
import unittest

from backend.api.routes.flights import _build_dashboard_payload
from backend.feeder.converter import convert_passenger_list


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RENDER = os.path.join(
    ROOT, "frontend", "tests", "briefing-readiness", "render.mjs"
)


def js_round(value: float) -> int:
    """Match JavaScript Math.round for these non-negative gauge inputs."""
    return int(value + 0.5)


def expected_overall(insights: dict) -> int:
    return js_round(
        insights["seatOccupancy"]["seatPct"] * 0.3
        + insights["boardingRate"]["boardedPct"] * 0.25
        + insights["ticketStatus"]["ticketPct"] * 0.2
        + insights["documentCompliance"]["DOCS"]["pct"] * 0.15
        + insights["baggage"]["dataAvailablePct"] * 0.1
    )


def issuance_weighted_overall(insights: dict) -> int:
    return js_round(
        insights["seatOccupancy"]["seatPct"] * 0.3
        + insights["boardingPasses"]["issuedPct"] * 0.25
        + insights["ticketStatus"]["ticketPct"] * 0.2
        + insights["documentCompliance"]["DOCS"]["pct"] * 0.15
        + insights["baggage"]["dataAvailablePct"] * 0.1
    )


def passenger(index: int, *, boarded: bool, issued: bool) -> dict:
    return {
        "stl19:Name_Details": {
            "stl19:LastName": "PAX",
            "stl19:FirstName": f"N{index}",
        },
        "stl19:PNRLocator": {"#text": f"PNR{index:03d}"},
        "stl19:Seat": f"{index + 1}A",
        "stl19:BagCount": "1",
        "stl19:BoardingPassFlag": "true" if issued else "false",
        "stl19:PassengerType": "F",
        "stl19:Cabin": "Y",
        "stl19:BookingClass": "Y",
        "stl19:CheckIn_Info": {"stl19:CheckInStatus": "true"},
        "stl19:Boarding_Info": {"stl19:BoardStatus": "true" if boarded else "false"},
        "stl19:VCR_Info": {
            "stl19:VCR_Data": {
                "stl19:SerialNumber": f"999000000{index}",
                "@type": "ETKT",
            }
        },
        "stl19:EditCodeList": {"stl19:EditCode": "DOCS"},
        "stl19:Indicators": {"stl19:Indicator": "Revenue"},
    }


def dashboard_for(flags: list[tuple[bool, bool]]) -> tuple[dict, dict]:
    raw = {
        "stl19:ItineraryInfo": {
            "stl19:Itinerary": {"stl19:Destination": "LHR"},
        },
        "stl19:PassengerInfoList": {
            "stl19:PassengerInfo": [
                passenger(i, boarded=boarded, issued=issued)
                for i, (boarded, issued) in enumerate(flags)
            ]
        },
    }
    passenger_list = convert_passenger_list(
        raw, "GF", "2057", "2026-12-01", "BAH"
    )
    flight_status = {
        "status": "OPENCI",
        "origin": "BAH",
        "boarding": {"indicator": ""},
        "gate": "A1",
    }
    dashboard = _build_dashboard_payload(
        flight_status,
        passenger_list,
        "BAH",
        "2026-12-01",
        {},
    )
    return passenger_list, dashboard


def render(dashboard: dict) -> dict:
    completed = subprocess.run(
        ["node", RENDER],
        input=json.dumps(dashboard),
        text=True,
        capture_output=True,
        cwd=os.path.dirname(RENDER),
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            "briefing render failed\n"
            f"stdout={completed.stdout}\nstderr={completed.stderr}"
        )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            "briefing render did not return JSON\n"
            f"stdout={completed.stdout}\nstderr={completed.stderr}"
        ) from exc


class BriefingBoardingReadinessTests(unittest.TestCase):
    def assert_view(self, view: dict, insights: dict, where: str) -> None:
        boarded = insights["boardingRate"]["boardedPct"]
        issued = insights["boardingPasses"]["issuedPct"]
        self.assertEqual(
            view["boardingBar"],
            boarded,
            f"{where} Boarding bar follows pass issuance",
        )
        self.assertEqual(
            view["boardingBarWidth"],
            boarded,
            f"{where} Boarding bar width follows pass issuance",
        )
        self.assertEqual(
            view["overall"],
            expected_overall(insights),
            f"{where} Departure Readiness weights pass issuance as boarding",
        )
        self.assertEqual(view["expectedOverall"], expected_overall(insights))
        self.assertEqual(
            view["boardedSnapshot"],
            boarded,
            f"{where} Boarded snapshot changed",
        )
        self.assertEqual(
            view["passesIssued"],
            issued,
            f"{where} boarding-pass figure is not labeled passes issued",
        )
        if boarded != issued:
            self.assertNotEqual(view["boardingBar"], issued, where)
            self.assertNotEqual(
                view["overall"],
                issuance_weighted_overall(insights),
                where,
            )

    def assert_scenario(self, flags: list[tuple[bool, bool]]) -> None:
        passenger_list, dashboard = dashboard_for(flags)
        insights = dashboard["insights"]
        self.assertIsNotNone(insights)
        issued_flags = [issued for _, issued in flags]
        boarded_flags = [boarded for boarded, _ in flags]
        self.assertEqual(
            [p["boardingPassIssued"] for p in passenger_list["passengers"]],
            issued_flags,
        )
        self.assertEqual(
            [p["isBoarded"] for p in passenger_list["passengers"]],
            boarded_flags,
        )
        self.assertEqual(insights["boardingPasses"]["issued"], sum(issued_flags))
        self.assertEqual(insights["boardingRate"]["boarded"], sum(boarded_flags))
        self.assertEqual(
            insights["boardingPasses"]["issuedPct"],
            round(sum(issued_flags) / len(flags) * 100, 1),
        )
        self.assertEqual(
            insights["boardingRate"]["boardedPct"],
            round(sum(boarded_flags) / len(flags) * 100, 1),
        )
        rendered = render(dashboard)
        self.assert_view(rendered["briefing"], insights, "BriefingTab")
        self.assert_view(
            rendered["decisionBriefing"], insights, "DecisionBriefing"
        )

    def test_check_in_passes_issued_nobody_boarded(self) -> None:
        passenger_list, dashboard = dashboard_for([(False, True)] * 10)
        self.assertEqual(dashboard["flightPhase"]["phase"], "CHECK_IN")
        self.assertEqual(
            [p["boardingPassIssued"] for p in passenger_list["passengers"]],
            [True] * 10,
        )
        self.assertEqual(
            [p["isBoarded"] for p in passenger_list["passengers"]],
            [False] * 10,
        )
        self.assert_scenario([(False, True)] * 10)

    def test_partial_boarding_below_issuance(self) -> None:
        flags = [(True, True)] * 2 + [(False, True)] * 6 + [(False, False)] * 2
        _, dashboard = dashboard_for(flags)
        self.assertEqual(dashboard["flightPhase"]["phase"], "BOARDING")
        self.assert_scenario(flags)

    def test_boarded_count_exceeds_passes_issued(self) -> None:
        flags = [(True, True)] * 4 + [(True, False)] * 6
        self.assert_scenario(flags)


if __name__ == "__main__":
    unittest.main()
