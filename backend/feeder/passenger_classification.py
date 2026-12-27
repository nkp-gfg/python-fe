"""Revenue vs company-travel classification for passenger-list rows.

Sabre's Revenue indicator is not enough on its own: positive-space company
travel (passenger type P) is still sent with Revenue set, so every revenue,
non-revenue, and staff count must go through these helpers.
"""

POSITIVE_SPACE_TYPE = "P"
COMPANY_TRAVEL_TYPES = frozenset({"E", POSITIVE_SPACE_TYPE})


def passenger_type(passenger):
    return (passenger.get("passengerType") or "").strip().upper()


def is_revenue_passenger(passenger):
    """Paying passenger: Revenue indicator set and not positive-space travel."""
    return bool(passenger.get("isRevenue", True)) and passenger_type(passenger) != POSITIVE_SPACE_TYPE


def is_company_travel(passenger):
    """Employee or positive-space traveler, or any row without the Revenue indicator."""
    return passenger_type(passenger) in COMPANY_TRAVEL_TYPES or not passenger.get("isRevenue", True)
