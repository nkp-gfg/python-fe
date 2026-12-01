"""Snapshot restore must not publish another operating day or origin.

These tests exercise the live restore route and the passenger, flight-status,
and reservation reads that sort the restored documents by fetchedAt.

They fail while restore, compare, and historical snapshot reads treat departure
date and origin as optional and select the highest sequence number across
other days or origins. A fix has to refuse a restore, compare, or historical
read that omits either value, and it must not insert a live document before
refusing. Supplying both values must still restore only that flight, origin,
date, and snapshot type.

Run:
    PYTHONPATH=. pytest backend/tests/test_snapshot_restore_cross_day.py -q
"""

import uuid
from copy import deepcopy

OLD_FETCHED = "2000-01-01T00:00:00+00:00"
OPERATING_DATE = "2026-06-01"
OTHER_DATE = "2026-05-20"
ORIGIN = "BAH"
OTHER_ORIGIN = "LHR"
CURRENT_LAST = "CURRENT"
OTHER_LAST = "OTHERDAY"
OTHER_ORIGIN_LAST = "LHRPAX"
SHARED_PNR = "SAMEPNR"
OTHER_PNR = "OLDPNR"
OTHER_ORIGIN_PNR = "LHRPNR"
CURRENT_STATUS = "BOARDING"
OTHER_STATUS = "DEPARTED"
CURRENT_GATE = "A1"
OTHER_GATE = "Z9"


def _person(last_name, first_name, pnr):
    return {
        "lastName": last_name,
        "firstName": first_name,
        "pnr": pnr,
        "passengerId": pnr,
        "bookingClass": "Y",
        "cabin": "Y",
        "seat": "12A",
        "passengerType": "F",
        "bagCount": 1,
        "isCheckedIn": False,
        "isBoarded": False,
        "isRevenue": True,
        "isChild": False,
        "hasInfant": True,
        "editCodes": [],
        "lineNumber": "1",
        "priorityCode": "B01",
        "groupCode": "GRP1",
        "seniorityDate": "2010-01-01",
        "desiredBookingClass": "",
    }


def _passenger_list(flight_number, origin, departure_date, people):
    return {
        "airline": "GF",
        "flightNumber": flight_number,
        "origin": origin,
        "destination": "DXB",
        "departureDate": departure_date,
        "fetchedAt": OLD_FETCHED,
        "aircraftType": "320",
        "departureGate": CURRENT_GATE,
        "cabinSummary": [],
        "totalPassengers": len(people),
        "adultCount": len(people),
        "childCount": 0,
        "infantCount": 0,
        "totalSouls": len(people),
        "groupBookings": [],
        "passengers": people,
    }


def _flight_status(flight_number, origin, departure_date, status, gate):
    return {
        "airline": "GF",
        "flightNumber": flight_number,
        "origin": origin,
        "departureDate": departure_date,
        "fetchedAt": OLD_FETCHED,
        "status": status,
        "gate": gate,
        "terminal": "1" if status == CURRENT_STATUS else "9",
        "aircraft": {"type": "320", "registration": "", "configNumber": "", "seatConfig": ""},
        "schedule": {},
        "boarding": {},
        "jumpSeat": {"cockpit": 0, "cabin": 0},
        "codeshareInfo": [],
        "freeTextRemarks": [],
    }


def _reservations(flight_number, origin, departure_date, last_name, pnr, extra=False):
    records = [
        {
            "pnr": pnr,
            "numberInParty": 1,
            "numberOfInfants": 0,
            "createdAt": "",
            "updatedAt": "",
            "passengers": [
                {
                    "lastName": last_name,
                    "firstName": "ALICE" if last_name == CURRENT_LAST else "BOB",
                    "nationality": "",
                }
            ],
            "segments": [],
            "tickets": [],
            "ssrRequests": [],
            "emails": [],
            "phones": [],
            "remarks": [],
            "ancillaryServices": [],
            "receivedFrom": "",
        }
    ]
    if extra:
        records.append(
            {
                "pnr": OTHER_PNR,
                "numberInParty": 1,
                "numberOfInfants": 0,
                "createdAt": "",
                "updatedAt": "",
                "passengers": [
                    {"lastName": "EXTRAPAX", "firstName": "CAROL", "nationality": ""}
                ],
                "segments": [],
                "tickets": [],
                "ssrRequests": [],
                "emails": [],
                "phones": [],
                "remarks": [],
                "ancillaryServices": [],
                "receivedFrom": "",
            }
        )
    return {
        "airline": "GF",
        "flightNumber": flight_number,
        "departureAirport": origin,
        "departureDate": departure_date,
        "fetchedAt": OLD_FETCHED,
        "totalResults": len(records),
        "reservations": records,
    }


