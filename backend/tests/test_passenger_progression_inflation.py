"""Passenger progression must not stack overlapping Sabre cabin counters.

Captured ACS_FlightDetailRS responses store Booked, TotalOnBoard, and
TotalBoardingPassIssued on each cabin. Ingestion keeps those as booked,
onBoard, and boardingPasses. The history API returns them unchanged, and the
history tab plots the cabin sums. On-board passengers and issued boarding
passes are already inside Booked, so stacking the three series draws a
passenger total Sabre did not report.

These tests fail while that stack is in place. They pass once the three
series are drawn independently.
"""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.api.routes.flights import get_flight_status_history
from backend.feeder.converter import convert_flight_status
from backend.sabre.client import SabreClient

SAMPLE_DIR = REPO_ROOT / "sample_data" / "sample_xmlfiles"
FRONTEND = REPO_ROOT / "frontend"
CHART_TEST = FRONTEND / "tests" / "passenger-progression-inflation.test.ts"

# Filename stem encodes the departure the feeder asks Sabre for.
DEPARTURES = (
    ("ACS_FlightDetailRS_GF2006_LHR_2026-03-18.xml", "GF", "2006", "LHR", "2026-03-18"),
    ("ACS_FlightDetailRS_GF2006_LHR_2026-03-19.xml", "GF", "2006", "LHR", "2026-03-19"),
    ("ACS_FlightDetailRS_GF2057_BOM_2026-03-19.xml", "GF", "2057", "BOM", "2026-03-19"),
    ("ACS_FlightDetailRS_GF2274_DMM_2026-03-19.xml", "GF", "2274", "DMM", "2026-03-19"),
)


class _Cursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction):
        self._docs.sort(key=lambda doc: doc.get(key) or "", reverse=direction < 0)
        return self

    def limit(self, count):
        self._docs = self._docs[:count]
        return self

    def __iter__(self):
        return iter(self._docs)


class _Collection:
    def __init__(self, docs):
        self._docs = docs

    def find(self, query):
        matched = [
            doc for doc in self._docs
            if all(doc.get(field) == value for field, value in query.items())
        ]
        return _Cursor(matched)


class _Database:
    def __init__(self, flight_status):
        self._flight_status = flight_status

    def __getitem__(self, name):
        if name != "flight_status":
            raise KeyError(name)
        return self._flight_status


def _parse_flight_detail(path: Path):
    """Parse a saved SOAP envelope the same way SabreClient parses a live reply."""
    parsed = SabreClient._parse_xml(path.read_text(encoding="utf-8"))
    client = object.__new__(SabreClient)
    return SabreClient._extract_body(client, parsed, "ns3:ACS_FlightDetailRS")


def _ingest(path: Path, airline: str, flight_number: str, origin: str, departure_date: str):
    raw = _parse_flight_detail(path)
    return convert_flight_status(raw, airline, flight_number, origin, departure_date)


def _history_payload(docs):
    """What GET /flights/{flight}/status/history returns for these stored rows."""
    stored = []
    for index, doc in enumerate(docs):
        row = copy.deepcopy(doc)
        row["_id"] = f"mongo-{index}"
        row["_raw"] = {"marker": "stripped"}
        stored.append(row)

    database = _Database(_Collection(stored))

    def _get_db():
        return database

    original = sys.modules["backend.api.routes.flights"].get_db
    sys.modules["backend.api.routes.flights"].get_db = _get_db
    try:
        sample = docs[0]
        rows = get_flight_status_history(
            sample["flightNumber"],
            origin=sample["origin"],
            date=sample["departureDate"],
            limit=20,
        )
    finally:
        sys.modules["backend.api.routes.flights"].get_db = original
    return rows


def _assert_chart(histories):
    env = os.environ.copy()
    env["NODE_PATH"] = str(FRONTEND / "node_modules")
    completed = subprocess.run(
        ["node", "--experimental-strip-types", str(CHART_TEST)],
        input=json.dumps(histories),
        text=True,
        cwd=str(FRONTEND),
        capture_output=True,
        check=False,
        env=env,
    )
    if completed.returncode != 0:
        raise AssertionError(
            "passenger progression chart drew a stacked height\n"
            f"{completed.stdout}\n{completed.stderr}"
        )


def test_converted_counters_overlap_inside_booked():
    """Booked already includes passengers who are on board or hold a boarding pass."""
    fully_boarded = _ingest(
        SAMPLE_DIR / "ACS_FlightDetailRS_GF2006_LHR_2026-03-18.xml",
        "GF", "2006", "LHR", "2026-03-18",
    )
    counts = fully_boarded["passengerCounts"]
    assert counts["Y"]["booked"] == 38
    assert counts["Y"]["onBoard"] == 38
    assert counts["Y"]["boardingPasses"] == 38
    assert counts["J"]["booked"] == 7
    assert counts["J"]["onBoard"] == 7
    assert counts["J"]["boardingPasses"] == 7

    partial = _ingest(
        SAMPLE_DIR / "ACS_FlightDetailRS_GF2006_LHR_2026-03-19.xml",
        "GF", "2006", "LHR", "2026-03-19",
    )
    partial_counts = partial["passengerCounts"]
    assert partial_counts["Y"]["booked"] == 29
    assert partial_counts["Y"]["onBoard"] == 0
    assert partial_counts["Y"]["boardingPasses"] == 4
    assert partial_counts["J"]["booked"] == 2
    assert partial_counts["J"]["boardingPasses"] == 0

    for label, doc in (("boarded", fully_boarded), ("partial", partial)):
        for cabin, cabin_counts in doc["passengerCounts"].items():
            assert cabin_counts["onBoard"] <= cabin_counts["booked"], cabin
            assert cabin_counts["boardingPasses"] <= cabin_counts["booked"], (label, cabin)


def test_status_history_chart_does_not_stack_overlapping_counts():
    """History responses keep the three counters, and the chart must not add them."""
    histories = []
    for filename, airline, flight_number, origin, departure_date in DEPARTURES:
        doc = _ingest(SAMPLE_DIR / filename, airline, flight_number, origin, departure_date)
        assert doc["flightNumber"] == flight_number
        assert doc["origin"] == origin
        assert doc["departureDate"] == departure_date

        older = copy.deepcopy(doc)
        newer = copy.deepcopy(doc)
        older["fetchedAt"] = "2026-03-19T08:00:00"
        newer["fetchedAt"] = "2026-03-19T09:00:00"
        rows = _history_payload([older, newer])

        assert [row["fetchedAt"] for row in rows] == [
            "2026-03-19T09:00:00",
            "2026-03-19T08:00:00",
        ]
        for row in rows:
            assert "_id" not in row
            assert "_raw" not in row
            assert row["passengerCounts"] == doc["passengerCounts"]
            booked = sum(cabin["booked"] for cabin in row["passengerCounts"].values())
            on_board = sum(cabin["onBoard"] for cabin in row["passengerCounts"].values())
            boarding_passes = sum(cabin["boardingPasses"] for cabin in row["passengerCounts"].values())
            assert booked > 0
            assert on_board <= booked
            assert boarding_passes <= booked
            assert on_board + boarding_passes > 0
        histories.append(rows)

    _assert_chart(histories)
