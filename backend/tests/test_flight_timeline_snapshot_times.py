"""Flight timeline snapshot timestamps.

GET /flights/{flight_number}/timeline must stamp each SNAPSHOT_TAKEN event
with the capturedAt value store_snapshot persisted, and sort that event among
gate, check-in, and boarding changes by that time.

The request carries no credentials. Ingestion is performed through
store_snapshot, diff_flight_status, diff_passenger_list, and store_changes.

These tests fail while the timeline reads the snapshot wrapper's fetchedAt
field, which store_snapshot never writes.
"""

import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.api.routes.changes import router
from backend.feeder.differ import diff_flight_status, diff_passenger_list
from backend.feeder.storage import init_db, store_changes, store_snapshot

# Same router the application mounts in backend/api/main.py. No auth dependency.
app = FastAPI()
app.include_router(router)

FLIGHT = "2057"
OTHER_FLIGHT = "1999"
ORIGIN = "BAH"
DATE = "2026-03-19"
AIRLINE = "GF"

# Capture instants, in the format storage._now_iso and differ._now_iso write.
T_PAX_OPEN = "2026-03-19T08:00:00Z"
T_GATE_A = "2026-03-19T08:30:00Z"
T_GATE_B = "2026-03-19T08:45:00Z"
T_GATE_CHANGE = "2026-03-19T08:45:05Z"
T_CHECKED_IN_SNAP = "2026-03-19T09:00:00Z"
T_CHECKED_IN = "2026-03-19T09:00:05Z"
T_BOARDED_SNAP = "2026-03-19T10:00:00Z"
T_BOARDED = "2026-03-19T10:00:05Z"
T_LATE_STATUS = "2026-03-19T11:00:00Z"
T_OTHER_FLIGHT = "2026-03-19T08:50:00Z"


class _Clock:
    def __init__(self, instant: str):
        self.instant = instant

    def __call__(self) -> str:
        return self.instant


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_mongo(client: MongoClient, proc: subprocess.Popen, log_path: Path):
    last_error = None
    for _ in range(100):
        if proc.poll() is not None:
            log_text = log_path.read_text(errors="replace") if log_path.exists() else ""
            raise RuntimeError(
                f"mongod exited with code {proc.returncode}\n{log_text}"
            )
        try:
            client.admin.command("ping")
            return
        except Exception as exc:  # server not up yet
            last_error = exc
            time.sleep(0.1)
    log_text = log_path.read_text(errors="replace") if log_path.exists() else ""
    raise RuntimeError(f"mongod did not accept connections: {last_error}\n{log_text}")