def _insert_snapshot(db, flight_number, origin, departure_date, snapshot_type, sequence, data):
    db["snapshots"].insert_one(
        {
            "snapshotId": str(uuid.uuid4()),
            "flightNumber": flight_number,
            "airline": "GF",
            "origin": origin,
            "departureDate": departure_date,
            "snapshotType": snapshot_type,
            "sequenceNumber": sequence,
            "capturedAt": f"{departure_date}T00:00:00+00:00",
            "data": deepcopy(data),
        }
    )


def _publish_live(db, passenger_list, flight_status, reservations):
    db["passenger_list"].insert_one(deepcopy(passenger_list))
    db["flight_status"].insert_one(deepcopy(flight_status))
    db["reservations"].insert_one(deepcopy(reservations))


def _store_version(db, flight_number, origin, departure_date, sequence, passenger_list, flight_status, reservations):
    _insert_snapshot(db, flight_number, origin, departure_date, "passenger_list", sequence, passenger_list)
    _insert_snapshot(db, flight_number, origin, departure_date, "flight_status", sequence, flight_status)
    _insert_snapshot(db, flight_number, origin, departure_date, "reservations", sequence, reservations)


def seed_other_operating_day(db, flight_number):
    """Operating day is sequence 3. Another day has sequences 1 and 5.

    Sequence numbers restart per origin and date, so 5 is the largest number
    at or below a high restore sequence even though it is not the open day.
    The intruder day is stored only as snapshots. Live documents are the open day.
    """
    current_people = [_person(CURRENT_LAST, "ALICE", SHARED_PNR)]
    other_people = [
        _person(OTHER_LAST, "BOB", SHARED_PNR),
        _person("EXTRAPAX", "CAROL", OTHER_PNR),
    ]
    current_pax = _passenger_list(flight_number, ORIGIN, OPERATING_DATE, current_people)
    current_status = _flight_status(
        flight_number, ORIGIN, OPERATING_DATE, CURRENT_STATUS, CURRENT_GATE
    )
    current_res = _reservations(
        flight_number, ORIGIN, OPERATING_DATE, CURRENT_LAST, SHARED_PNR
    )
    other_pax = _passenger_list(flight_number, ORIGIN, OTHER_DATE, other_people)
    other_status = _flight_status(
        flight_number, ORIGIN, OTHER_DATE, OTHER_STATUS, OTHER_GATE
    )
    other_res = _reservations(
        flight_number, ORIGIN, OTHER_DATE, OTHER_LAST, SHARED_PNR, extra=True
    )
    _publish_live(db, current_pax, current_status, current_res)
    for sequence in (1, 5):
        _store_version(
            db, flight_number, ORIGIN, OTHER_DATE, sequence, other_pax, other_status, other_res
        )
    _store_version(
        db,
        flight_number,
        ORIGIN,
        OPERATING_DATE,
        3,
        current_pax,
        current_status,
        current_res,
    )
    return current_pax, current_status, current_res


def seed_other_origin(db, flight_number):
    """Same operating date, two origins. The other origin has the higher sequences."""
    current_people = [_person(CURRENT_LAST, "ALICE", SHARED_PNR)]
    other_people = [_person(OTHER_ORIGIN_LAST, "DANA", OTHER_ORIGIN_PNR)]
    current_pax = _passenger_list(flight_number, ORIGIN, OPERATING_DATE, current_people)
    current_status = _flight_status(
        flight_number, ORIGIN, OPERATING_DATE, CURRENT_STATUS, CURRENT_GATE
    )
    current_res = _reservations(
        flight_number, ORIGIN, OPERATING_DATE, CURRENT_LAST, SHARED_PNR
    )
    other_pax = _passenger_list(flight_number, OTHER_ORIGIN, OPERATING_DATE, other_people)
    other_status = _flight_status(
        flight_number, OTHER_ORIGIN, OPERATING_DATE, OTHER_STATUS, OTHER_GATE
    )
    other_res = _reservations(
        flight_number, OTHER_ORIGIN, OPERATING_DATE, OTHER_ORIGIN_LAST, OTHER_ORIGIN_PNR
    )
    _publish_live(db, current_pax, current_status, current_res)
    for sequence in (1, 5):
        _store_version(
            db,
            flight_number,
            OTHER_ORIGIN,
            OPERATING_DATE,
            sequence,
            other_pax,
            other_status,
            other_res,
        )
    _store_version(
        db,
        flight_number,
        ORIGIN,
        OPERATING_DATE,
        3,
        current_pax,
        current_status,
        current_res,
    )


