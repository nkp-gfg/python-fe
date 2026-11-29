"""Spec for unscoped record-locator reads.

GET /flights/{flightNumber}/reservations/{pnr} loads the newest stored
Trip Search document that matches the flight number and locator. Date is
optional. Airport and airline are not parameters, so a newer document for
another departure is returned with its passengers and form-of-payment text.

These tests describe the repaired behavior. They fail while that lookup
stays unscoped.

Repaired contract for the reservation-by-locator route and for
GET /flights/{flightNumber}/passengers/{pnr}:

- Require query parameters date (YYYY-MM-DD), origin (3-letter airport),
  and airline (2-character code).
- If any of those is missing or invalid, respond 400 and do not include
  stored passenger names or form-of-payment text.
- Match flight number, locator, departure date, airport, and airline.
  Reservations store the airport on departureAirport and the passenger
  list stores it on origin. Both store airline on airline.
- Among documents that match that departure, keep the newest fetchedAt.
- Return only entries whose locator is the one requested.
- Do not fall back to another airport, airline, or date.

GET /flights/{flightNumber}/passengers/{pnr}/detail already requires origin
and date. Its passenger-list lookup must apply origin and airline as well,
and the last name it passes onward must be the name from that departure.

GET /flights/{flightNumber}/passengers enriches each passenger from the
newest Trip Search document. That read must apply the requested origin and
airline, so a newer file for another departure cannot replace special-meal
text.
"""

import os
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"

from backend.api.database import close_db, get_db
from backend.api.routes.passengers import router as passengers_router
from backend.api.routes.reservations import router as reservations_router
from backend.feeder.converter import convert_passenger_list, convert_reservations
from backend.feeder.storage import close as close_storage
from backend.feeder.storage import store_passenger_list, store_reservations
from backend.sabre.client import SabreClient, SabreError

app = FastAPI()
app.include_router(reservations_router)
app.include_router(passengers_router)
client = TestClient(app)

SHARED_LOCATOR = "LOC8K2"
OTHER_LOCATOR = "DECOY9"


def _reset_clients():
    close_db()
    close_storage()
    os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"


@pytest.fixture(autouse=True)
def clean_collections():
    _reset_clients()
    db = get_db()
    db["reservations"].delete_many({})
    db["passenger_list"].delete_many({})
    yield
    _reset_clients()


def _trip_xml(bookings):
    """SOAP Trip_SearchRS body in the shape SabreClient extracts.

    bookings: list of dicts with locator, last_name, first_name, fop_text,
    and optional meal.
    """
    blocks = []
    for booking in bookings:
        meal = booking.get("meal")
        meal_xml = ""
        if meal:
            meal_xml = (
                "<SpecialRequests>"
                "<SpecialMealRequest>"
                f"<MealType>{meal}</MealType>"
                "</SpecialMealRequest>"
                "</SpecialRequests>"
            )
        blocks.append(
            "<Reservation Locator=\"{locator}\">"
            "<GetReservationRS>"
            "<Reservation numberInParty=\"1\" numberOfInfants=\"0\">"
            "<BookingDetails>"
            "<CreationTimestamp>2026-04-01T00:00:00</CreationTimestamp>"
            "<UpdateTimestamp>2026-04-01T01:00:00</UpdateTimestamp>"
            "</BookingDetails>"
            "<PassengerReservation>"
            "<Passengers>"
            "<Passenger>"
            "<LastName>{last_name}</LastName>"
            "<FirstName>{first_name}</FirstName>"
            "{meal_xml}"
            "</Passenger>"
            "</Passengers>"
            "</PassengerReservation>"
            "<OpenReservationElements>"
            "<OpenReservationElement type=\"FP\">"
            "<FormOfPayment><Other><Text>{fop_text}</Text></Other></FormOfPayment>"
            "</OpenReservationElement>"
            "</OpenReservationElements>"
            "</Reservation>"
            "</GetReservationRS>"
            "</Reservation>".format(meal_xml=meal_xml, **booking)
        )
    inner = "".join(blocks)
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<soap-env:Envelope xmlns:soap-env=\"http://schemas.xmlsoap.org/soap/envelope/\">"
        "<soap-env:Body>"
        "<Trip_SearchRS>"
        "<ReservationsList NumberResults=\"{count}\">"
        "<Reservations>{inner}</Reservations>"
        "</ReservationsList>"
        "</Trip_SearchRS>"
        "</soap-env:Body>"
        "</soap-env:Envelope>"
    ).format(count=len(bookings), inner=inner)


