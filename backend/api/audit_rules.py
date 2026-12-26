"""
Process Audit Rules Engine.

Evaluates passenger data against operational rules to detect
process violations and discrepancies. Rules run against a single
point-in-time snapshot plus the change history for that flight.
"""

import logging
import re
from collections import Counter
from datetime import date, datetime

logger = logging.getLogger(__name__)


# ── Severity Levels ───────────────────────────────────────────────────────

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"


def _alert(rule_id, severity, message, pnr=None, passenger_name=None, details=None):
    """Create an audit alert dict."""
    alert = {
        "ruleId": rule_id,
        "severity": severity,
        "message": message,
    }
    if pnr:
        alert["pnr"] = pnr
    if passenger_name:
        alert["passengerName"] = passenger_name
    if details:
        alert["details"] = details
    return alert


def _pax_name(p):
    return f"{p.get('lastName', '')}/{p.get('firstName', '')}".strip("/")


# ── Queue Priority ────────────────────────────────────────────────────────
#
# LineNumber is the position in a GetPassengerList response requested with
# SortSequence Name (last-name order), so it must never be used as priority.

_CODE_RANK_RE = re.compile(r"\d+")


def code_rank(code):
    """Integer embedded in a Sabre priority/upgrade code (01J -> 1, J06 -> 6,
    B13 -> 13). Lower is higher priority. None when the code has no integer."""
    if not code:
        return None
    match = _CODE_RANK_RE.search(str(code))
    return int(match.group()) if match else None


