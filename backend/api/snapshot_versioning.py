"""Helpers for loading immutable snapshot data for historical views.

The history tab lists passenger-list snapshots, so a ``snapshot_sequence``
selects one passenger-list snapshot. Sequence numbers are counted per snapshot
type, so the same number on flight status or reservations can belong to a
different feeder pass. Other types are therefore matched by the ``ingestId``
of the selected passenger list, never by sequence number.
"""

ANCHOR_SNAPSHOT_TYPE = "passenger_list"


def find_ingest_snapshots(
    db,
    *,
    flight_number: str,
    snapshot_sequence: int,
    origin: str | None = None,
    departure_date: str | None = None,
):
    """Return {snapshotType: snapshot} for the ingest of the selected passenger list.

    Types that the same ingest did not capture are absent from the result.
    """
    query = {
        "flightNumber": flight_number,
        "snapshotType": ANCHOR_SNAPSHOT_TYPE,
        "sequenceNumber": snapshot_sequence,
    }
    if origin:
        query["origin"] = origin
    if departure_date:
        query["departureDate"] = departure_date

    anchor = db["snapshots"].find_one(query, sort=[("capturedAt", -1)])
    if not anchor:
        return {}

    snapshots = {ANCHOR_SNAPSHOT_TYPE: anchor}
    ingest_id = anchor.get("ingestId")
    if not ingest_id:
        return snapshots

    siblings = db["snapshots"].find(
        {
            "ingestId": ingest_id,
            "flightNumber": anchor.get("flightNumber"),
            "origin": anchor.get("origin"),
            "departureDate": anchor.get("departureDate"),
            "snapshotType": {"$ne": ANCHOR_SNAPSHOT_TYPE},
        },
        sort=[("sequenceNumber", -1)],
    )
    for snap in siblings:
        snapshots.setdefault(snap.get("snapshotType"), snap)
    return snapshots


def snapshot_payload(snap):
    """Return a copy of snapshot.data annotated with its sequence and capture time."""
    if not snap:
        return None
    data = snap.get("data")
    if isinstance(data, dict):
        data = dict(data)
        data["snapshotSequenceNumber"] = snap.get("sequenceNumber")
        data["snapshotCapturedAt"] = snap.get("capturedAt")
    return data


def get_snapshot_data_as_of(
    db,
    *,
    flight_number: str,
    snapshot_type: str,
    snapshot_sequence: int,
    origin: str | None = None,
    departure_date: str | None = None,
):
    """Return snapshot.data of ``snapshot_type`` from the selected passenger list's ingest."""
    snapshots = find_ingest_snapshots(
        db,
        flight_number=flight_number,
        snapshot_sequence=snapshot_sequence,
        origin=origin,
        departure_date=departure_date,
    )
    return snapshot_payload(snapshots.get(snapshot_type))