def _passenger_list_xml(passengers):
    blocks = []
    for person in passengers:
        blocks.append(
            "<PassengerInfo>"
            "<Name_Details>"
            "<LastName>{last_name}</LastName>"
            "<FirstName>{first_name}</FirstName>"
            "</Name_Details>"
            "<PNRLocator>{locator}</PNRLocator>"
            "</PassengerInfo>".format(**person)
        )
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<soap-env:Envelope xmlns:soap-env=\"http://schemas.xmlsoap.org/soap/envelope/\">"
        "<soap-env:Body>"
        "<GetPassengerListRS>"
        "<PassengerInfoList>{inner}</PassengerInfoList>"
        "</GetPassengerListRS>"
        "</soap-env:Body>"
        "</soap-env:Envelope>"
    ).format(inner="".join(blocks))


def _parsed_body(xml, response_key):
    parsed = SabreClient._parse_xml(xml)
    return SabreClient._extract_body(None, parsed, response_key)


def ingest_reservation(airline, flight_number, airport, departure_date,
                       fetched_at, bookings):
    """Store one Trip Search file the way ingestion does.

    convert_reservations sets fetchedAt to the current second. Tests pass
    fetched_at so two stored files have a deterministic newest document.
    """
    body = _parsed_body(_trip_xml(bookings), "Trip_SearchRS")
    doc = convert_reservations(
        body, airline, flight_number, airport, departure_date)
    doc["fetchedAt"] = fetched_at
    for booking in bookings:
        match = next(
            reservation for reservation in doc["reservations"]
            if reservation["pnr"] == booking["locator"]
        )
        assert match["formOfPayment"] == booking["fop_text"]
        assert any(
            passenger["lastName"] == booking["last_name"]
            and passenger["firstName"] == booking["first_name"]
            for passenger in match["passengers"]
        )
        if booking.get("meal"):
            assert any(
                passenger["specialMeal"] == booking["meal"]
                for passenger in match["passengers"]
            )
    store_reservations(doc)
    return doc


def ingest_passenger_list(airline, flight_number, airport, departure_date,
                          fetched_at, passengers):
    body = _parsed_body(_passenger_list_xml(passengers), "GetPassengerListRS")
    doc = convert_passenger_list(
        body, airline, flight_number, departure_date, airport)
    doc["fetchedAt"] = fetched_at
    for person in passengers:
        assert any(
            stored["pnr"] == person["locator"]
            and stored["lastName"] == person["last_name"]
            and stored["firstName"] == person["first_name"]
            for stored in doc["passengers"]
        )
    store_passenger_list(doc)
    return doc


def _scoped(date, origin, airline, **extra):
    params = {"date": date, "origin": origin, "airline": airline}
    params.update(extra)
    return params


def _reservation_names_and_fops(payload):
    names = []
    fops = []
    for reservation in payload["reservations"]:
        fops.append(reservation["formOfPayment"])
        for passenger in reservation["passengers"]:
            names.append(passenger["lastName"])
    return names, fops


