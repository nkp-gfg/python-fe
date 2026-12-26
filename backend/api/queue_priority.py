"""Clearance order for the upgrade and standby queues.

GetPassengerListRS LineNumber is the passenger's position in the response,
and ingestion asks Sabre to sort that response by last name, so LineNumber
must never rank one passenger ahead of another.
"""

import re

from backend.feeder.converter import _ensure_list, _strip_ns

_NUMBERED_CODE = re.compile(r"^([A-Z]*)(\d+)$")
_NO_SENIORITY = "9999-12-31"


def code_rank(code):
    """Sort key for a Sabre upgrade or standby priority code (lower clears first).

    Numbered codes rank by prefix and then numerically (B3 before B13,
    J01 before J07). Unnumbered codes rank after every numbered code, and a
    missing code ranks last.
    """
    code = str(code or "").strip().upper()
    match = _NUMBERED_CODE.match(code)
    if match:
        return (0, match.group(1), int(match.group(2)))
    if code:
        return (1, code, 0)
    return (2, "", 0)


def upgrade_sort_key(passenger):
    return code_rank(passenger.get("upgradeCode"))


def standby_sort_key(passenger):
    return (
        passenger.get("seniorityDate") or _NO_SENIORITY,
        code_rank(passenger.get("priorityCode")),
    )


def fill_missing_upgrade_codes(doc):
    """Populate upgradeCode from _raw on passenger lists stored before it was normalized."""
    if not doc:
        return doc
    passengers = doc.get("passengers") or []
    missing = [p for p in passengers if "upgradeCode" not in p]
    if not missing:
        return doc
    codes = {}
    raw = doc.get("_raw")
    if isinstance(raw, dict):
        stripped = _strip_ns(raw)
        for rp in _ensure_list(
                (stripped.get("PassengerInfoList") or {}).get("PassengerInfo", [])):
            if isinstance(rp, dict) and rp.get("PassengerID"):
                codes[rp["PassengerID"]] = rp.get("UpgradeCode", "") or ""
    for p in missing:
        p["upgradeCode"] = codes.get(p.get("passengerId", ""), "")
    return doc
