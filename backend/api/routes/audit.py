"""Process Audit API endpoint."""

import structlog
from fastapi import APIRouter, Query
from backend.api.database import get_db
from backend.api.validators import validate_date, validate_origin
from backend.api.audit_rules import run_audit
from backend.api.routes.changes import MAX_HISTORY_DOCUMENTS

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/flights", tags=["audit"])

AUDITED_CHANGE_TYPES = ["UPGRADE_CONFIRMED", "CABIN_CHANGE", "CLASS_CHANGE"]


@router.get("/{flight_number}/audit")
def get_flight_audit(
    flight_number: str,
    origin: str = Query(None, description="Departure airport code"),
    date: str = Query(None, description="Departure date YYYY-MM-DD"),
):
    """
    Run process audit rules against the latest flight data.

    Returns alerts for process violations, discrepancies, and compliance issues.
    Uses the latest passenger_list, reservations, and change history.
    """
    validate_date(date)
    validate_origin(origin)
    db = get_db()

    # Build query
    query = {"flightNumber": flight_number}
    if origin:
        query["origin"] = origin
    if date:
        query["departureDate"] = date

    # Fetch latest passenger_list
    pax_doc = db["passenger_list"].find_one(query, sort=[("fetchedAt", -1)])

    # Fetch latest reservations
    res_query = {"flightNumber": flight_number}
    if date:
        res_query["departureDate"] = date
    res_doc = db["reservations"].find_one(res_query, sort=[("fetchedAt", -1)])

    # Audit rules only read these change types and fields.
    flat_cursor = db["changes"].find(
        {
            **query,
            "changeType": {"$in": AUDITED_CHANGE_TYPES},
            "changes": {"$exists": False},
        },
        {"_id": 0, "changeType": 1, "passenger": 1, "metadata": 1},
    ).sort("sequenceNumber", 1).limit(MAX_HISTORY_DOCUMENTS)
    grouped_cursor = db["changes"].find(
        {**query, "changes": {"$exists": True}},
        {
            "_id": 0,
            "changes.changeType": 1,
            "changes.passenger": 1,
            "changes.metadata": 1,
        },
    ).sort("sequenceNumber", 1).limit(MAX_HISTORY_DOCUMENTS)
    # Flatten: each doc may have a "changes" array or be a single change record
    all_changes = list(flat_cursor)
    for doc in grouped_cursor:
        if isinstance(doc.get("changes"), list):
            all_changes.extend(doc["changes"])

    # Run audit
    result = run_audit(pax_doc, res_doc, all_changes)

    # Add flight context
    result["flightNumber"] = flight_number
    result["origin"] = origin or ""
    result["departureDate"] = date or ""
    if pax_doc:
        result["fetchedAt"] = pax_doc.get("fetchedAt", "")

    return result