def _restore(client, flight_number, origin=None, date=None, sequence=9):
    params = {}
    if origin is not None:
        params["origin"] = origin
    if date is not None:
        params["date"] = date
    return client.post(
        f"/flights/{flight_number}/snapshots/{sequence}/restore",
        params=params,
        headers={},
    )


def _live_counts(db, flight_number, departure_date, origin):
    passenger_query = {
        "flightNumber": flight_number,
        "departureDate": departure_date,
        "origin": origin,
    }
    status_query = {
        "flightNumber": flight_number,
        "departureDate": departure_date,
        "origin": origin,
    }
    reservation_query = {
        "flightNumber": flight_number,
        "departureDate": departure_date,
        "departureAirport": origin,
    }
    return {
        "passenger_list": db["passenger_list"].count_documents(passenger_query),
        "flight_status": db["flight_status"].count_documents(status_query),
        "reservations": db["reservations"].count_documents(reservation_query),
    }


def _assert_no_intruder_insert(before, after):
    assert after == before, (before, after)


def _assert_open_manifest(client, flight_number, forbidden_names):
    """Unscoped reads must keep returning the manifest that was already live."""
    passengers = client.get(f"/flights/{flight_number}/passengers")
    assert passengers.status_code == 200, passengers.text
    body = passengers.json()
    assert body["departureDate"] == OPERATING_DATE
    assert body["origin"] == ORIGIN
    assert body["fetchedAt"] == OLD_FETCHED
    names = [p["lastName"] for p in body["passengers"]]
    assert names == [CURRENT_LAST]
    assert body["passengers"][0]["pnr"] == SHARED_PNR
    for forbidden in forbidden_names:
        assert forbidden not in passengers.text

    summary = client.get(f"/flights/{flight_number}/passengers/summary")
    assert summary.status_code == 200, summary.text
    assert summary.json()["departureDate"] == OPERATING_DATE
    assert summary.json()["totalPassengers"] == 1
    assert summary.json()["fetchedAt"] == OLD_FETCHED

    standby = client.get(f"/flights/{flight_number}/passengers/standby-list")
    assert standby.status_code == 200, standby.text
    standby_names = [p["lastName"] for p in standby.json()["standby"]["passengers"]]
    assert standby_names == [CURRENT_LAST]

    groups = client.get(f"/flights/{flight_number}/passengers/groups")
    assert groups.status_code == 200, groups.text
    member_names = [
        member["lastName"]
        for group in groups.json()["groups"]
        for member in group["members"]
    ]
    assert member_names == [CURRENT_LAST]

    by_pnr = client.get(f"/flights/{flight_number}/passengers/{SHARED_PNR}")
    assert by_pnr.status_code == 200, by_pnr.text
    assert by_pnr.json()["departureDate"] == OPERATING_DATE
    assert [p["lastName"] for p in by_pnr.json()["passengers"]] == [CURRENT_LAST]

    status = client.get(f"/flights/{flight_number}/status")
    assert status.status_code == 200, status.text
    assert status.json()["status"] == CURRENT_STATUS
    assert status.json()["gate"] == CURRENT_GATE
    assert status.json()["departureDate"] == OPERATING_DATE
    assert status.json()["origin"] == ORIGIN
    assert status.json()["fetchedAt"] == OLD_FETCHED

    history = client.get(f"/flights/{flight_number}/status/history")
    assert history.status_code == 200, history.text
    assert [row["status"] for row in history.json()] == [CURRENT_STATUS]

    reservations = client.get(f"/flights/{flight_number}/reservations")
    assert reservations.status_code == 200, reservations.text
    reservation_body = reservations.json()
    assert reservation_body["departureDate"] == OPERATING_DATE
    assert reservation_body["departureAirport"] == ORIGIN
    assert reservation_body["fetchedAt"] == OLD_FETCHED
    assert [row["pnr"] for row in reservation_body["reservations"]] == [SHARED_PNR]
    assert reservation_body["reservations"][0]["passengers"][0]["lastName"] == CURRENT_LAST

    reservation_pnr = client.get(
        f"/flights/{flight_number}/reservations/{SHARED_PNR}"
    )
    assert reservation_pnr.status_code == 200, reservation_pnr.text
    assert reservation_pnr.json()["departureDate"] == OPERATING_DATE
    assert reservation_pnr.json()["reservations"][0]["passengers"][0]["lastName"] == CURRENT_LAST

    dashboard = client.get(f"/flights/{flight_number}/dashboard")
    assert dashboard.status_code == 200, dashboard.text
    dashboard_body = dashboard.json()
    assert dashboard_body["flightStatus"]["status"] == CURRENT_STATUS
    assert dashboard_body["flightStatus"]["departureDate"] == OPERATING_DATE
    assert dashboard_body["route"]["departureDate"] == OPERATING_DATE
    assert dashboard_body["fetchedAt"] == OLD_FETCHED
    infant_details = dashboard_body["insights"]["infantTracking"]["details"]
    assert any(CURRENT_LAST in detail for detail in infant_details)
    for forbidden in forbidden_names:
        assert forbidden not in dashboard.text

    audit = client.get(f"/flights/{flight_number}/audit")
    assert audit.status_code == 200, audit.text
    assert audit.json()["fetchedAt"] == OLD_FETCHED

    for forbidden in forbidden_names:
        assert forbidden not in summary.text
        assert forbidden not in standby.text
        assert forbidden not in groups.text
        assert forbidden not in by_pnr.text
        assert forbidden not in status.text
        assert forbidden not in history.text
        assert forbidden not in reservations.text
        assert forbidden not in reservation_pnr.text
        assert forbidden not in audit.text


