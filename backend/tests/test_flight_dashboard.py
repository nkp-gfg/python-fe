"""Tests for the flight dashboard and tree endpoints' MongoDB fan-out."""

import asyncio
import threading
import time

import httpx
import pytest
from httpx import ASGITransport

from backend.api.main import app
from backend.api.routes import flights

ORIGIN_DATE = "origin=BAH&date=2026-03-19"


class BlockingCollection:
    """Collection whose reads block the calling thread until released, like pymongo's socket reads."""

    def __init__(self, store):
        self._store = store

    def find_one(self, *args, **kwargs):
        self._store.enter()
        return None

    def find(self, *args, **kwargs):
        self._store.enter()
        return []


class BlockingDatabase:
    def __init__(self):
        self._lock = threading.Lock()
        self._release = threading.Event()
        self.current = 0
        self.peak = 0
        self.total = 0

    def __getitem__(self, name):
        return BlockingCollection(self)

    def enter(self):
        with self._lock:
            self.current += 1
            self.total += 1
            self.peak = max(self.peak, self.current)
        self._release.wait()
        with self._lock:
            self.current -= 1

    def release(self):
        self._release.set()

    async def wait_until_reads_settle(self, timeout=3.0):
        deadline = time.monotonic() + timeout
        last, stable_since = None, None
        while time.monotonic() < deadline:
            current = self.current
            if current and current == last:
                if stable_since is None:
                    stable_since = time.monotonic()
                elif time.monotonic() - stable_since >= 0.2:
                    return
            else:
                last, stable_since = current, None
            await asyncio.sleep(0.02)


@pytest.fixture
def database(monkeypatch):
    db = BlockingDatabase()
    monkeypatch.setattr(flights, "get_db", lambda: db)
    flights._dashboard_cache.clear()
    flights._missing_flight_cache.clear()
    yield db
    db.release()
    flights._dashboard_cache.clear()
    flights._missing_flight_cache.clear()


async def _burst(db, paths, while_blocked=None):
    """Issue all requests concurrently, observe reads while MongoDB is stalled, then release."""
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", timeout=30.0
    ) as client:
        pending = asyncio.gather(*(client.get(path) for path in paths))
        try:
            await db.wait_until_reads_settle()
            extra = await while_blocked(client) if while_blocked else None
        finally:
            db.release()
        return await pending, extra


def _assert_reads_bounded(db, paths):
    responses, _ = asyncio.run(_burst(db, paths))
    assert db.peak <= flights._DASHBOARD_QUERY_WORKERS
    assert [r.status_code for r in responses] == [404] * len(paths)


def test_dashboard_misses_share_bounded_query_pool(database):
    _assert_reads_bounded(
        database, [f"/flights/{91000 + i}/dashboard?{ORIGIN_DATE}" for i in range(8)]
    )


def test_tree_misses_share_bounded_query_pool(database):
    _assert_reads_bounded(
        database, [f"/flights/{92000 + i}/tree?{ORIGIN_DATE}" for i in range(8)]
    )


def test_snapshot_sequence_misses_share_bounded_query_pool(database, monkeypatch):
    def snapshot_lookup(db, *args, **kwargs):
        return db["snapshots"].find_one()

    monkeypatch.setattr(flights, "get_snapshot_data_as_of", snapshot_lookup)
    paths = [
        f"/flights/{93000 + i}/{'dashboard' if i % 2 == 0 else 'tree'}"
        f"?{ORIGIN_DATE}&snapshot_sequence={i + 1}"
        for i in range(8)
    ]
    _assert_reads_bounded(database, paths)


async def _get_each(paths):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return [await client.get(path) for path in paths]


def test_unknown_flight_skips_secondary_queries(database):
    database.release()
    responses = asyncio.run(_get_each([f"/flights/94000/dashboard?{ORIGIN_DATE}"]))
    assert responses[0].status_code == 404
    # Only flight status and passenger list are read before the 404.
    assert database.total == 2


def test_repeated_miss_is_served_from_cache(database):
    database.release()
    paths = [f"/flights/95000/{route}?{ORIGIN_DATE}" for route in ("dashboard", "tree") * 5]
    responses = asyncio.run(_get_each(paths))
    assert [r.status_code for r in responses] == [404] * len(paths)
    assert database.total == 2


def test_health_responds_while_dashboard_queries_are_blocked(database):
    paths = [f"/flights/{96000 + i}/dashboard?{ORIGIN_DATE}" for i in range(45)]

    async def health(client):
        return await asyncio.wait_for(client.get("/health/app"), timeout=2.0)

    responses, health_response = asyncio.run(_burst(database, paths, health))
    assert health_response.status_code == 200
    assert database.peak <= flights._DASHBOARD_QUERY_WORKERS
    assert all(r.status_code == 404 for r in responses)
