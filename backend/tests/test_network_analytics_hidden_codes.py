"""Network analytics must not let a blank group consume a top-15 slot.

Passengers with no special meal, nationality, or point-of-sale country are
stored as an empty string by the Sabre reservation converter. The network
analytics handler then keeps at most fifteen groups and drops blank codes
afterwards. These tests call ``GET /analytics/network`` with no credentials,
which is the request the analytics page makes, and require the fifteenth
real code to survive.

They fail while a blank group is still counted inside the fifteen-row cap.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017"

import pytest
from fastapi.testclient import TestClient

from backend.api.database import get_db
from backend.api.main import app
from backend.feeder.converter import convert_reservations
from backend.feeder import storage

DEPARTURE_DATE = "2026-06-15"
ORIGIN = "BAH"
AIRLINE = "GF"

# Sixteen real codes, counts 160, 150, ... 10. The fifteenth real code has
# count 20. The sixteenth has count 10 and stays outside a correct cap.
RANKED_MEALS = [
    ("AVML", 160), ("CHML", 150), ("HNML", 140), ("FPML", 130),
    ("VJML", 120), ("VGML", 110), ("BLML", 100), ("MOML", 90),
    ("LCML", 80), ("VOML", 70), ("GFML", 60), ("VLML", 50),
    ("LFML", 40), ("LSML", 30), ("DBML", 20), ("KSML", 10),
]
RANKED_COUNTRIES = [
    ("IN", 160), ("PH", 150), ("MA", 140), ("PK", 130),
    ("BD", 120), ("BH", 110), ("GB", 100), ("SA", 90),
    ("KW", 80), ("EG", 70), ("KE", 60), ("NP", 50),
    ("US", 40), ("ID", 30), ("KR", 20), ("TH", 10),
]
FIFTEENTH_MEAL = RANKED_MEALS[14][0]
SIXTEENTH_MEAL = RANKED_MEALS[15][0]
FIFTEENTH_COUNTRY = RANKED_COUNTRIES[14][0]
SIXTEENTH_COUNTRY = RANKED_COUNTRIES[15][0]


def _passenger(index, meal=None, nationality=None):
    """Sabre passenger dict. Omitted meal and nationality become empty strings."""
    passenger = {
        "LastName": f"LAST{index}",
        "FirstName": "TEST",
        "@nameId": str(index),
        "@nameType": "S",
    }
    special = {}
    if nationality is not None:
        special["APISRequest"] = {
            "DOCSEntry": {
                "Gender": "F",
                "DateOfBirth": "1985-05-05",
                "DocumentNationalityCountry": nationality,
            }
        }
    if meal is not None:
        special["SpecialMealRequest"] = {"MealType": meal}
    if special:
        passenger["SpecialRequests"] = special
    return passenger


def _reservation(index, passengers, country=None):
    inner = {
        "@numberInParty": str(len(passengers)),
        "PassengerReservation": {
            "Passengers": {"Passenger": passengers},
        },
        "BookingDetails": {"CreationTimestamp": "2026-01-01T00:00:00"},
    }
    if country is not None:
        inner["POS"] = {
            "Source": {"@ISOCountry": country, "@AgentSine": "AG"},
        }
    return {
        "@Locator": f"PNR{index:05d}",
        "GetReservationRS": {"Reservation": inner},
    }


def _store_flight(flight_number, reservations):
    raw = {
        "ReservationsList": {
            "@NumberResults": str(len(reservations)),
            "Reservations": {"Reservation": reservations},
        }
    }
    document = convert_reservations(
        raw, AIRLINE, flight_number, ORIGIN, DEPARTURE_DATE,
    )
    storage.store_reservations(document)
    return document


def _reservations_for_codes(ranked, blank_count, field):
    """One reservation per passenger so point-of-sale counts match passengers."""
    reservations = []
    index = 0
    for _ in range(blank_count):
        kwargs = {}
        if field == "meal":
            passenger = _passenger(index)
        elif field == "nationality":
            passenger = _passenger(index, meal="AVML")
        else:
            passenger = _passenger(index, meal="AVML", nationality="IN")
            kwargs["country"] = ""
        reservations.append(_reservation(index, [passenger], **kwargs))
        index += 1
    for code, count in ranked:
        for _ in range(count):
            if field == "meal":
                passenger = _passenger(index, meal=code)
                kwargs = {}
            elif field == "nationality":
                passenger = _passenger(index, meal="AVML", nationality=code)
                kwargs = {}
            else:
                passenger = _passenger(index, meal="AVML", nationality="IN")
                kwargs = {"country": code}
            reservations.append(_reservation(index, [passenger], **kwargs))
            index += 1
    return reservations


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        database = get_db()
        database.reservations.delete_many({})
        database.flights.delete_many({})
        database.passenger_list.delete_many({})
        database.changes.delete_many({})
        yield test_client
        database.reservations.delete_many({})


def _analytics(client):
    """Same unauthenticated query the analytics page issues."""
    response = client.get(
        "/analytics/network",
        params={"date_from": DEPARTURE_DATE, "date_to": DEPARTURE_DATE},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assert_top_fifteen(rows, key, ranked):
    counts = {row[key]: row["count"] for row in rows}
    assert "" not in counts
    assert all(isinstance(code, str) and code for code in counts)
    for code, count in ranked[:15]:
        assert counts.get(code) == count, (code, counts)
    sixteenth = ranked[15][0]
    assert sixteenth not in counts
    assert len(counts) == 15


@pytest.mark.parametrize("blank_count", [400, 25])
def test_special_meal_keeps_fifteenth_real_code(client, blank_count):
    """Blank specialMeal must not displace DBML once fifteen real codes exist.

    blank_count 400 is the common case: passengers with no meal request are
    the largest group and sort first. blank_count 25 still lands inside the
    fifteen kept rows, between LSML (30) and DBML (20).
    """
    reservations = _reservations_for_codes(RANKED_MEALS, blank_count, "meal")
    stored = _store_flight("2057", reservations)
    blank_stored = sum(
        1
        for reservation in stored["reservations"]
        for passenger in reservation["passengers"]
        if passenger["specialMeal"] == ""
    )
    diabetic_stored = sum(
        1
        for reservation in stored["reservations"]
        for passenger in reservation["passengers"]
        if passenger["specialMeal"] == FIFTEENTH_MEAL
    )
    assert blank_stored == blank_count
    assert diabetic_stored == 20

    body = _analytics(client)
    _assert_top_fifteen(body["mealDistribution"], "mealCode", RANKED_MEALS)


def test_special_meal_cap_stays_fifteen_without_blank_codes(client):
    """A fix that only raises the limit still has to return fifteen real codes."""
    reservations = _reservations_for_codes(RANKED_MEALS, 0, "meal")
    _store_flight("2058", reservations)

    body = _analytics(client)
    _assert_top_fifteen(body["mealDistribution"], "mealCode", RANKED_MEALS)
    assert FIFTEENTH_MEAL in {row["mealCode"] for row in body["mealDistribution"]}
    assert SIXTEENTH_MEAL not in {row["mealCode"] for row in body["mealDistribution"]}


@pytest.mark.parametrize("blank_count", [400, 25])
def test_nationality_keeps_fifteenth_real_code(client, blank_count):
    """The nationality aggregation uses the same duplicate match and cap."""
    reservations = _reservations_for_codes(
        RANKED_COUNTRIES, blank_count, "nationality",
    )
    stored = _store_flight("2059", reservations)
    blank_stored = sum(
        1
        for reservation in stored["reservations"]
        for passenger in reservation["passengers"]
        if passenger["nationality"] == ""
    )
    assert blank_stored == blank_count

    body = _analytics(client)
    _assert_top_fifteen(
        body["nationalityDistribution"], "nationality", RANKED_COUNTRIES,
    )


def test_nationality_cap_stays_fifteen_without_blank_codes(client):
    reservations = _reservations_for_codes(RANKED_COUNTRIES, 0, "nationality")
    _store_flight("2060", reservations)

    body = _analytics(client)
    _assert_top_fifteen(
        body["nationalityDistribution"], "nationality", RANKED_COUNTRIES,
    )
    codes = {row["nationality"] for row in body["nationalityDistribution"]}
    assert FIFTEENTH_COUNTRY in codes
    assert SIXTEENTH_COUNTRY not in codes


@pytest.mark.parametrize("blank_count", [400, 25])
def test_point_of_sale_keeps_fifteenth_real_country(client, blank_count):
    """Point of sale drops a blank country only after the fifteen-row cap."""
    reservations = _reservations_for_codes(
        RANKED_COUNTRIES, blank_count, "country",
    )
    stored = _store_flight("2061", reservations)
    blank_stored = sum(
        1
        for reservation in stored["reservations"]
        if reservation["pointOfSale"].get("isoCountry", None) == ""
    )
    assert blank_stored == blank_count

    body = _analytics(client)
    _assert_top_fifteen(
        body["pointOfSaleDistribution"], "country", RANKED_COUNTRIES,
    )


def test_point_of_sale_cap_stays_fifteen_without_blank_codes(client):
    reservations = _reservations_for_codes(RANKED_COUNTRIES, 0, "country")
    _store_flight("2062", reservations)

    body = _analytics(client)
    _assert_top_fifteen(
        body["pointOfSaleDistribution"], "country", RANKED_COUNTRIES,
    )