def test_reservation_locator_returns_requested_airport_not_newer_other_airport():
    flight = "4401"
    date = "2026-04-01"
    ingest_reservation(
        "GF", flight, "BAH", date, "2026-04-01T00:00:00Z",
        [
            {
                "locator": SHARED_LOCATOR,
                "last_name": "BAHOLD",
                "first_name": "ADA",
                "fop_text": "FOP-BAH-OLD",
            },
            {
                "locator": OTHER_LOCATOR,
                "last_name": "DECOYPAX",
                "first_name": "BO",
                "fop_text": "FOP-DECOY",
            },
        ],
    )
    ingest_reservation(
        "GF", flight, "BAH", date, "2026-04-01T02:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "BAHNEW",
            "first_name": "ADA",
            "fop_text": "FOP-BAH-NEW",
        }],
    )
    ingest_reservation(
        "GF", flight, "DXB", date, "2026-04-01T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DXBPAX",
            "first_name": "BELA",
            "fop_text": "FOP-DXB",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params=_scoped(date, "BAH", "GF"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["departureAirport"] == "BAH"
    assert payload["departureDate"] == date
    names, fops = _reservation_names_and_fops(payload)
    assert names == ["BAHNEW"]
    assert fops == ["FOP-BAH-NEW"]
    assert payload["reservations"][0]["pnr"] == SHARED_LOCATOR
    assert "DXBPAX" not in response.text
    assert "FOP-DXB" not in response.text
    assert "BAHOLD" not in response.text
    assert "FOP-BAH-OLD" not in response.text
    assert "DECOYPAX" not in response.text
    assert "FOP-DECOY" not in response.text


def test_reservation_locator_returns_requested_airline_not_newer_other_airline():
    flight = "4402"
    date = "2026-04-02"
    ingest_reservation(
        "GF", flight, "BAH", date, "2026-04-02T00:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "GFPAX",
            "first_name": "ADA",
            "fop_text": "FOP-GF",
        }],
    )
    ingest_reservation(
        "ZZ", flight, "BAH", date, "2026-04-02T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "ZZPAX",
            "first_name": "BELA",
            "fop_text": "FOP-ZZ",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params=_scoped(date, "BAH", "GF"),
    )

    assert response.status_code == 200
    names, fops = _reservation_names_and_fops(response.json())
    assert names == ["GFPAX"]
    assert fops == ["FOP-GF"]
    assert "ZZPAX" not in response.text
    assert "FOP-ZZ" not in response.text


def test_reservation_locator_returns_requested_date_not_newer_other_date():
    flight = "4403"
    ingest_reservation(
        "GF", flight, "BAH", "2026-04-03", "2026-04-03T00:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DATEOLD",
            "first_name": "ADA",
            "fop_text": "FOP-DATE-OLD",
        }],
    )
    ingest_reservation(
        "GF", flight, "BAH", "2026-04-10", "2026-04-10T02:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DATENEW",
            "first_name": "BELA",
            "fop_text": "FOP-DATE-NEW",
        }],
    )
    ingest_reservation(
        "GF", flight, "DXB", "2026-04-03", "2026-04-03T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DXBPAX",
            "first_name": "CYD",
            "fop_text": "FOP-DXB",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params=_scoped("2026-04-03", "BAH", "GF"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["departureAirport"] == "BAH"
    assert payload["departureDate"] == "2026-04-03"
    names, fops = _reservation_names_and_fops(payload)
    assert names == ["DATEOLD"]
    assert fops == ["FOP-DATE-OLD"]
    assert "DATENEW" not in response.text
    assert "FOP-DATE-NEW" not in response.text
    assert "DXBPAX" not in response.text
    assert "FOP-DXB" not in response.text


def test_reservation_locator_without_date_does_not_return_a_booking():
    flight = "4404"
    ingest_reservation(
        "GF", flight, "BAH", "2026-04-04", "2026-04-04T00:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DATEOLD",
            "first_name": "ADA",
            "fop_text": "FOP-DATE-OLD",
        }],
    )
    ingest_reservation(
        "GF", flight, "BAH", "2026-04-11", "2026-04-11T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DATENEW",
            "first_name": "BELA",
            "fop_text": "FOP-DATE-NEW",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params={"origin": "BAH", "airline": "GF"},
    )

    assert response.status_code == 400
    assert "DATENEW" not in response.text
    assert "DATEOLD" not in response.text
    assert "FOP-DATE-NEW" not in response.text
    assert "FOP-DATE-OLD" not in response.text


def test_reservation_locator_without_origin_does_not_return_a_booking():
    flight = "4405"
    date = "2026-04-05"
    ingest_reservation(
        "GF", flight, "BAH", date, "2026-04-05T00:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "BAHPAX",
            "first_name": "ADA",
            "fop_text": "FOP-BAH",
        }],
    )
    ingest_reservation(
        "GF", flight, "DXB", date, "2026-04-05T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DXBPAX",
            "first_name": "BELA",
            "fop_text": "FOP-DXB",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params={"date": date, "airline": "GF"},
    )

    assert response.status_code == 400
    assert "BAHPAX" not in response.text
    assert "DXBPAX" not in response.text
    assert "FOP-BAH" not in response.text
    assert "FOP-DXB" not in response.text


