"""Standby queue must show the Sabre priority code on every standby row.

The standby-list response already copies PriorityCode onto upgrade rows and
onto every other priority (staff codes such as B13). The flight-board standby
panel prints that code only for the upgrade list. These tests follow the
ingested passenger list through the standby-list route and into the real
panel, and they fail until both queues share a Priority column.
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes import passengers
from backend.feeder.converter import convert_passenger_list
from backend.sabre.client import SabreClient

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_XML = (
    REPO_ROOT
    / "sample_data"
    / "sample_xmlfiles"
    / "GetPassengerListRS_GF2057_BOM_2026-03-19.xml"
)
FRONTEND = REPO_ROOT / "frontend"
RENDERER = FRONTEND / "tests" / "render-standby-panel.mts"

FLIGHT = "2057"
ORIGIN = "BOM"
DEPARTURE_DATE = "2026-03-19"
SNAPSHOT_SEQUENCE = 3


class _QueryCollection:
    """In-memory stand-in for the find_one calls these routes issue.

    store_passenger_list inserts the converted document unchanged, and
    store_snapshot stores that same document under data. This collection
    applies the equality and $lte predicates the route builds, then returns
    that stored document.
    """

    def __init__(self, docs):
        self.docs = list(docs)

    def find_one(self, query, sort=None, projection=None):
        matches = [doc for doc in self.docs if _matches(doc, query)]
        if sort:
            for field, direction in reversed(sort):
                matches.sort(key=lambda doc: doc.get(field) or "", reverse=direction < 0)
        return copy.deepcopy(matches[0]) if matches else None


def _matches(doc, query):
    for key, expected in query.items():
        actual = doc.get(key)
        if isinstance(expected, dict) and "$lte" in expected:
            if actual is None or actual > expected["$lte"]:
                return False
        elif actual != expected:
            return False
    return True


class _FakeDB:
    def __init__(self, converted):
        self._collections = {
            "passenger_list": _QueryCollection([converted]),
            "snapshots": _QueryCollection([
                {
                    "flightNumber": converted["flightNumber"],
                    "origin": converted["origin"],
                    "departureDate": converted["departureDate"],
                    "snapshotType": "passenger_list",
                    "sequenceNumber": SNAPSHOT_SEQUENCE,
                    "capturedAt": converted.get("fetchedAt", ""),
                    "data": converted,
                }
            ]),
        }

    def __getitem__(self, name):
        return self._collections[name]


class _TableExtractor(HTMLParser):
    """Group each rendered table under the card title that precedes it."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self._depth = 0
        self._title_depth = None
        self._title_parts = []
        self._current_title = ""
        self._in_table = False
        self._in_thead = False
        self._in_tbody = False
        self._in_cell = False
        self._cell_parts = []
        self._row = []
        self._headers = []
        self._rows = []

    def handle_starttag(self, tag, attrs):
        self._depth += 1
        attr = dict(attrs)
        if attr.get("data-slot") == "card-title":
            self._title_depth = self._depth
            self._title_parts = []
        if tag == "table":
            self._in_table = True
            self._headers = []
            self._rows = []
        elif tag == "thead":
            self._in_thead = True
        elif tag == "tbody":
            self._in_tbody = True
        elif tag == "tr":
            self._row = []
        elif tag in ("th", "td"):
            self._in_cell = True
            self._cell_parts = []

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self._in_cell:
            self._row.append(" ".join("".join(self._cell_parts).split()))
            self._in_cell = False
        elif tag == "tr" and self._in_table:
            if self._in_thead:
                self._headers = self._row
            elif self._in_tbody and self._row:
                self._rows.append(self._row)
        elif tag == "thead":
            self._in_thead = False
        elif tag == "tbody":
            self._in_tbody = False
        elif tag == "table" and self._in_table:
            self.tables.append({
                "title": self._current_title,
                "headers": self._headers,
                "rows": self._rows,
            })
            self._in_table = False
        if self._title_depth is not None and self._depth == self._title_depth:
            self._current_title = " ".join("".join(self._title_parts).split())
            self._title_depth = None
        self._depth -= 1

    def handle_data(self, data):
        if self._title_depth is not None:
            self._title_parts.append(data)
        if self._in_cell:
            self._cell_parts.append(data)