@pytest.fixture(scope="module")
def mongo_db():
    """Real MongoDB. Uses MONGODB_URI when set, otherwise starts mongod."""
    proc = None
    tmp = None
    uri = os.environ.get("MONGODB_URI")
    if uri:
        client = MongoClient(uri, serverSelectionTimeoutMS=10_000)
        client.admin.command("ping")
        database = client["falconeye_timeline_snapshot_times"]
    else:
        mongod = shutil.which("mongod")
        if not mongod:
            pytest.fail(
                "mongod is not on PATH and MONGODB_URI is unset. "
                "These tests store snapshots in MongoDB and read them back "
                "through the flight timeline route."
            )
        tmp = tempfile.TemporaryDirectory(prefix="fe-timeline-mongo-")
        log_path = Path(tmp.name) / "mongod.log"
        port = _free_port()
        proc = subprocess.Popen(
            [
                mongod,
                "--dbpath",
                tmp.name,
                "--port",
                str(port),
                "--bind_ip",
                "127.0.0.1",
                "--logpath",
                str(log_path),
                "--nounixsocket",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        client = MongoClient(
            f"mongodb://127.0.0.1:{port}",
            serverSelectionTimeoutMS=10_000,
        )
        _wait_for_mongo(client, proc, log_path)
        database = client["falconeye"]

    yield database

    client.drop_database(database.name)
    client.close()
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    if tmp is not None:
        tmp.cleanup()


def _passenger(checked_in: bool, boarded: bool) -> dict:
    return {
        "passengers": [
            {
                "pnr": "ABC123",
                "lastName": "SMITH",
                "firstName": "JOHN",
                "isCheckedIn": checked_in,
                "isBoarded": boarded,
                "cabin": "Y",
                "bookingClass": "V",
                "seat": "21A",
                "bagCount": 1,
                "passengerType": "F",
            }
        ]
    }


def _flight_status(status: str, gate: str) -> dict:
    return {"status": status, "gate": gate}


def _ingest(database, clock: _Clock):
    """Write snapshots and the changes those snapshots produce."""
    import backend.api.database as api_database

    api_database._client = database.client
    api_database._db = database
    init_db(database)

    flight_info = {
        "airline": AIRLINE,
        "flightNumber": FLIGHT,
        "origin": ORIGIN,
        "departureDate": DATE,
    }

    def snap(instant: str, snapshot_type: str, data: dict) -> tuple[str, dict]:
        clock.instant = instant
        snapshot_id, _checksum, _is_dup = store_snapshot(
            request_id="req-timeline-test",
            airline=AIRLINE,
            flight_number=FLIGHT,
            origin=ORIGIN,
            departure_date=DATE,
            snapshot_type=snapshot_type,
            data=data,
        )
        return snapshot_id, data

    clock.instant = T_OTHER_FLIGHT
    store_snapshot(
        request_id="req-other-flight",
        airline=AIRLINE,
        flight_number=OTHER_FLIGHT,
        origin=ORIGIN,
        departure_date=DATE,
        snapshot_type="flight_status",
        data=_flight_status("OPEN", "Z9"),
    )

    pax_open_id, pax_open = snap(T_PAX_OPEN, "passenger_list", _passenger(False, False))
    status_a_id, status_a = snap(T_GATE_A, "flight_status", _flight_status("OPEN", "A1"))
    status_b_id, status_b = snap(T_GATE_B, "flight_status", _flight_status("OPEN", "B4"))

    clock.instant = T_GATE_CHANGE
    store_changes(
        diff_flight_status(
            {"snapshotId": status_a_id, "data": status_a},
            {"snapshotId": status_b_id, "data": status_b},
            flight_info,
        )
    )

    pax_in_id, pax_in = snap(
        T_CHECKED_IN_SNAP, "passenger_list", _passenger(True, False)
    )
    clock.instant = T_CHECKED_IN
    store_changes(
        diff_passenger_list(
            {"snapshotId": pax_open_id, "data": pax_open},
            {"snapshotId": pax_in_id, "data": pax_in},
            flight_info,
        )
    )

    pax_board_id, pax_board = snap(
        T_BOARDED_SNAP, "passenger_list", _passenger(True, True)
    )
    clock.instant = T_BOARDED
    store_changes(
        diff_passenger_list(
            {"snapshotId": pax_in_id, "data": pax_in},
            {"snapshotId": pax_board_id, "data": pax_board},
            flight_info,
        )
    )

    snap(T_LATE_STATUS, "flight_status", _flight_status("BOARDING", "B4"))


def _identity(event: dict):
    details = event.get("details") or {}
    if event["eventType"] == "SNAPSHOT_TAKEN":
        return (
            event["eventType"],
            event["timestamp"],
            details.get("snapshotType"),
            details.get("sequenceNumber"),
        )
    return (event["eventType"], event["timestamp"], None, None)


def _expected_from_store(database) -> list[tuple]:
    query = {"flightNumber": FLIGHT, "origin": ORIGIN, "departureDate": DATE}
    expected = []
    for snap in database["snapshots"].find(query):
        expected.append(
            (
                "SNAPSHOT_TAKEN",
                snap["capturedAt"],
                snap["snapshotType"],
                snap["sequenceNumber"],
            )
        )
    for change in database["changes"].find(query):
        expected.append((change["changeType"], change["detectedAt"], None, None))
    expected.sort(key=lambda row: row[1])
    return expected


def test_timeline_orders_snapshots_by_stored_capture_time(mongo_db, monkeypatch):
    clock = _Clock(T_PAX_OPEN)
    monkeypatch.setattr("backend.feeder.storage._now_iso", clock)
    monkeypatch.setattr("backend.feeder.differ._now_iso", clock)
    _ingest(mongo_db, clock)

    stored = list(
        mongo_db["snapshots"].find(
            {"flightNumber": FLIGHT, "origin": ORIGIN, "departureDate": DATE}
        )
    )
    captured = {doc["capturedAt"] for doc in stored}
    assert captured == {
        T_PAX_OPEN,
        T_GATE_A,
        T_GATE_B,
        T_CHECKED_IN_SNAP,
        T_BOARDED_SNAP,
        T_LATE_STATUS,
    }

    change_types = sorted(
        doc["changeType"]
        for doc in mongo_db["changes"].find({"flightNumber": FLIGHT})
    )
    assert change_types == ["BOARDED", "CHECKED_IN", "GATE_CHANGE"]

    expected = _expected_from_store(mongo_db)
    # The later flight-status capture must sit after check-in and boarding,
    # and the first manifest capture must sit before the gate change.
    expected_types = [row[0] for row in expected]
    assert expected_types.index("SNAPSHOT_TAKEN") < expected_types.index("GATE_CHANGE")
    late_capture = max(row[1] for row in expected if row[0] == "SNAPSHOT_TAKEN")
    boarded_at = next(row[1] for row in expected if row[0] == "BOARDED")
    assert late_capture > boarded_at

    client = TestClient(app)
    # No Authorization header: the route is mounted without an auth dependency.
    requests = [
        client.get(f"/flights/{FLIGHT}/timeline", headers={}),
        client.get(
            f"/flights/{FLIGHT}/timeline",
            params={"origin": ORIGIN, "date": DATE},
            headers={},
        ),
    ]
    for response in requests:
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["flightNumber"] == FLIGHT
        assert body["origin"] in (None, ORIGIN)
        assert body["eventCount"] == len(body["events"]) == len(expected)
        assert [_identity(event) for event in body["events"]] == expected
        snapshot_events = [
            event for event in body["events"] if event["eventType"] == "SNAPSHOT_TAKEN"
        ]
        assert snapshot_events
        assert all(event["timestamp"] for event in snapshot_events)