def test_reservation_locator_without_airline_does_not_return_a_booking():
    flight = "4406"
    date = "2026-04-06"
    ingest_reservation(
        "GF", flight, "BAH", date, "2026-04-06T00:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "GFPAX",
            "first_name": "ADA",
            "fop_text": "FOP-GF",
        }],
    )
    ingest_reservation(
        "ZZ", flight, "BAH", date, "2026-04-06T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "ZZPAX",
            "first_name": "BELA",
            "fop_text": "FOP-ZZ",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params={"date": date, "origin": "BAH"},
    )

    assert response.status_code == 400
    assert "GFPAX" not in response.text
    assert "ZZPAX" not in response.text
    assert "FOP-GF" not in response.text
    assert "FOP-ZZ" not in response.text


def test_reservation_locator_invalid_origin_does_not_return_a_booking():
    flight = "4407"
    date = "2026-04-07"
    ingest_reservation(
        "GF", flight, "DXB", date, "2026-04-07T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DXBPAX",
            "first_name": "BELA",
            "fop_text": "FOP-DXB",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params=_scoped(date, "DX", "GF"),
    )

    assert response.status_code == 400
    assert "DXBPAX" not in response.text
    assert "FOP-DXB" not in response.text


def test_reservation_locator_does_not_fall_back_to_another_airport():
    flight = "4408"
    date = "2026-04-08"
    ingest_reservation(
        "GF", flight, "DXB", date, "2026-04-08T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "DXBPAX",
            "first_name": "BELA",
            "fop_text": "FOP-DXB",
        }],
    )

    response = client.get(
        f"/flights/{flight}/reservations/{SHARED_LOCATOR}",
        params=_scoped(date, "BAH", "GF"),
    )

    assert response.status_code == 404
    assert "DXBPAX" not in response.text
    assert "FOP-DXB" not in response.text


