"""Test fixtures for API tests that talk to a local MongoDB.

The URI is fixed to loopback before the app is imported so a developer .env
cannot redirect these tests at another database.
"""

import os

os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"

import pytest
from fastapi.testclient import TestClient


class _RedisPing:
    """Stand-in for the Redis ping in application startup.

    Restore and the passenger/flight reads under test do not use Redis.
    """

    def ping(self):
        return True


@pytest.fixture(scope="session")
def client():
    import backend.api.main as main

    main.get_redis = lambda: _RedisPing()
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture
def db(client):
    import backend.api.database as database
    import backend.api.routes.flights as flights

    database_handle = database.get_db()
    names = (
        "snapshots",
        "passenger_list",
        "flight_status",
        "reservations",
        "changes",
        "flights",
    )
    for name in names:
        database_handle[name].delete_many({})
    flights._dashboard_cache.clear()
    yield database_handle
    for name in names:
        database_handle[name].delete_many({})
    flights._dashboard_cache.clear()
