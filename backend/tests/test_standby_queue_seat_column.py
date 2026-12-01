"""Standby and upgrade queues must show the manifest seat.

The seat is stored by ingestion and returned by the standby-list handler.
Both queue tables are drawn by the same component, and neither column list
includes it. These tests fail until each table has a Seat column: an
assigned seat is the seat text, and a blank seat is the em dash already used
for a missing seniority date in that table.

They are expected to fail while that column is missing.
"""

import copy
import json
import os
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "sample_data" / "sample_xmlfiles" / "GetPassengerListRS_GF2057_BOM_2026-03-19.xml"
sys.path.insert(0, str(REPO))

from backend.api.routes import passengers  # noqa: E402
from backend.api.snapshot_versioning import get_snapshot_data_as_of  # noqa: E402
from backend.feeder.converter import convert_passenger_list  # noqa: E402
from backend.feeder import storage as feeder_storage  # noqa: E402
from backend.sabre.client import SabreClient  # noqa: E402

# Same glyph QueueTable already renders for a missing seniority date.
EMPTY_SEAT = "\u2014"


class MemoryCollection:
    """Equality filter plus sort, matching the reads this test makes.

    pymongo insert_one adds _id and otherwise stores the mapping it was given
    (pymongo 4.20.2 collection.py). find_one returns the first sorted match.
    """

    def __init__(self):
        self.docs = []

    def insert_one(self, document):
        if "_id" not in document:
            document["_id"] = f"mem-{len(self.docs)}"
        self.docs.append(document)

        class Result:
            inserted_id = document["_id"]

        return Result()

    def find_one(self, filter=None, *args, **kwargs):
        matched = [doc for doc in self.docs if _matches(doc, filter or {})]
        sort = kwargs.get("sort") or []
        for field, direction in reversed(list(sort)):
            matched.sort(
                key=lambda doc, field=field: (
                    doc.get(field) is None,
                    doc.get(field),
                ),
                reverse=direction < 0,
            )
        return matched[0] if matched else None


class MemoryDB:
    def __init__(self):
        self._collections = {}

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = MemoryCollection()
        return self._collections[name]


def _matches(doc, filt):
    for key, expected in filt.items():
        actual = doc.get(key)
        if isinstance(expected, dict) and set(expected) == {"$lte"}:
            if actual is None or actual > expected["$lte"]:
                return False
        elif actual != expected:
            return False
    return True


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self._depth = 0
        self._current = None
        self._section = None
        self._row = None
        self._cell = None
        self._parts = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._current = {"headers": [], "rows": []}
            return
        if self._depth != 1:
            return
        if tag == "thead":
            self._section = "head"
        elif tag == "tbody":
            self._section = "body"
        elif tag == "tr":
            self._row = []
        elif tag in ("th", "td"):
            self._cell = tag
            self._parts = []

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self._cell == tag and self._depth == 1:
            text = " ".join("".join(self._parts).split())
            self._row.append(text)
            self._cell = None
            self._parts = None
        elif tag == "tr" and self._row is not None and self._depth == 1:
            if self._section == "head":
                self._current["headers"] = self._row
            elif self._row:
                self._current["rows"].append(self._row)
            self._row = None
        elif tag == "table":
            if self._depth == 1 and self._current is not None:
                self.tables.append(self._current)
                self._current = None
            self._depth = max(0, self._depth - 1)

    def handle_data(self, data):
        if self._parts is not None:
            self._parts.append(data)


