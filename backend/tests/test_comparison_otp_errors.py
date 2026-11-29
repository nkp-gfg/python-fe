"""Failing specs for swallowed OTP errors in Sabre-versus-OTP comparison.

A caller of GET /compare/flights can put a NUL byte in the comma-separated
flight_numbers list. psycopg2 refuses to quote that value, query_all raises,
and load_otp_flights turns the failure into an empty frame. Flights that
exist in both databases are then reported as present only in Sabre, and
summary.totalOtpFlights is 0.

These tests fail while that behavior remains. They pass once a comparison
either rejects the list or surfaces the database failure instead of
publishing that report, and a later comparison of the same live flight still
shows the operational row.

POSTGRES_URI must point at a PostgreSQL the test can create otp.flight_xml_current in.
The Sabre side is the flight document below, returned by the same find() filter
load_sabre_flights builds. The OTP row is inserted into PostgreSQL and read
by the product's query_all.
"""

import os

import pytest
import psycopg2
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.api.postgres import close_pool
from backend.feeder import comparison as comparison_module
from backend.feeder.comparison import compare_flights_for_date

FLIGHT_NUMBER = "2057"
ORIGIN = "BAH"
FLIGHT_DATE = "2026-03-19"

_SABRE_FLIGHT = {
    "airline": "GF",
    "flightNumber": FLIGHT_NUMBER,
    "origin": ORIGIN,
    "departureDate": FLIGHT_DATE,
    "lastUpdatedAt": "2026-03-19T09:00:00Z",
    "flightSequenceNumber": 1,
    "summary": {
        "status": "ON TIME",
        "gate": "A1",
        "totalPax": 120,
        "checkedIn": 10,
        "boarded": 0,
    },
}


class _FlightCollection:
    """Apply the filter dict load_sabre_flights passes to collection.find."""

    def __init__(self, docs):
        self._docs = docs

    def find(self, query, projection=None):
        matched = []
        for doc in self._docs:
            if doc.get("departureDate") != query.get("departureDate"):
                continue
            flight_number = query.get("flightNumber")
            if isinstance(flight_number, dict) and "$in" in flight_number:
                if doc.get("flightNumber") not in flight_number["$in"]:
                    continue
            if projection:
                matched.append({
                    key: doc.get(key)
                    for key, include in projection.items()
                    if include and key != "_id"
                })
            else:
                matched.append(dict(doc))
        return matched


class _SabreDb:
    def __getitem__(self, name):
        if name != "flights":
            raise KeyError(name)
        return _FlightCollection([_SABRE_FLIGHT])


def _require_postgres_uri():
    uri = os.environ.get("POSTGRES_URI")
    if not uri:
        pytest.fail("POSTGRES_URI must be set to a PostgreSQL database the test can write")
    return uri


@pytest.fixture(scope="module")
def otp_flight():
    uri = _require_postgres_uri()
    conn = psycopg2.connect(uri)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("CREATE SCHEMA IF NOT EXISTS otp")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS otp.flight_xml_current (
            flight_number text,
            scheduled_origin text,
            flight_status text,
            scheduled_departure_utc timestamptz,
            actual_block_off_utc timestamptz,
            actual_block_on_utc timestamptz,
            aircraft_type text,
            passenger_counts jsonb,
            scheduled_departure_local timestamp,
            scheduled_arrival_local timestamp
        )
        """
    )
    cur.execute(
        """
        DELETE FROM otp.flight_xml_current
        WHERE flight_number = %s AND scheduled_origin = %s
        """,
        (FLIGHT_NUMBER, ORIGIN),
    )
    cur.execute(
        """
        INSERT INTO otp.flight_xml_current (
            flight_number, scheduled_origin, flight_status,
            scheduled_departure_utc, aircraft_type, passenger_counts,
            scheduled_departure_local, scheduled_arrival_local
        ) VALUES (
            %s, %s, 'ON TIME',
            '2026-03-19 10:00:00+00', 'A320', '[{"Count": 120}]'::jsonb,
            '2026-03-19 13:00:00', '2026-03-19 18:00:00'
        )
        """,
        (FLIGHT_NUMBER, ORIGIN),
    )
    close_pool()
    yield
    cur.execute(
        """
        DELETE FROM otp.flight_xml_current
        WHERE flight_number = %s AND scheduled_origin = %s
        """,
        (FLIGHT_NUMBER, ORIGIN),
    )
    cur.close()
    conn.close()
    close_pool()


@pytest.fixture
def client(monkeypatch, otp_flight):
    monkeypatch.setattr(comparison_module, "get_db", lambda: _SabreDb())

    def _unavailable():
        raise RuntimeError("fixture database is not used for this test")

    monkeypatch.setattr("backend.api.database.get_db", _unavailable)
    monkeypatch.setattr("backend.api.redis_client.get_redis", _unavailable)
    with TestClient(app) as test_client:
        yield test_client
    close_pool()


def _assert_live_flight_not_reported_missing(response):
    """The live OTP row must not be published as Sabre-only after a failed load."""
    if response.status_code == 200:
        body = response.json()
        summary = body["summary"]
        false_missing = [
            anomaly for anomaly in body["anomalies"]
            if anomaly.get("type") == "SABRE_ONLY"
            and anomaly.get("flightNumber") == FLIGHT_NUMBER
        ]
        assert summary["totalOtpFlights"] >= 1, body
        assert false_missing == [], body
        return

    assert response.status_code in (400, 503), response.text
    assert "SABRE_ONLY" not in response.text


def test_nul_in_flight_numbers_does_not_report_live_flight_as_sabre_only(client):
    forced = client.get(
        "/compare/flights"
        f"?date={FLIGHT_DATE}&flight_numbers={FLIGHT_NUMBER},%00,9999"
    )
    _assert_live_flight_not_reported_missing(forced)

    followed = client.get(
        f"/compare/flights?date={FLIGHT_DATE}&flight_numbers={FLIGHT_NUMBER}"
    )
    assert followed.status_code == 200, followed.text
    body = followed.json()
    assert body["summary"]["totalOtpFlights"] == 1, body
    assert body["summary"]["sabreOnlyFlights"] == 0, body
    assert body["anomalies"] == [], body


def test_worker_comparison_does_not_publish_empty_otp_after_query_error(monkeypatch, otp_flight):
    """Celery run_flight_comparison returns compare_flights_for_date's report unchanged."""
    monkeypatch.setattr(comparison_module, "get_db", lambda: _SabreDb())
    try:
        result = compare_flights_for_date(FLIGHT_DATE, [FLIGHT_NUMBER, "\x00", "9999"])
    except Exception:
        return

    false_missing = [
        anomaly for anomaly in result["anomalies"]
        if anomaly.get("type") == "SABRE_ONLY"
        and anomaly.get("flightNumber") == FLIGHT_NUMBER
    ]
    assert result["summary"]["totalOtpFlights"] >= 1, result
    assert false_missing == [], result
