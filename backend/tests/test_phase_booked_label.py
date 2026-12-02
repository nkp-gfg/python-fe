"""Phase-journey booked count is the not-checked-in remainder.

The route handler under test builds the payload the Journey tab renders.
UI assertions live in frontend/tests/phase-booked-label.test.tsx. They fail
while that tab, its detail panel, and its comparison chart label the
remainder "Booked".

Run the UI suite directly:

    PYTHONPATH=/tmp/pydeps python3 backend/tests/test_phase_booked_label.py --json >/tmp/phase-journey.json
    cd frontend && node --import tsx --test --test-force-exit tests/phase-booked-label.test.tsx

Or this module, which launches the same UI suite:

    PYTHONPATH=/tmp/pydeps python3 -m pytest backend/tests/test_phase_booked_label.py -q
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

FLIGHT = "2057"
ORIGIN = "BAH"
DATE = "2026-03-19"


def _passenger(pnr: str, *, checked_in: bool, boarded: bool) -> dict:
    return {
        "pnr": pnr,
        "lastName": "DOE",
        "firstName": pnr,
        "cabin": "Y",
        "isRevenue": True,
        "passengerType": "F",
        "isChild": False,
        "hasInfant": False,
        "isCheckedIn": checked_in,
        "isBoarded": boarded,
        "editCodes": [],
        "seat": "1A" if checked_in or boarded else "",
    }


def _manifest(spec: list[tuple[str, bool, bool]]) -> list[dict]:
    return [
        _passenger(pnr, checked_in=checked_in, boarded=boarded)
        for pnr, checked_in, boarded in spec
    ]


# Ten reservations. Check-in snapshot: four still outside the airport process,
# six checked in, nobody boarded. Boarding snapshot: two still not checked in,
# three checked in but not boarded, five boarded.
CHECK_IN_SPEC = (
    [("P1", False, False), ("P2", False, False), ("P3", False, False), ("P4", False, False)]
    + [("P5", True, False), ("P6", True, False), ("P7", True, False),
       ("P8", True, False), ("P9", True, False), ("P10", True, False)]
)
BOARDING_SPEC = (
    [("P1", False, False), ("P2", False, False)]
    + [("P3", True, False), ("P4", True, False), ("P5", True, False)]
    + [("P6", True, True), ("P7", True, True), ("P8", True, True),
       ("P9", True, True), ("P10", True, True)]
)


def _counts(passengers: list[dict]) -> dict:
    """Count from passenger flags. Independent of the summary buckets."""
    not_checked_in = sum(
        1 for pax in passengers if not pax["isCheckedIn"] and not pax["isBoarded"]
    )
    checked_in_only = sum(
        1 for pax in passengers if pax["isCheckedIn"] and not pax["isBoarded"]
    )
    boarded = sum(1 for pax in passengers if pax["isBoarded"])
    return {
        "total": len(passengers),
        "notCheckedIn": not_checked_in,
        "checkedInOnly": checked_in_only,
        "boarded": boarded,
    }


def _match(doc: dict, query: dict) -> bool:
    for key, expected in query.items():
        if doc.get(key) != expected:
            return False
    return True


class _Cursor:
    def __init__(self, docs: list[dict]):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        self._docs.sort(key=lambda doc: doc.get(key) or 0, reverse=direction < 0)
        return self

    def __iter__(self):
        return iter(self._docs)


class _Collection:
    def __init__(self, docs: list[dict]):
        self._docs = docs

    def find(self, query):
        return _Cursor([doc for doc in self._docs if _match(doc, query)])

    def find_one(self, query, sort=None):
        matched = [doc for doc in self._docs if _match(doc, query)]
        return matched[0] if matched else None


class _DB:
    def __init__(self, collections: dict[str, list[dict]]):
        self._collections = collections

    def __getitem__(self, name: str) -> _Collection:
        return _Collection(self._collections.get(name, []))


def _snapshot(snapshot_type: str, sequence: int, captured_at: str, data: dict) -> dict:
    return {
        "flightNumber": FLIGHT,
        "origin": ORIGIN,
        "departureDate": DATE,
        "snapshotType": snapshot_type,
        "sequenceNumber": sequence,
        "capturedAt": captured_at,
        "data": data,
    }


def build_case() -> dict:
    """Run get_phase_journey against an in-memory snapshot store.

    The store stands in for MongoDB only. Phase derivation, passenger
    bucketing, and transition flows are the route's own functions.
    """
    from backend.api.routes import flights

    check_in_pax = _manifest(CHECK_IN_SPEC)
    boarding_pax = _manifest(BOARDING_SPEC)
    snapshots = [
        _snapshot(
            "flight_status",
            1,
            "2026-03-19T08:00:00Z",
            {"status": "OPENCI", "boarding": {"indicator": ""}, "gate": "A1"},
        ),
        _snapshot(
            "flight_status",
            2,
            "2026-03-19T09:00:00Z",
            {"status": "OPENCI", "boarding": {"indicator": "BDG"}, "gate": "A1"},
        ),
        _snapshot(
            "passenger_list",
            1,
            "2026-03-19T08:05:00Z",
            {"passengers": check_in_pax},
        ),
        _snapshot(
            "passenger_list",
            2,
            "2026-03-19T09:05:00Z",
            {"passengers": boarding_pax},
        ),
    ]
    flights.get_db = lambda: _DB({"snapshots": snapshots, "reservations": []})
    journey = flights.get_phase_journey(FLIGHT, ORIGIN, DATE)

    boarding_doc = {
        "passengers": boarding_pax,
        "totalPassengers": len(boarding_pax),
        "adultCount": len(boarding_pax),
        "childCount": 0,
        "infantCount": 0,
        "totalSouls": len(boarding_pax),
        "origin": ORIGIN,
        "departureDate": DATE,
        "departureGate": "A1",
    }
    status_doc = {
        "status": "OPENCI",
        "boarding": {"indicator": "BDG"},
        "gate": "A1",
        "origin": ORIGIN,
        "departureDate": DATE,
        "jumpSeat": {"cockpit": 0, "cabin": 0},
    }
    dashboard = flights._build_dashboard_payload(
        status_doc,
        boarding_doc,
        ORIGIN,
        DATE,
        {},
        None,
        None,
        None,
    )

    return {
        "flightNumber": FLIGHT,
        "origin": ORIGIN,
        "date": DATE,
        "journey": journey,
        "expected": {
            "CHECK_IN": _counts(check_in_pax),
            "BOARDING": _counts(boarding_pax),
        },
        "dashboard": dashboard,
    }


def test_phase_surfaces_do_not_call_the_remainder_booked():
    """Fail while Journey labels the not-checked-in remainder as Booked."""
    env = os.environ.copy()
    pythonpath = env.get("PYTHONPATH", "")
    extra = "/tmp/pydeps"
    if extra not in pythonpath.split(":"):
        env["PYTHONPATH"] = extra + (":" + pythonpath if pythonpath else "")
    env["PYTHON"] = sys.executable
    frontend = os.path.join(ROOT, "frontend")
    completed = subprocess.run(
        ["node", "--import", "tsx", "--test", "--test-force-exit", "tests/phase-booked-label.test.tsx"],
        cwd=frontend,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    assert completed.returncode == 0, completed.stderr or completed.stdout


if __name__ == "__main__":
    if "--json" in sys.argv:
        json.dump(build_case(), sys.stdout)
        sys.stdout.write("\n")
    else:
        raise SystemExit("pass --json to print the phase-journey case")