def _load_passenger_list_body():
    xml_text = SAMPLE_XML.read_text(encoding="utf-8")
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(None, parsed, "GetPassengerListRS")


def _passenger_infos(body):
    infos = body.get("PassengerInfoList", {}).get("PassengerInfo", [])
    if isinstance(infos, dict):
        return [infos]
    return infos


def _with_clearance_examples(body):
    """Keep the committed B13 traveler and add two more rows the same converter accepts.

    B01 has a later seniority date, so the standby route's seniority sort places
    the later code B13 ahead of it. UPG is the upgrade-list control.
    """
    infos = _passenger_infos(body)
    committed = next(p for p in infos if p.get("PriorityCode") == "B13")
    earlier = copy.deepcopy(committed)
    earlier["Name_Details"] = {"LastName": "NADIR", "FirstName": "EARLIER"}
    earlier["PriorityCode"] = "B01"
    earlier["SeniorityDate"] = "2024-06-01"
    earlier["LineNumber"] = "90"
    earlier["PassengerID"] = "EARLIER-B01"
    earlier["BoardingPassFlag"] = "false"
    earlier["CheckIn_Info"] = {
        "CheckInNumber": "0",
        "CheckInDate": "",
        "CheckInTime": "",
        "CheckInStatus": "false",
    }
    earlier["Boarding_Info"] = {"BoardStatus": "false"}
    locator = earlier.get("PNRLocator")
    if isinstance(locator, dict):
        locator["#text"] = "B01EAR"
    else:
        earlier["PNRLocator"] = "B01EAR"

    upgrade = copy.deepcopy(committed)
    upgrade["Name_Details"] = {"LastName": "UPGRADE", "FirstName": "CANDIDATE"}
    upgrade["PriorityCode"] = "UPG"
    upgrade["SeniorityDate"] = ""
    upgrade["LineNumber"] = "1"
    upgrade["PassengerID"] = "UPGRADE-UPG"
    upgrade["BookingClass"] = "Y"
    upgrade["DesiredBookingClass"] = "J"
    upgrade["BoardingPassFlag"] = "false"
    upgrade["CheckIn_Info"] = {
        "CheckInNumber": "0",
        "CheckInDate": "",
        "CheckInTime": "",
        "CheckInStatus": "false",
    }
    upgrade["Boarding_Info"] = {"BoardStatus": "false"}
    upgrade["Indicators"] = {"Indicator": ["Revenue"]}
    locator = upgrade.get("PNRLocator")
    if isinstance(locator, dict):
        locator["#text"] = "UPG001"
    else:
        upgrade["PNRLocator"] = "UPG001"

    infos.append(earlier)
    infos.append(upgrade)
    return body


def _converted_document():
    body = _with_clearance_examples(_load_passenger_list_body())
    return convert_passenger_list(body, "GF", FLIGHT, DEPARTURE_DATE, ORIGIN)


def _standby_client(converted):
    app = FastAPI()
    app.include_router(passengers.router)
    return TestClient(app), _FakeDB(converted)


def _priority_by_name(payload, queue):
    found = {}
    for entry in payload[queue]["passengers"]:
        found[entry["lastName"]] = entry["priorityCode"]
    return found


def _table_named(tables, label):
    matches = [table for table in tables if label in table["title"]]
    if len(matches) != 1:
        titles = [table["title"] for table in tables]
        raise AssertionError(f"expected one {label} table, titles={titles}")
    return matches[0]


def _row_named(table, last_name):
    matches = [row for row in table["rows"] if any(last_name in cell for cell in row)]
    if len(matches) != 1:
        raise AssertionError(f"expected one {last_name} row in {table['rows']}")
    return matches[0]


