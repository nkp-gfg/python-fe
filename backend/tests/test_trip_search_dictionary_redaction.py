"""Trip Search field-dictionary examples must not publish a booking identity.

The dictionary already replaces passenger names, email addresses, and travel
document numbers with placeholder text. These tests read that dictionary the
way a repository reader would: parse the CSV, decode ticket free-text, and
join it to the ticket-details name and agent sine. They fail while a coupon
still carries an electronic ticket number, flight, and date, or while the
ticket number, passenger name, or agent sine examples are not placeholders.
"""

from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
DICTIONARY = (
    REPO_ROOT
    / "sabre_docs"
    / "Trip_Search"
    / "Trip_Search_Response_Field_Dictionary.csv"
)
TRIP_SEARCH_NOTES = REPO_ROOT / "sabre_docs" / "Trip_Search"

# Same placeholder alphabet already used for names, emails, and document numbers.
PLACEHOLDER = re.compile(r"^x+$", re.IGNORECASE)
TICKET_13 = re.compile(r"(?<!\d)\d{13}(?!\d)")
GULF_AIR_TICKET = re.compile(r"(?<!\d)072\d{10}(?!\d)")
SCIENTIFIC_TICKET = re.compile(r"\d\.\d+E\+\d+", re.IGNORECASE)
# TKNE coupon: carrier, status, city pair, flight, class, day, month, ticket, coupon.
TICKET_COUPON = re.compile(
    r"\b([A-Z0-9]{2})\s+HK\d\s+([A-Z]{3})([A-Z]{3})(\d{1,4})[A-Z](\d{2})([A-Z]{3})/(\d{13})C\d\b"
)
DATED_FLIGHT = re.compile(r"[A-Z]{6}\d{1,4}[A-Z]\d{2}[A-Z]{3}")
SABRE_NAME = re.compile(r"\b[A-Z]{2,}/[A-Z]+\b")
AGENT_SINE_FIELDS = {"AgentSine", "@AgentSine", "CreationAgentID"}


def _rows(path: Path | None = None) -> list[dict]:
    path = DICTIONARY if path is None else path
    with path.open(newline="", encoding="utf-8") as handle:
        loaded = []
        for line_no, row in enumerate(csv.DictReader(handle), start=2):
            row["_line"] = line_no
            loaded.append(row)
        return loaded


def _example(row: dict) -> str:
    return (row.get("ExampleValue") or "").strip()


def _is_placeholder(value: str) -> bool:
    return value == "" or PLACEHOLDER.fullmatch(value) is not None


def _leak(row: dict, kind: str) -> str:
    return f"line {row['_line']} {row.get('FieldName')} exposes {kind}"


def test_ticket_coupon_free_text_is_redacted():
    """Special-request free text must not still decode to a ticket, flight, and date."""
    leaks = []
    for row in _rows():
        if row.get("FieldName") != "FreeText":
            continue
        value = _example(row)
        if TICKET_COUPON.search(value) or DATED_FLIGHT.search(value) or TICKET_13.search(value):
            leaks.append(_leak(row, "ticket free-text"))
    assert not leaks, "unredacted ticket free-text:\n" + "\n".join(leaks)


def test_ticket_number_examples_are_placeholders():
    """Ticket-number cells must use the same placeholders as document numbers.

    A scientific-notation rendering still publishes the leading digits of the
    electronic ticket number, so it is not a placeholder.
    """
    leaks = []
    for row in _rows():
        if row.get("FieldName") != "TicketNumber":
            continue
        value = _example(row)
        if not _is_placeholder(value) or SCIENTIFIC_TICKET.search(value) or TICKET_13.search(value):
            leaks.append(_leak(row, "ticket number"))
    assert not leaks, "unredacted ticket numbers:\n" + "\n".join(leaks)


