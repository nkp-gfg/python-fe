"""Tests that flight and data-audit routes share the bounded query pool."""

import os
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import anyio
import pytest

from backend.api import query_pool
from backend.api.main import app

CONCURRENT_REQUESTS = query_pool.MAX_WORKERS * 3


class BlockingQueries:
    """Holds every database call open so in-flight query threads can be counted."""

    def __init__(self):
        self._lock = threading.Lock()
        self._release = threading.Event()
        self.thread_ids = set()
        self.calls = 0

    def block(self):
        with self._lock:
            self.calls += 1
            self.thread_ids.add(threading.get_ident())
        if not self._release.wait(timeout=30):
            raise TimeoutError("queries were not released")

    def release(self):
        self._release.set()

    def wait_until_settled(self, timeout=10.0, settle=0.5):
        deadline = time.monotonic() + timeout
        last, since = None, time.monotonic()
        while time.monotonic() < deadline:
            with self._lock:
                sample = (self.calls, len(self.thread_ids))
            if sample != last:
                last, since = sample, time.monotonic()
            elif sample[0] > 0 and time.monotonic() - since >= settle:
                break
            time.sleep(0.02)
        return len(self.thread_ids)


class FakeCollection:
    def __init__(self, queries):
        self._queries = queries

    def aggregate(self, pipeline, allowDiskUse=False):
        self._queries.block()
        return []

    def find(self, *args, **kwargs):
        self._queries.block()
        return []

    def find_one(self, *args, **kwargs):
        self._queries.block()
        return None


class FakeDatabase:
    def __init__(self, queries):
        self._queries = queries

    def __getitem__(self, name):
        return FakeCollection(self._queries)


async def _get(path, query):
    status = {}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            status["code"] = message["status"]

    await app({
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": [],
        "client": ("127.0.0.1", 40000),
        "server": ("testserver", 80),
        "root_path": "",
    }, receive, send)
    return status.get("code")


def _send_concurrently(path, query, count):
    codes = []

    async def run():
        async def one():
            codes.append(await _get(path, query))

        async with anyio.create_task_group() as tg:
            for _ in range(count):
                tg.start_soon(one)

    thread = threading.Thread(target=anyio.run, args=(run,))
    thread.start()
    return thread, codes


@pytest.mark.parametrize("path,query", [
    ("/flights", ""),
    ("/flights", "date=1999-01-01"),
    ("/flights/99999/dashboard", "date=1999-01-01"),
    ("/data-audit/99999/compare", "date=1999-01-01"),
    ("/data-audit/99999/passengers", "date=1999-01-01"),
])
def test_query_threads_stay_within_pool_size(path, query):
    queries = BlockingQueries()
    db = FakeDatabase(queries)

    def query_all(sql, params=None):
        queries.block()
        return []

    with (
        patch("backend.api.routes.flights.get_db", lambda: db),
        patch("backend.api.routes.data_audit.get_db", lambda: db),
        patch("backend.api.routes.data_audit.query_all", query_all),
    ):
        thread, codes = _send_concurrently(path, query, CONCURRENT_REQUESTS)
        try:
            query_threads = queries.wait_until_settled()
        finally:
            queries.release()
            thread.join(timeout=30)

    assert not thread.is_alive()
    assert len(codes) == CONCURRENT_REQUESTS
    assert all(code < 500 for code in codes), codes
    assert 0 < query_threads <= query_pool.MAX_WORKERS
