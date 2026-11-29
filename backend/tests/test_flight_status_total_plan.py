"""Flight-status ingestion must keep the ACS flight-level plan total.

Sabre ACS_FlightDetailRS carries TotalPlan beside PassengerCounts and JumpSeat.
POST /flights/ingest parses that response, convert_flight_status stores the
status document, and GET /flights builds the list the operations board reads.
These tests fail while TotalPlan is dropped, and pass once the stored document
and the flight list both expose it as totalPlan.

The HTTP stand-in replaces only the Sabre socket. Parsing, conversion, storage,
and the list projection are the application code. Other Sabre actions return
HTTP 500 so the feeder records those calls as failed; flight status is stored
before those calls, which is the path under test.

Left untested, because they do not publish this figure next to cabin counts:
batch ingestion (POST /flights/ingest/batch) calls the same run_feeder path;
diff_flight_status and snapshot-compare metrics never included cabin counts
either, so they are a separate projection.
"""

import os
import re
from pathlib import Path

os.environ["MONGODB_URI"] = os.environ.get(
    "MONGODB_URI", "mongodb://127.0.0.1:27017")
os.environ["SABRE_API_DELAY_SECONDS"] = "0"
os.environ["SABRE_BASE_URL"] = "http://127.0.0.1:9"
os.environ["SABRE_CPAID"] = "GF"
os.environ["SABRE_USERNAME"] = "placeholder"
os.environ["SABRE_PASSWORD"] = "placeholder"
os.environ["SABRE_PSEUDO_CITY_CODE"] = "placeholder"
os.environ["SABRE_ORGANIZATION"] = "placeholder"
os.environ["SABRE_DOMAIN"] = "placeholder"
os.environ.pop("POSTGRES_URI", None)

import requests
import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.api.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_XML = (
    REPO_ROOT
    / "sample_data"
    / "sample_xmlfiles"
    / "ACS_FlightDetailRS_GF2057_BOM_2026-03-19.xml"
)
PLAN_TOTAL = 17
FLIGHT = {
    "airline": "GF",
    "flightNumber": "2057",
    "origin": "BOM",
    "departureDate": "2026-03-19",
    "departureDateTime": "2026-03-19T17:40:00",
}

_TOKEN_RE = re.compile(
    r"(<wsse:BinarySecurityToken\b[^>]*>)[^<]*(</wsse:BinarySecurityToken>)",
    re.IGNORECASE,
)


def _flight_detail_xml() -> str:
    """Committed ACS sample, with a non-zero plan and the captured token removed."""
    xml = SAMPLE_XML.read_text(encoding="utf-8")
    xml = _TOKEN_RE.sub(r"\1PLACEHOLDER\2", xml)
    needle = "<TotalPlan>0</TotalPlan>"
    if xml.count(needle) != 1:
        raise AssertionError("sample flight detail no longer has one TotalPlan 0")
    return xml.replace(needle, f"<TotalPlan>{PLAN_TOTAL}</TotalPlan>", 1)


def _soap_response(body: str, status_code: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response._content = body.encode("utf-8")
    response.encoding = "utf-8"
    response.url = "http://127.0.0.1:9/GF"
    return response


def _session_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<soap-env:Envelope xmlns:soap-env=\"http://schemas.xmlsoap.org/soap/envelope/\">"
        "<soap-env:Header>"
        "<wsse:Security xmlns:wsse=\"http://schemas.xmlsoap.org/ws/2002/12/secext\">"
        "<wsse:BinarySecurityToken>PLACEHOLDER</wsse:BinarySecurityToken>"
        "</wsse:Security>"
        "</soap-env:Header>"
        "<soap-env:Body></soap-env:Body>"
        "</soap-env:Envelope>"
    )


def _fake_sabre_post(url, data=None, headers=None, timeout=None):
    action = (headers or {}).get("SOAPAction", "")
    if action == "SessionCreateRQ":
        return _soap_response(_session_xml())
    if action == "ACS_FlightDetailRQ":
        return _soap_response(_flight_detail_xml())
    return _soap_response(f"unsupported action {action}", status_code=500)


@pytest.fixture(scope="module")
def client(monkeypatch_module):
    MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=3000).drop_database(
        "falconeye"
    )
    monkeypatch_module.setattr(requests, "post", _fake_sabre_post)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def monkeypatch_module():
    """Module-scoped monkeypatch (pytest's monkeypatch fixture is function-scoped)."""
    from _pytest.monkeypatch import MonkeyPatch

    patch = MonkeyPatch()
    yield patch
    patch.undo()


@pytest.fixture(scope="module")
def ingested(client):
    """Run the unauthenticated ingest call once for the module."""
    response = client.post("/flights/ingest", json=FLIGHT)
    assert response.status_code not in (401, 403), response.text
    return response


def _listed_flight(client):
    response = client.get("/flights", params={"date": FLIGHT["departureDate"]})
    assert response.status_code == 200, response.text
    matches = [
        item
        for item in response.json()
        if item.get("flightNumber") == FLIGHT["flightNumber"]
        and item.get("origin") == FLIGHT["origin"]
    ]
    assert matches, "ingested flight was not returned by GET /flights"
    return matches[0]


def test_ingest_stores_sabre_plan_total_on_flight_status(client, ingested):
    response = client.get(
        f"/flights/{FLIGHT['flightNumber']}/status",
        params={"origin": FLIGHT["origin"], "date": FLIGHT["departureDate"]},
    )
    assert response.status_code == 200, response.text
    document = response.json()
    assert document["status"] == "FINAL"
    assert document["passengerCounts"]["Y"]["booked"] == 56
    assert document["passengerCounts"]["J"]["booked"] == 2
    assert document.get("totalPlan") == PLAN_TOTAL
    assert isinstance(document["totalPlan"], int)

    history = client.get(
        f"/flights/{FLIGHT['flightNumber']}/status/history",
        params={"origin": FLIGHT["origin"], "date": FLIGHT["departureDate"]},
    )
    assert history.status_code == 200, history.text
    assert history.json()[0].get("totalPlan") == PLAN_TOTAL

    dashboard = client.get(
        f"/flights/{FLIGHT['flightNumber']}/dashboard",
        params={"origin": FLIGHT["origin"], "date": FLIGHT["departureDate"]},
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["flightStatus"].get("totalPlan") == PLAN_TOTAL


def test_flight_list_includes_plan_total_beside_cabin_counts(client, ingested):
    item = _listed_flight(client)
    assert item["status"] == "FINAL"
    assert item["passengerCounts"]["Y"]["booked"] == 56
    assert item["passengerCounts"]["J"]["booked"] == 2
    assert item["jumpSeat"] is not None
    assert "totalPlan" in item
    assert item["totalPlan"] == PLAN_TOTAL
    assert isinstance(item["totalPlan"], int)
