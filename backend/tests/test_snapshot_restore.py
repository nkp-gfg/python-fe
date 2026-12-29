"""Tests for the snapshot restore endpoint."""

from copy import deepcopy

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from backend.api.main import app

FLIGHT = "2057"
ORIGIN = "BAH"
DATE = "2026-03-19"
LIVE_COLLECTIONS = ("flight_status", "passenger_list", "reservations")


class FakeCollection:
    """In-memory stand-in for the pymongo calls the restore route makes."""

    def __init__(self):
        self.documents = []

    def insert_one(self, document):
        document.setdefault("_id", ObjectId())
        self.documents.append(deepcopy(document))

    def find_one(self, query, sort=None):
        matches = [d for d in self.documents if _matches(d, query)]
        for field, direction in reversed(sort or []):
            matches.sort(key=lambda d: d.get(field), reverse=direction < 0)
        return deepcopy(matches[0]) if matches else None

    def replace_one(self, query, replacement, upsert=False):
        for index, document in enumerate(self.documents):
            if _matches(document, query):
                self.documents[index] = {
                    **deepcopy(replacement), "_id": document["_id"]}
                return
        if upsert:
            self.insert_one(deepcopy(replacement))

    def count_documents(self, query):
        return sum(1 for d in self.documents if _matches(d, query))


class FakeDatabase(dict):
    def __missing__(self, name):
        self[name] = FakeCollection()
        return self[name]


def _matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict):
            if actual is None or actual > expected["$lte"]:
                return False
        elif actual != expected:
            return False
    return True


def _snapshot(snapshot_type, sequence, data):
    return {
        "flightNumber": FLIGHT,
        "origin": ORIGIN,
        "departureDate": DATE,
        "snapshotType": snapshot_type,
        "sequenceNumber": sequence,
        "data": data,
    }


def _seed_snapshots(db, sequence, gate):
    flight = {"airline": "GF", "flightNumber": FLIGHT,
              "origin": ORIGIN, "departureDate": DATE}
    db["snapshots"].insert_one(_snapshot("flight_status", sequence, {
        **flight, "status": "OPEN", "gate": gate, "_raw": {"xml": "..."},
    }))
    db["snapshots"].insert_one(_snapshot("passenger_list", sequence, {
        **flight, "totalPassengers": 1,
        "passengers": [{"pnr": "ABC123", "lastName": "SMITH"}],
    }))
    db["snapshots"].insert_one(_snapshot("reservations", sequence, {
        "airline": "GF", "flightNumber": FLIGHT, "departureAirport": ORIGIN,
        "departureDate": DATE, "reservations": [{"pnr": "ABC123"}],
    }))


@pytest.fixture()
def db(monkeypatch):
    database = FakeDatabase()
    _seed_snapshots(database, sequence=2, gate="A4")
    monkeypatch.setattr("backend.api.routes.changes.get_db", lambda: database)
    return database


@pytest.fixture()
def client():
    return TestClient(app)


def _restore(client, sequence, **params):
    return client.post(
        f"/flights/{FLIGHT}/snapshots/{sequence}/restore",
        params={"origin": ORIGIN, "date": DATE, **params},
    )


def _live_counts(db):
    return {name: db[name].count_documents({}) for name in LIVE_COLLECTIONS}


def test_restore_writes_snapshot_as_latest_live_document(client, db):
    db["flight_status"].insert_one({
        "flightNumber": FLIGHT, "origin": ORIGIN, "departureDate": DATE,
        "gate": "B9", "fetchedAt": "2000-01-01T00:00:00+00:00",
    })

    response = _restore(client, 2)

    assert response.status_code == 200
    assert [r["sourceSequence"] for r in response.json()["restored"]] == [2, 2, 2]
    latest = db["flight_status"].find_one(
        {"flightNumber": FLIGHT}, sort=[("fetchedAt", -1)])
    assert latest["gate"] == "A4"
    assert "_raw" not in latest
    assert db["flight_status"].count_documents({"gate": "B9"}) == 1


def test_repeated_restore_keeps_one_live_document_per_type(client, db):
    for _ in range(5):
        assert _restore(client, 2).status_code == 200

    assert _live_counts(db) == {name: 1 for name in LIVE_COLLECTIONS}


def test_higher_sequence_reuses_the_restored_document(client, db):
    for sequence in range(2, 7):
        assert _restore(client, sequence).status_code == 200

    assert _live_counts(db) == {name: 1 for name in LIVE_COLLECTIONS}


def test_restore_without_origin_or_date_reuses_the_restored_document(client, db):
    assert _restore(client, 2).status_code == 200
    for _ in range(3):
        response = client.post(f"/flights/{FLIGHT}/snapshots/2/restore")
        assert response.status_code == 200

    assert _live_counts(db) == {name: 1 for name in LIVE_COLLECTIONS}


def test_restoring_another_version_replaces_the_restored_document(client, db):
    _seed_snapshots(db, sequence=3, gate="C1")

    assert _restore(client, 3).status_code == 200
    assert _restore(client, 2).status_code == 200

    assert _live_counts(db) == {name: 1 for name in LIVE_COLLECTIONS}
    assert db["flight_status"].find_one({"flightNumber": FLIGHT})["gate"] == "A4"


def test_restore_without_matching_snapshot_writes_nothing(client, db):
    response = _restore(client, 2, date="2026-03-20")

    assert response.status_code == 404
    assert _live_counts(db) == {name: 0 for name in LIVE_COLLECTIONS}