def test_restore_without_date_does_not_publish_another_day(client, db):
    flight_number = "9101"
    seed_other_operating_day(db, flight_number)
    before = _live_counts(db, flight_number, OTHER_DATE, ORIGIN)

    response = _restore(client, flight_number, origin=ORIGIN)

    after = _live_counts(db, flight_number, OTHER_DATE, ORIGIN)
    _assert_no_intruder_insert(before, after)
    _assert_open_manifest(client, flight_number, [OTHER_LAST, OTHER_PNR, OTHER_STATUS])
    assert response.status_code in (400, 422), response.text
    scoped = client.get(
        f"/flights/{flight_number}/passengers",
        params={"origin": ORIGIN},
    )
    assert scoped.status_code == 200
    assert scoped.json()["departureDate"] == OPERATING_DATE
    assert [p["lastName"] for p in scoped.json()["passengers"]] == [CURRENT_LAST]


def test_restore_without_origin_does_not_publish_another_origin(client, db):
    flight_number = "9102"
    seed_other_origin(db, flight_number)
    before = _live_counts(db, flight_number, OPERATING_DATE, OTHER_ORIGIN)

    response = _restore(client, flight_number, date=OPERATING_DATE)

    after = _live_counts(db, flight_number, OPERATING_DATE, OTHER_ORIGIN)
    _assert_no_intruder_insert(before, after)
    _assert_open_manifest(
        client, flight_number, [OTHER_ORIGIN_LAST, OTHER_ORIGIN_PNR, OTHER_STATUS]
    )
    assert response.status_code in (400, 422), response.text
    same_day = client.get(
        f"/flights/{flight_number}/passengers",
        params={"date": OPERATING_DATE},
    )
    assert same_day.status_code == 200
    assert same_day.json()["origin"] == ORIGIN
    assert [p["lastName"] for p in same_day.json()["passengers"]] == [CURRENT_LAST]


def test_restore_without_date_or_origin_does_not_publish_another_day(client, db):
    flight_number = "9103"
    seed_other_operating_day(db, flight_number)
    before = _live_counts(db, flight_number, OTHER_DATE, ORIGIN)

    response = _restore(client, flight_number)

    after = _live_counts(db, flight_number, OTHER_DATE, ORIGIN)
    _assert_no_intruder_insert(before, after)
    _assert_open_manifest(client, flight_number, [OTHER_LAST, OTHER_PNR])
    assert response.status_code in (400, 422), response.text