def seniority(p):
    """Parsed seniority date, or None when missing or unparseable."""
    value = str(p.get("seniorityDate") or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def queue_sort_key(p, code_field):
    """Sort key for a priority queue: earliest seniority date, then lowest
    code rank. Passengers missing a value sort after those that have it."""
    sen = seniority(p)
    rank = code_rank(p.get(code_field))
    return (
        sen is None, sen or date.min,
        rank is None, rank if rank is not None else 0,
    )


def _outranks(a, b):
    """True only when passenger a has strictly higher upgrade priority than b.

    A real seniority date outranks a later or missing one. Otherwise the
    upgrade code rank decides, and only when both passengers have one.
    """
    a_sen, b_sen = seniority(a), seniority(b)
    if a_sen != b_sen:
        if a_sen is None or b_sen is None:
            return a_sen is not None
        return a_sen < b_sen
    a_rank = code_rank(a.get("upgradeCode"))
    b_rank = code_rank(b.get("upgradeCode"))
    if a_rank is None or b_rank is None:
        return False
    return a_rank < b_rank


# ── Individual Rule Functions ─────────────────────────────────────────────

def rule_desired_upgrade_not_processed(passengers, changes):
    """
    Passengers who have desiredBookingClass set, are boarded,
    but cabin still matches their original bookingClass (not upgraded).
    """
    alerts = []
    # Build set of PNRs that received UPGRADE_CONFIRMED or CABIN_CHANGE (upgrade direction)
    upgraded_pnrs = set()
    for c in changes:
        ct = c.get("changeType", "")
        if ct == "UPGRADE_CONFIRMED":
            pax = c.get("passenger", {})
            upgraded_pnrs.add(pax.get("pnr", ""))
        elif ct == "CABIN_CHANGE":
            meta = c.get("metadata", {})
            if meta.get("direction") == "UPGRADE":
                pax = c.get("passenger", {})
                upgraded_pnrs.add(pax.get("pnr", ""))

    for p in passengers:
        desired = p.get("desiredBookingClass", "")
        cabin = p.get("cabin", "")
        booking = p.get("bookingClass", "")
        pnr = p.get("pnr", "")

        if desired and cabin != desired and p.get("isBoarded"):
            if pnr not in upgraded_pnrs:
                alerts.append(_alert(
                    "UPGRADE_DESIRED_NOT_PROCESSED",
                    WARNING,
                    f"Desired upgrade to {desired} but still in {cabin} cabin (boarded)",
                    pnr=pnr,
                    passenger_name=_pax_name(p),
                    details={
                        "currentCabin": cabin,
                        "bookingClass": booking,
                        "desiredBookingClass": desired,
                        "priorityCode": p.get("priorityCode", ""),
                        "seniorityDate": p.get("seniorityDate", ""),
                        "lineNumber": p.get("lineNumber"),
                    },
                ))
    return alerts


def rule_boarded_without_checkin(passengers):
    """Passengers marked as boarded but not checked in."""
    alerts = []
    for p in passengers:
        if p.get("isBoarded") and not p.get("isCheckedIn"):
            alerts.append(_alert(
                "BOARDED_WITHOUT_CHECKIN",
                CRITICAL,
                "Passenger boarded without being checked in",
                pnr=p.get("pnr"),
                passenger_name=_pax_name(p),
            ))
    return alerts


def rule_boarded_without_boarding_pass(passengers):
    """Passengers boarded but no boarding pass issued."""
    alerts = []
    for p in passengers:
        if p.get("isBoarded") and not p.get("boardingPassIssued"):
            alerts.append(_alert(
                "BOARDED_WITHOUT_BP",
                CRITICAL,
                "Passenger boarded without a boarding pass",
                pnr=p.get("pnr"),
                passenger_name=_pax_name(p),
            ))
    return alerts


def rule_cabin_overcapacity(passengers, cabin_summary):
    """More passengers in a cabin than the authorized capacity."""
    alerts = []
    cabin_counts = Counter()
    for p in passengers:
        cab = p.get("cabin", "")
        if cab:
            cabin_counts[cab] += 1

    auth_map = {}
    for cs in cabin_summary:
        auth_map[cs.get("cabin", "")] = cs.get("authorized", 0)

    for cab, count in cabin_counts.items():
        auth = auth_map.get(cab, 0)
        if auth > 0 and count > auth:
            alerts.append(_alert(
                "CABIN_OVERCAPACITY",
                CRITICAL,
                f"Cabin {cab}: {count} passengers exceed authorized capacity of {auth}",
                details={"cabin": cab, "count": count, "authorized": auth},
            ))
    return alerts


def rule_duplicate_seats(passengers):
    """Two or more passengers assigned to the same seat."""
    alerts = []
    seat_pax = {}
    for p in passengers:
        seat = p.get("seat", "")
        if seat:
            seat_pax.setdefault(seat, []).append(p)

    for seat, pax_list in seat_pax.items():
        if len(pax_list) > 1:
            names = [f"{_pax_name(p)} ({p.get('pnr', '')})" for p in pax_list]
            alerts.append(_alert(
                "DUPLICATE_SEAT",
                CRITICAL,
                f"Seat {seat} assigned to {len(pax_list)} passengers: {', '.join(names)}",
                details={
                    "seat": seat,
                    "passengers": [
                        {"pnr": p.get("pnr", ""), "name": _pax_name(p)}
                        for p in pax_list
                    ],
                },
            ))
    return alerts


def rule_cabin_available_mismatch(passengers, cabin_summary):
    """
    cabinSummary.available doesn't match authorized - actual count.
    Indicates a Sabre vs manifest discrepancy.
    """
    alerts = []
    cabin_counts = Counter()
    for p in passengers:
        cab = p.get("cabin", "")
        if cab:
            cabin_counts[cab] += 1

    for cs in cabin_summary:
        cab = cs.get("cabin", "")
        auth = cs.get("authorized", 0)
        reported_avail = cs.get("available", 0)
        actual_count = cabin_counts.get(cab, 0)
        expected_avail = auth - actual_count

        if auth > 0 and reported_avail != expected_avail:
            alerts.append(_alert(
                "CABIN_AVAILABLE_MISMATCH",
                WARNING,
                f"Cabin {cab}: Sabre reports {reported_avail} available but "
                f"authorized({auth}) - manifest({actual_count}) = {expected_avail}",
                details={
                    "cabin": cab,
                    "authorized": auth,
                    "manifestCount": actual_count,
                    "reportedAvailable": reported_avail,
                    "expectedAvailable": expected_avail,
                },
            ))
    return alerts


def rule_boarded_without_docs(passengers):
    """Boarded passengers missing DOCS edit code (API compliance concern)."""
    alerts = []
    for p in passengers:
        if p.get("isBoarded"):
            codes = set(p.get("editCodes", []))
            if "DOCS" not in codes:
                alerts.append(_alert(
                    "BOARDED_WITHOUT_DOCS",
                    WARNING,
                    "Boarded passenger missing DOCS (travel document data)",
                    pnr=p.get("pnr"),
                    passenger_name=_pax_name(p),
                    details={"editCodes": list(codes)},
                ))
    return alerts


def rule_checkedin_without_boarding_pass(passengers):
    """Checked-in passengers without a boarding pass (may miss boarding)."""
    alerts = []
    for p in passengers:
        if p.get("isCheckedIn") and not p.get("isBoarded") and not p.get("boardingPassIssued"):
            alerts.append(_alert(
                "CHECKEDIN_NO_BP",
                WARNING,
                "Checked-in but no boarding pass issued",
                pnr=p.get("pnr"),
                passenger_name=_pax_name(p),
            ))
    return alerts


def rule_party_size_mismatch(passengers, reservations):
    """
    Reservation numberInParty doesn't match actual passenger count on manifest.
    """
    alerts = []
    pnr_counts = Counter()
    for p in passengers:
        pnr = p.get("pnr", "")
        if pnr:
            pnr_counts[pnr] += 1

    for r in reservations:
        pnr = r.get("pnr", "")
        declared = r.get("numberInParty", 0)
        actual = pnr_counts.get(pnr, 0)
        # Only flag if PNR is on the manifest and counts differ
        if actual > 0 and declared != actual:
            alerts.append(_alert(
                "PARTY_SIZE_MISMATCH",
                WARNING,
                f"PNR {pnr}: reservation says {declared} in party but {actual} on manifest",
                pnr=pnr,
                details={
                    "declaredPartySize": declared,
                    "manifestCount": actual,
                },
            ))
    return alerts


def rule_upgrade_queue_skipped(passengers, changes):
    """
    A lower-priority (later seniority or worse upgrade code rank) passenger was
    upgraded, while a higher-priority passenger waiting for the same class was not.
    """
    alerts = []

    # PNR -> class the upgrade went to (desired class for UPGRADE_CONFIRMED,
    # new cabin for an upgrade CABIN_CHANGE)
    upgraded_targets = {}
    for c in changes:
        ct = c.get("changeType", "")
        meta = c.get("metadata") or {}
        pnr = (c.get("passenger") or {}).get("pnr", "")
        if not pnr:
            continue
        if ct == "UPGRADE_CONFIRMED":
            upgraded_targets[pnr] = c.get("oldValue") or c.get("newValue") or ""
        elif ct == "CABIN_CHANGE" and meta.get("direction") == "UPGRADE":
            upgraded_targets.setdefault(pnr, c.get("newValue") or "")

    if not upgraded_targets:
        return alerts

    waiting_by_class = {}
    upgraded_by_class = {}
    for p in passengers:
        pnr = p.get("pnr", "")
        desired = p.get("desiredBookingClass", "")
        if pnr in upgraded_targets:
            target = desired or upgraded_targets[pnr] or p.get("cabin", "")
            if target:
                upgraded_by_class.setdefault(target, []).append(p)
        elif desired and p.get("cabin") != desired:
            waiting_by_class.setdefault(desired, []).append(p)

    for desired, waiting in waiting_by_class.items():
        upgraded = upgraded_by_class.get(desired, [])
        for skipped in waiting:
            for upg in upgraded:
                if not _outranks(skipped, upg):
                    continue
                skip_seniority = skipped.get("seniorityDate", "")
                skip_code = skipped.get("upgradeCode", "")
                upg_seniority = upg.get("seniorityDate", "")
                upg_code = upg.get("upgradeCode", "")
                alerts.append(_alert(
                    "UPGRADE_QUEUE_SKIPPED",
                    WARNING,
                    f"Higher-priority passenger {_pax_name(skipped)} (upgrade code {skip_code or '-'}, "
                    f"seniority {skip_seniority or '-'}) was skipped while "
                    f"{_pax_name(upg)} (upgrade code {upg_code or '-'}, "
                    f"seniority {upg_seniority or '-'}) was upgraded",
                    pnr=skipped.get("pnr"),
                    passenger_name=_pax_name(skipped),
                    details={
                        "skippedUpgradeCode": skip_code,
                        "skippedSeniority": skip_seniority,
                        "upgradedPnr": upg.get("pnr"),
                        "upgradedName": _pax_name(upg),
                        "upgradedUpgradeCode": upg_code,
                        "upgradedSeniority": upg_seniority,
                        "desiredCabin": desired,
                    },
                ))
                break  # One alert per skipped passenger is enough

    return alerts


def rule_informal_cabin_move(passengers, changes):
    """
    Passenger's cabin changed (via CABIN_CHANGE event) but their bookingClass
    was never updated — indicates an informal/unprocessed upgrade.
    """
    alerts = []
    # PNRs that had cabin change
    cabin_changed_pnrs = set()
    # PNRs that had class change
    class_changed_pnrs = set()

    for c in changes:
        ct = c.get("changeType", "")
        pax = c.get("passenger", {})
        pnr = pax.get("pnr", "")
        if ct == "CABIN_CHANGE":
            cabin_changed_pnrs.add(pnr)
        elif ct == "CLASS_CHANGE":
            class_changed_pnrs.add(pnr)

    informal = cabin_changed_pnrs - class_changed_pnrs
    if not informal:
        return alerts

    pax_by_pnr = {p.get("pnr"): p for p in passengers}
    for pnr in informal:
        p = pax_by_pnr.get(pnr)
        if p:
            alerts.append(_alert(
                "INFORMAL_CABIN_MOVE",
                CRITICAL,
                f"Cabin changed but booking class not updated (cabin={p.get('cabin')}, "
                f"bookingClass={p.get('bookingClass')})",
                pnr=pnr,
                passenger_name=_pax_name(p),
                details={
                    "currentCabin": p.get("cabin"),
                    "bookingClass": p.get("bookingClass"),
                },
            ))
    return alerts


def rule_staff_in_premium_no_upgrade(passengers, changes):
    """
    Staff passengers (corpId='T') seated in J/F cabin without an
    UPGRADE_CONFIRMED or CABIN_CHANGE upgrade event.
    """
    alerts = []
    upgraded_pnrs = set()
    for c in changes:
        ct = c.get("changeType", "")
        if ct == "UPGRADE_CONFIRMED":
            pax = c.get("passenger", {})
            upgraded_pnrs.add(pax.get("pnr", ""))
        elif ct == "CABIN_CHANGE":
            meta = c.get("metadata", {})
            if meta.get("direction") == "UPGRADE":
                pax = c.get("passenger", {})
                upgraded_pnrs.add(pax.get("pnr", ""))

    for p in passengers:
        pnr = p.get("pnr", "")
        if (p.get("corpId") == "T"
                and p.get("cabin") in ("J", "F")
                and pnr not in upgraded_pnrs):
            alerts.append(_alert(
                "STAFF_PREMIUM_NO_UPGRADE",
                CRITICAL,
                f"Staff passenger in {p.get('cabin')} cabin with no upgrade event on record",
                pnr=pnr,
                passenger_name=_pax_name(p),
                details={
                    "cabin": p.get("cabin"),
                    "bookingClass": p.get("bookingClass"),
                    "corpId": p.get("corpId"),
                },
            ))
    return alerts


# ── Main Audit Function ──────────────────────────────────────────────────

def run_audit(passenger_doc, reservations_doc, changes_list):
    """
    Run all audit rules against a flight's data.

    Parameters
    ----------
    passenger_doc : dict
        Latest passenger_list document (with passengers, cabinSummary, etc.)
    reservations_doc : dict
        Latest reservations document (with reservations array)
    changes_list : list
        All change records for this flight

    Returns
    -------
    dict with keys: alerts (list), summary (counts by severity), totalAlerts (int)
    """
    passengers = passenger_doc.get("passengers", []) if passenger_doc else []
    cabin_summary = passenger_doc.get(
        "cabinSummary", []) if passenger_doc else []
    reservations = reservations_doc.get(
        "reservations", []) if reservations_doc else []
    changes = changes_list or []

    all_alerts = []

    # Single-snapshot rules
    all_alerts.extend(rule_boarded_without_checkin(passengers))
    all_alerts.extend(rule_boarded_without_boarding_pass(passengers))
    all_alerts.extend(rule_cabin_overcapacity(passengers, cabin_summary))
    all_alerts.extend(rule_duplicate_seats(passengers))
    all_alerts.extend(rule_cabin_available_mismatch(passengers, cabin_summary))
    all_alerts.extend(rule_boarded_without_docs(passengers))
    all_alerts.extend(rule_checkedin_without_boarding_pass(passengers))
    all_alerts.extend(rule_party_size_mismatch(passengers, reservations))

    # Multi-snapshot rules (use change history)
    all_alerts.extend(rule_desired_upgrade_not_processed(passengers, changes))
    all_alerts.extend(rule_upgrade_queue_skipped(passengers, changes))
    all_alerts.extend(rule_informal_cabin_move(passengers, changes))
    all_alerts.extend(rule_staff_in_premium_no_upgrade(passengers, changes))

    # Compute summary
    severity_counts = Counter(a["severity"] for a in all_alerts)
    summary = {
        "critical": severity_counts.get(CRITICAL, 0),
        "warning": severity_counts.get(WARNING, 0),
        "info": severity_counts.get(INFO, 0),
    }

    # Build per-passenger alert index (for inline badges)
    pax_alerts = {}
    for a in all_alerts:
        pnr = a.get("pnr")
        if pnr:
            pax_alerts.setdefault(pnr, []).append(a["ruleId"])

    return {
        "alerts": all_alerts,
        "summary": summary,
        "totalAlerts": len(all_alerts),
        "passengerAlerts": pax_alerts,
    }