def _parse_response(xml_text):
    """Same parse the SOAP client uses for GetPassengerListRS."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(object(), parsed, "GetPassengerListRS")


def _with_shared_queue_rows(body):
    """Keep the stored B13 traveler and add the other rows this table draws.

    Upgrade rows and a blank seat are not in this captured list. They are
    copied from that traveler and run back through conversion so both queues,
    and an explicit empty seat, hit the same seat field.
    """
    body = copy.deepcopy(body)
    infos = body["PassengerInfoList"]["PassengerInfo"]
    if isinstance(infos, dict):
        infos = [infos]
    infos = list(infos)
    original = next(
        pax for pax in infos
        if pax.get("PriorityCode") == "B13" and pax.get("Seat") == "16A"
    )

    def clone(priority, last, first, pnr, passenger_id, line, keep_seat):
        pax = copy.deepcopy(original)
        pax["PriorityCode"] = priority
        pax["Name_Details"] = {"LastName": last, "FirstName": first}
        pax["PassengerID"] = passenger_id
        pax["LineNumber"] = str(line)
        locator = pax.get("PNRLocator")
        if isinstance(locator, dict):
            locator = dict(locator)
            locator["#text"] = pnr
            pax["PNRLocator"] = locator
        else:
            pax["PNRLocator"] = pnr
        if not keep_seat:
            pax.pop("Seat", None)
        return pax

    infos.append(clone("UPG", "UPGRADED", "SEATED", "UPGSEA", "UPGSEAT0001", 901, True))
    infos.append(clone("B02", "CLEARED", "WAITING", "STBOPN", "STBOPN0001", 902, False))
    infos.append(clone("UPG", "UPGRADED", "WAITING", "UPGOPN", "UPGOPN0001", 903, False))
    body["PassengerInfoList"]["PassengerInfo"] = infos
    return body


def _entry(entries, last, first):
    for entry in entries:
        if entry["lastName"] == last and entry["firstName"] == first:
            return entry
    raise AssertionError(f"{last}, {first} missing from {[e['lastName'] for e in entries]}")


def _load_queues(db, flight_number, origin, departure_date, snapshot_sequence=None):
    return passengers.get_standby_list(
        flight_number,
        origin=origin,
        date=departure_date,
        snapshot_sequence=snapshot_sequence,
    )


def _render(payload):
    tsx = REPO / "frontend" / "node_modules" / ".bin" / "tsx"
    command = [str(tsx)] if tsx.exists() else ["npx", "--yes", "tsx@4.20.6"]
    command.append("tests/render-standby-panel.tsx")
    env = os.environ.copy()
    env["NEXT_PUBLIC_API_URL"] = "http://127.0.0.1:8000"
    completed = subprocess.run(
        command,
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=REPO / "frontend",
        env=env,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, (
        f"standby panel render failed ({completed.returncode})\n"
        f"{completed.stderr[-2000:]}\n{completed.stdout[-2000:]}"
    )
    return completed.stdout, completed.stderr


def _tables(html):
    parser = _TableParser()
    parser.feed(html)
    return parser.tables


def _table_with(tables, needle):
    for table in tables:
        for row in table["rows"]:
            if any(needle in cell for cell in row):
                return table
    raise AssertionError(f"no queue table contains {needle!r}; tables={tables}")


def _seat(table, last_name, label):
    headers = table["headers"]
    assert "Seat" in headers, (
        f"{label} queue has no Seat column; headers are {headers}. "
        "Assigned and blank seats must be visible before the queue is cleared."
    )
    index = headers.index("Seat")
    row = next((cells for cells in table["rows"] if any(last_name in cell for cell in cells)), None)
    assert row is not None, f"{label} row {last_name} missing from {table['rows']}"
    assert index < len(row), f"{label} row is shorter than the Seat header: {row}"
    return row[index]


def test_standby_and_upgrade_tables_show_manifest_seat(monkeypatch):
    xml_text = SAMPLE.read_text(encoding="utf-8")
    body = _with_shared_queue_rows(_parse_response(xml_text))
    converted = convert_passenger_list(body, "GF", "2057", "2026-03-19", "BOM")

    db = MemoryDB()
    monkeypatch.setattr(feeder_storage, "_db", db)
    monkeypatch.setattr(feeder_storage, "_owns_connection", False)
    monkeypatch.setattr(passengers, "get_db", lambda: db)
    feeder_storage.store_passenger_list(converted)
    db["snapshots"].insert_one({
        "flightNumber": "2057",
        "origin": "BOM",
        "departureDate": "2026-03-19",
        "snapshotType": "passenger_list",
        "sequenceNumber": 1,
        "data": converted,
    })

    live = _load_queues(db, "2057", "BOM", "2026-03-19")
    historical = _load_queues(db, "2057", "BOM", "2026-03-19", snapshot_sequence=1)
    stored = get_snapshot_data_as_of(
        db,
        flight_number="2057",
        snapshot_type="passenger_list",
        snapshot_sequence=1,
        origin="BOM",
        departure_date="2026-03-19",
    )
    stored_raheem = _entry(stored["passengers"], "RAHEEM", "AABIDHA MRS")
    assert stored_raheem["seat"] == "16A"
    assert stored_raheem["priorityCode"] == "B13"
    assert stored_raheem["isRevenue"] is False

    for response in (live, historical):
        raheem = _entry(response["standby"]["passengers"], "RAHEEM", "AABIDHA MRS")
        assert raheem["seat"] == "16A"
        assert raheem["priorityCode"] == "B13"
        assert raheem["isCheckedIn"] is True
        blank = _entry(response["standby"]["passengers"], "CLEARED", "WAITING")
        assert blank["seat"] == ""
        seated_upgrade = _entry(response["upgrade"]["passengers"], "UPGRADED", "SEATED")
        assert seated_upgrade["seat"] == "16A"
        assert seated_upgrade["priorityCode"] == "UPG"
        blank_upgrade = _entry(response["upgrade"]["passengers"], "UPGRADED", "WAITING")
        assert blank_upgrade["seat"] == ""

    html, requested = _render(live)
    assert "/flights/2057/passengers/standby-list?" in requested
    assert "origin=BOM" in requested
    assert "date=2026-03-19" in requested
    assert "snapshot_sequence" not in requested
    assert "Loading standby list" not in html
    assert "Failed to load standby list" not in html

    tables = _tables(html)
    standby = _table_with(tables, "RAHEEM")
    upgrade = _table_with(tables, "UPGSEA")

    assert _seat(standby, "RAHEEM", "standby") == "16A"
    assert _seat(standby, "CLEARED", "standby") == EMPTY_SEAT
    assert _seat(upgrade, "UPGSEA", "upgrade") == "16A"
    assert _seat(upgrade, "UPGOPN", "upgrade") == EMPTY_SEAT