def test_passenger_locator_returns_requested_departure_not_newer_other():
    flight = "4411"
    date = "2026-04-11"
    ingest_passenger_list(
        "GF", flight, "BAH", date, "2026-04-11T00:00:00Z",
        [
            {"locator": SHARED_LOCATOR, "last_name": "BAHOLD", "first_name": "ADA"},
            {"locator": OTHER_LOCATOR, "last_name": "DECOYPAX", "first_name": "BO"},
        ],
    )
    ingest_passenger_list(
        "GF", flight, "BAH", date, "2026-04-11T02:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "BAHNEW", "first_name": "ADA"}],
    )
    ingest_passenger_list(
        "GF", flight, "DXB", date, "2026-04-11T03:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "DXBPAX", "first_name": "BELA"}],
    )
    ingest_passenger_list(
        "ZZ", flight, "BAH", date, "2026-04-11T04:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "ZZPAX", "first_name": "CYD"}],
    )

    response = client.get(
        f"/flights/{flight}/passengers/{SHARED_LOCATOR}",
        params=_scoped(date, "BAH", "GF"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["origin"] == "BAH"
    assert payload["departureDate"] == date
    assert [passenger["lastName"] for passenger in payload["passengers"]] == ["BAHNEW"]
    assert payload["passengers"][0]["pnr"] == SHARED_LOCATOR
    assert "DXBPAX" not in response.text
    assert "ZZPAX" not in response.text
    assert "BAHOLD" not in response.text
    assert "DECOYPAX" not in response.text


def test_passenger_locator_without_scope_does_not_return_a_passenger():
    flight = "4412"
    date = "2026-04-12"
    ingest_passenger_list(
        "GF", flight, "BAH", date, "2026-04-12T00:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "BAHPAX", "first_name": "ADA"}],
    )
    ingest_passenger_list(
        "GF", flight, "DXB", date, "2026-04-12T03:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "DXBPAX", "first_name": "BELA"}],
    )

    missing_origin = client.get(
        f"/flights/{flight}/passengers/{SHARED_LOCATOR}",
        params={"date": date, "airline": "GF"},
    )
    missing_airline = client.get(
        f"/flights/{flight}/passengers/{SHARED_LOCATOR}",
        params={"date": date, "origin": "BAH"},
    )
    missing_date = client.get(
        f"/flights/{flight}/passengers/{SHARED_LOCATOR}",
        params={"origin": "BAH", "airline": "GF"},
    )

    for response in (missing_origin, missing_airline, missing_date):
        assert response.status_code == 400
        assert "BAHPAX" not in response.text
        assert "DXBPAX" not in response.text


def test_passenger_locator_does_not_fall_back_to_another_airport():
    flight = "4413"
    date = "2026-04-13"
    ingest_passenger_list(
        "GF", flight, "DXB", date, "2026-04-13T03:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "DXBPAX", "first_name": "BELA"}],
    )

    response = client.get(
        f"/flights/{flight}/passengers/{SHARED_LOCATOR}",
        params=_scoped(date, "BAH", "GF"),
    )

    assert response.status_code == 404
    assert "DXBPAX" not in response.text


def test_passenger_detail_uses_last_name_from_requested_departure():
    flight = "4414"
    date = "2026-04-14"
    ingest_passenger_list(
        "GF", flight, "BAH", date, "2026-04-14T00:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "BAHPAX", "first_name": "ADA"}],
    )
    ingest_passenger_list(
        "GF", flight, "DXB", date, "2026-04-14T03:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "DXBPAX", "first_name": "BELA"}],
    )
    ingest_passenger_list(
        "ZZ", flight, "BAH", date, "2026-04-14T04:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "ZZPAX", "first_name": "CYD"}],
    )
    captured = {}

    def stop_before_remote(**kwargs):
        captured.update(kwargs)
        raise SabreError("stopped-before-remote-call")

    with patch("backend.api.routes.passengers.SabreClient") as client_cls:
        client_cls.return_value.__enter__.return_value.get_passenger_data.side_effect = (
            stop_before_remote
        )
        response = client.get(
            f"/flights/{flight}/passengers/{SHARED_LOCATOR}/detail",
            params=_scoped(date, "BAH", "GF"),
        )

    assert captured["last_name"] == "BAHPAX"
    assert captured["first_name"] == "ADA"
    assert captured["pnr"] == SHARED_LOCATOR
    assert captured["origin"] == "BAH"
    assert captured["departure_date"] == date
    assert captured["airline"] == "GF"
    assert captured["flight_number"] == flight
    assert "DXBPAX" not in response.text
    assert "ZZPAX" not in response.text


def test_passenger_list_enrichment_uses_reservation_for_requested_departure():
    flight = "4415"
    date = "2026-04-15"
    ingest_passenger_list(
        "GF", flight, "BAH", date, "2026-04-15T01:00:00Z",
        [{"locator": SHARED_LOCATOR, "last_name": "SAMENAME", "first_name": "ADA"}],
    )
    ingest_reservation(
        "GF", flight, "BAH", date, "2026-04-15T00:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "SAMENAME",
            "first_name": "ADA",
            "fop_text": "FOP-BAH",
            "meal": "MEAL-BAH",
        }],
    )
    ingest_reservation(
        "GF", flight, "DXB", date, "2026-04-15T03:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "SAMENAME",
            "first_name": "BELA",
            "fop_text": "FOP-DXB",
            "meal": "MEAL-DXB",
        }],
    )
    ingest_reservation(
        "ZZ", flight, "BAH", date, "2026-04-15T04:00:00Z",
        [{
            "locator": SHARED_LOCATOR,
            "last_name": "SAMENAME",
            "first_name": "CYD",
            "fop_text": "FOP-ZZ",
            "meal": "MEAL-ZZ",
        }],
    )

    response = client.get(
        f"/flights/{flight}/passengers",
        params=_scoped(date, "BAH", "GF"),
    )

    assert response.status_code == 200
    payload = response.json()
    matching = [
        passenger for passenger in payload["passengers"]
        if passenger["pnr"] == SHARED_LOCATOR
    ]
    assert len(matching) == 1
    assert matching[0]["lastName"] == "SAMENAME"
    assert matching[0]["specialMeal"] == "MEAL-BAH"
    assert "MEAL-DXB" not in response.text
    assert "MEAL-ZZ" not in response.text
    assert "FOP-DXB" not in response.text
    assert "FOP-ZZ" not in response.text
    assert "FOP-BAH" not in response.text