def test_restore_with_date_and_origin_stays_on_that_day(client, db):
    """A fully qualified restore must ignore a higher sequence on another day."""
    flight_number = "9104"
    seed_other_operating_day(db, flight_number)
    before = _live_counts(db, flight_number, OTHER_DATE, ORIGIN)

    response = _restore(client, flight_number, origin=ORIGIN, date=OPERATING_DATE)

    after = _live_counts(db, flight_number, OTHER_DATE, ORIGIN)
    assert response.status_code == 200, response.text
    restored = response.json()["restored"]
    assert restored
    assert {item["sourceSequence"] for item in restored} == {3}
    _assert_no_intruder_insert(before, after)

    passengers = client.get(
        f"/flights/{flight_number}/passengers",
        params={"origin": ORIGIN, "date": OPERATING_DATE},
    )
    assert passengers.status_code == 200, passengers.text
    assert passengers.json()["departureDate"] == OPERATING_DATE
    assert [p["lastName"] for p in passengers.json()["passengers"]] == [CURRENT_LAST]
    assert OTHER_LAST not in passengers.text

    status = client.get(
        f"/flights/{flight_number}/status",
        params={"origin": ORIGIN, "date": OPERATING_DATE},
    )
    assert status.json()["status"] == CURRENT_STATUS
    reservations = client.get(
        f"/flights/{flight_number}/reservations",
        params={"origin": ORIGIN, "date": OPERATING_DATE},
    )
    assert reservations.status_code == 200, reservations.text
    assert [row["pnr"] for row in reservations.json()["reservations"]] == [SHARED_PNR]


def test_compare_without_date_or_origin_does_not_select_another_day(client, db):
    by_date = "9105"
    by_origin = "9107"
    seed_other_operating_day(db, by_date)
    seed_other_origin(db, by_origin)

    missing_date = client.get(
        f"/flights/{by_date}/snapshots/compare",
        params={"snapshot_sequence": 9, "origin": ORIGIN},
    )
    missing_origin = client.get(
        f"/flights/{by_origin}/snapshots/compare",
        params={"snapshot_sequence": 9, "date": OPERATING_DATE},
    )
    missing_both = client.get(
        f"/flights/{by_date}/snapshots/compare",
        params={"snapshot_sequence": 9},
    )

    for response in (missing_date, missing_origin, missing_both):
        assert response.status_code in (400, 422), response.text
        assert OTHER_LAST not in response.text
        assert OTHER_ORIGIN_LAST not in response.text
        assert OTHER_STATUS not in response.text
        assert '"selectedSequence":5' not in response.text.replace(" ", "")


def test_historical_reads_without_date_or_origin_do_not_return_another_day(client, db):
    by_date = "9106"
    by_origin = "9108"
    seed_other_operating_day(db, by_date)
    seed_other_origin(db, by_origin)
    before = _live_counts(db, by_date, OTHER_DATE, ORIGIN)

    requests = [
        (by_date, "/passengers", {"snapshot_sequence": 9, "origin": ORIGIN}),
        (by_origin, "/passengers", {"snapshot_sequence": 9, "date": OPERATING_DATE}),
        (by_date, "/passengers", {"snapshot_sequence": 9}),
        (by_date, "/status", {"snapshot_sequence": 9, "origin": ORIGIN}),
        (by_origin, "/status", {"snapshot_sequence": 9, "date": OPERATING_DATE}),
        (by_date, "/reservations", {"snapshot_sequence": 9, "origin": ORIGIN}),
        (by_origin, "/reservations", {"snapshot_sequence": 9, "date": OPERATING_DATE}),
        (by_date, "/dashboard", {"snapshot_sequence": 9, "origin": ORIGIN}),
        (by_date, "/passengers/standby-list", {"snapshot_sequence": 9, "origin": ORIGIN}),
        (by_date, "/passengers/groups", {"snapshot_sequence": 9, "origin": ORIGIN}),
    ]
    for flight_number, path, params in requests:
        response = client.get(f"/flights/{flight_number}{path}", params=params)
        assert response.status_code in (400, 422), (path, params, response.text)
        assert OTHER_LAST not in response.text
        assert OTHER_ORIGIN_LAST not in response.text
        assert OTHER_PNR not in response.text
        assert OTHER_ORIGIN_PNR not in response.text
        assert OTHER_STATUS not in response.text

    after = _live_counts(db, by_date, OTHER_DATE, ORIGIN)
    _assert_no_intruder_insert(before, after)
    _assert_open_manifest(client, by_date, [OTHER_LAST, OTHER_PNR])