def test_passenger_name_examples_are_placeholders():
    """Ticket-details passenger names must not still contain a surname."""
    leaks = []
    for row in _rows():
        if row.get("FieldName") != "PassengerName":
            continue
        value = _example(row)
        if not _is_placeholder(value) or SABRE_NAME.search(value):
            leaks.append(_leak(row, "passenger name"))
    assert not leaks, "unredacted passenger names:\n" + "\n".join(leaks)


def test_eticket_text_does_not_contain_a_passenger_name():
    """The electronic-ticket narrative example must not keep the traveler surname."""
    leaks = []
    for row in _rows():
        parent = row.get("ParentPath") or ""
        if row.get("FieldName") != "#text" or "ETicketNumber" not in parent:
            continue
        value = _example(row)
        if not _is_placeholder(value) or SABRE_NAME.search(value):
            leaks.append(_leak(row, "electronic ticket text"))
    assert not leaks, "unredacted electronic ticket text:\n" + "\n".join(leaks)


def test_original_ticket_details_are_placeholders():
    """Original ticket details must not keep an agent sine or a passenger initial."""
    leaks = []
    for row in _rows():
        if row.get("FieldName") != "OriginalTicketDetails":
            continue
        value = _example(row)
        if not _is_placeholder(value) or SABRE_NAME.search(value):
            leaks.append(_leak(row, "original ticket details"))
    assert not leaks, "unredacted original ticket details:\n" + "\n".join(leaks)


def test_agent_sine_examples_are_placeholders():
    """Issuing-agent sine examples must use the same placeholders as names."""
    leaks = []
    for row in _rows():
        if row.get("FieldName") not in AGENT_SINE_FIELDS:
            continue
        value = _example(row)
        if not _is_placeholder(value):
            leaks.append(_leak(row, "agent sine"))
    assert not leaks, "unredacted agent sines:\n" + "\n".join(leaks)


def test_dictionary_examples_do_not_contain_ticket_numbers_or_names():
    """Any example cell, not only the named columns, must not repeat the booking."""
    leaks = []
    for row in _rows():
        value = _example(row)
        if TICKET_13.search(value) or SCIENTIFIC_TICKET.search(value):
            leaks.append(_leak(row, "ticket number"))
        elif SABRE_NAME.search(value):
            leaks.append(_leak(row, "passenger name"))
    assert not leaks, "booking identity left in an example cell:\n" + "\n".join(leaks)


def test_reader_cannot_correlate_coupon_with_itinerary_date():
    """A reader must not be able to tie a ticket coupon to a flight date in this file."""
    rows = _rows()
    itinerary_days = set()
    for row in rows:
        if row.get("FieldName") not in {"@Start", "@End"}:
            continue
        value = _example(row)
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            continue
        itinerary_days.add((parsed.day, parsed.strftime("%b").upper()))

    correlated = []
    for row in rows:
        match = TICKET_COUPON.search(_example(row))
        if match is None:
            continue
        day = int(match.group(5))
        month = match.group(6)
        if (day, month) in itinerary_days:
            correlated.append(
                f"line {row['_line']} coupon matches an itinerary date in this dictionary"
            )
    assert not correlated, "ticket coupon correlated with itinerary:\n" + "\n".join(correlated)


def test_trip_search_notes_do_not_repeat_gulf_air_ticket_numbers():
    """The same Gulf Air ticket must not remain in another Trip Search note."""
    leaks = []
    for path in sorted(TRIP_SEARCH_NOTES.rglob("*")):
        if not path.is_file():
            continue
        # Vendor WSDL and XSD files document Sabre's own format samples. This
        # check looks for a Gulf Air ticket number (airline accounting code 072),
        # which those schema samples do not use.
        if path.suffix.lower() in {".xsd", ".wsdl"}:
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if GULF_AIR_TICKET.search(line):
                relative = path.relative_to(REPO_ROOT)
                leaks.append(f"{relative}:{line_no} exposes a ticket number")
    assert not leaks, "ticket numbers left in Trip Search notes:\n" + "\n".join(leaks)
