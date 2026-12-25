"""Helpers for loading immutable snapshot data for historical views.

A snapshot "version" is identified by a passenger_list sequenceNumber. Sequence
numbers are counted separately for each snapshot type, so snapshots of other
types are matched to that version by capturedAt, never by sequenceNumber.
"""

ANCHOR_SNAPSHOT_TYPE = "passenger_list"


def _scope_query(flight_number, snapshot_type, origin, departure_date):
    query = {
        "flightNumber": flight_number,
        "snapshotType": snapshot_type,
    }
    if origin:
        query["origin"] = origin
    if departure_date:
        query["departureDate"] = departure_date
    return query


def find_snapshot_captured_by(
    db,
    *,
    flight_number: str,
    snapshot_type: str,
    captured_at: str,
    origin: str | None = None,
    departure_date: str | None = None,
):
    """Return the latest snapshot of snapshot_type captured at or before captured_at."""
    if not captured_at:
        return None
    query = _scope_query(flight_number, snapshot_type, origin, departure_date)
    query["capturedAt"] = {"$lte": captured_at}
    return db["snapshots"].find_one(
        query, sort=[("capturedAt", -1), ("sequenceNumber", -1)])


def find_snapshot_as_of(
    db,
    *,
    flight_number: str,
    snapshot_type: str,
    snapshot_sequence: int,
    origin: str | None = None,
    departure_date: str | None = None,
):
    """Return the snapshot of snapshot_type that was current at passenger_list
    snapshot #snapshot_sequence (or the latest passenger_list before it)."""
    anchor = db["snapshots"].find_one(
        {
            **_scope_query(flight_number, ANCHOR_SNAPSHOT_TYPE, origin, departure_date),
            "sequenceNumber": {"$lte": snapshot_sequence},
        },
        sort=[("sequenceNumber", -1)],
    )
    if not anchor:
        return None
    if snapshot_type == ANCHOR_SNAPSHOT_TYPE:
        return anchor
    return find_snapshot_captured_by(
        db,
        flight_number=flight_number,
        snapshot_type=snapshot_type,
        captured_at=anchor.get("capturedAt"),
        origin=origin,
        departure_date=departure_date,
    )


def pair_with_captured_snapshots(anchor_snaps, other_snaps):
    """Yield (anchor, other) where other is the latest of other_snaps captured
    at or before anchor, or None. Both lists may be in any order; anchors are
    yielded in capture order."""
    def _order(snap):
        return (snap.get("capturedAt") or "", snap.get("sequenceNumber", 0))

    others = sorted(
        (s for s in other_snaps if s.get("capturedAt")), key=_order)
    current = None
    idx = 0
    for anchor in sorted(anchor_snaps, key=_order):
        captured_at = anchor.get("capturedAt")
        if not captured_at:
            yield anchor, None
            continue
        while idx < len(others) and others[idx]["capturedAt"] <= captured_at:
            current = others[idx]
            idx += 1
        yield anchor, current


def get_snapshot_data_as_of(
    db,
    *,
    flight_number: str,
    snapshot_type: str,
    snapshot_sequence: int,
    origin: str | None = None,
    departure_date: str | None = None,
):
    """Return snapshot.data for snapshot_type as of passenger_list #snapshot_sequence."""
    snap = find_snapshot_as_of(
        db,
        flight_number=flight_number,
        snapshot_type=snapshot_type,
        snapshot_sequence=snapshot_sequence,
        origin=origin,
        departure_date=departure_date,
    )
    if not snap:
        return None

    data = snap.get("data")
    if isinstance(data, dict):
        data = dict(data)
        data["snapshotSequenceNumber"] = snap.get("sequenceNumber")
        data["snapshotCapturedAt"] = snap.get("capturedAt")
    return data
