"""Helpers for loading immutable snapshot data for historical views."""


def get_snapshot_data_as_of(
    db,
    *,
    flight_number: str,
    snapshot_type: str,
    snapshot_sequence: int,
    origin: str,
    departure_date: str,
):
    """Return snapshot.data for the latest sequence <= snapshot_sequence.

    Sequence numbers are allocated per flight number, origin and departure
    date, so both origin and departure_date are required.
    """
    if not origin or not departure_date:
        raise ValueError("origin and departure_date are required")

    query = {
        "flightNumber": flight_number,
        "origin": origin,
        "departureDate": departure_date,
        "snapshotType": snapshot_type,
        "sequenceNumber": {"$lte": snapshot_sequence},
    }

    snap = db["snapshots"].find_one(query, sort=[("sequenceNumber", -1)])
    if not snap:
        return None

    data = snap.get("data")
    if isinstance(data, dict):
        data = dict(data)
        data["snapshotSequenceNumber"] = snap.get("sequenceNumber")
        data["snapshotCapturedAt"] = snap.get("capturedAt")
    return data