def _render_panel(payload, snapshot_sequence):
    if shutil.which("npx") is None:
        raise AssertionError("npx is required to render StandbyPanel")
    if not (FRONTEND / "node_modules" / "react").exists():
        raise AssertionError("frontend dependencies are not installed (npm install in frontend)")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        payload_path = tmp_path / "standby-list.json"
        html_path = tmp_path / "standby-panel.html"
        payload_path.write_text(json.dumps({
            "flightNumber": FLIGHT,
            "origin": ORIGIN,
            "date": DEPARTURE_DATE,
            "snapshotSequence": snapshot_sequence,
            "response": payload,
        }), encoding="utf-8")
        completed = subprocess.run(
            [
                "npx", "--yes", "tsx",
                "--tsconfig", "tests/tsconfig.json",
                "tests/render-standby-panel.mts",
                str(payload_path),
                str(html_path),
            ],
            cwd=FRONTEND,
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            raise AssertionError(
                "StandbyPanel render failed\n"
                f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
            )
        html = html_path.read_text(encoding="utf-8")
    parser = _TableExtractor()
    parser.feed(html)
    return parser.tables


def _assert_priority_column(table, last_name, priority_code, upgrade_headers):
    headers = table["headers"]
    if "Priority" not in upgrade_headers:
        raise AssertionError(f"upgrade queue has no Priority column: {upgrade_headers}")
    upgrade_index = upgrade_headers.index("Priority")
    row = _row_named(table, last_name)
    if "Priority" not in headers or headers.index("Priority") != upgrade_index:
        raise AssertionError(
            f"{last_name} is on the {table['title']} queue without the Sabre "
            f"priority code {priority_code} in the same Priority column as the "
            f"upgrade list. headers={headers} row={row}"
        )
    cell = row[upgrade_index]
    if priority_code not in cell.split():
        # The upgrade badge currently renders P{code}. Accept that form or the raw code.
        if cell.replace(" ", "") not in {priority_code, f"P{priority_code}"}:
            raise AssertionError(
                f"{last_name} priority cell {cell!r} does not show Sabre code {priority_code}. "
                f"headers={headers} row={row}"
            )


class StandbyPriorityColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.converted = _converted_document()
        cls.client, cls.db = _standby_client(cls.converted)

    def _get(self, snapshot_sequence=None):
        params = {"origin": ORIGIN, "date": DEPARTURE_DATE}
        if snapshot_sequence is not None:
            params["snapshot_sequence"] = str(snapshot_sequence)
        with patch("backend.api.routes.passengers.get_db", return_value=self.db):
            response = self.client.get(
                f"/flights/{FLIGHT}/passengers/standby-list",
                params=params,
            )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_standby_rows_show_sabre_priority_beside_seniority(self):
        current = self._get()
        historical = self._get(SNAPSHOT_SEQUENCE)

        for payload in (current, historical):
            standby = _priority_by_name(payload, "standby")
            upgrade = _priority_by_name(payload, "upgrade")
            self.assertEqual(standby.get("RAHEEM"), "B13")
            self.assertEqual(standby.get("NADIR"), "B01")
            self.assertEqual(upgrade.get("UPGRADE"), "UPG")
            raheem = next(p for p in payload["standby"]["passengers"] if p["lastName"] == "RAHEEM")
            self.assertEqual(raheem["seniorityDate"], "2015-02-07")
            self.assertEqual(raheem["pnr"], "FOMUXD")
            self.assertTrue(raheem["isCheckedIn"])
            nadir = next(p for p in payload["standby"]["passengers"] if p["lastName"] == "NADIR")
            self.assertEqual(nadir["seniorityDate"], "2024-06-01")
            self.assertFalse(nadir["isCheckedIn"])
            # Seniority sort places the later code ahead of the earlier one.
            names = [p["lastName"] for p in payload["standby"]["passengers"]]
            self.assertLess(names.index("RAHEEM"), names.index("NADIR"))

        tables = _render_panel(current, None)
        upgrade = _table_named(tables, "Upgrade Queue")
        standby = _table_named(tables, "Standby Queue")
        _assert_priority_column(upgrade, "UPGRADE", "UPG", upgrade["headers"])
        _assert_priority_column(standby, "RAHEEM", "B13", upgrade["headers"])
        _assert_priority_column(standby, "NADIR", "B01", upgrade["headers"])

        raheem_row = _row_named(standby, "RAHEEM")
        self.assertTrue(any("2015-02-07" in cell for cell in raheem_row))
        self.assertTrue(any("FOMUXD" in cell for cell in raheem_row))
        nadir_row = _row_named(standby, "NADIR")
        self.assertTrue(any("2024-06-01" in cell for cell in nadir_row))


if __name__ == "__main__":
    unittest.main()
