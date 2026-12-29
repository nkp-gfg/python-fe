"""Match manifest passengers to reservation passengers on the same booking.

Several travelers on one record locator often share a surname, so the
locator and last name alone do not identify a traveler. The manifest's
nameAssociationID and the reservation's nameId use different formats in
Sabre responses ("1" vs "01.01"), so the first name (including title) is
what tells same-surname travelers apart.
"""

# GetPassengerListRS truncates FirstName to 20 characters, while
# Trip_SearchRS reservations carry the full first name and title.
MANIFEST_FIRST_NAME_LENGTH = 20


def _normalize_name(value):
    return " ".join(str(value or "").upper().split())


def passenger_key(pnr, last_name, first_name):
    first = _normalize_name(first_name)[:MANIFEST_FIRST_NAME_LENGTH].rstrip()
    return (pnr or "", _normalize_name(last_name), first)


def passenger_key_of(passenger, pnr=None):
    return passenger_key(
        passenger.get("pnr", "") if pnr is None else pnr,
        passenger.get("lastName", ""),
        passenger.get("firstName", ""),
    )


class UniqueLookup:
    """Dict-like lookup that drops keys seen with conflicting values.

    If two reservation passengers on one booking have the same full name,
    neither can be told apart from the manifest, so no entry is returned
    rather than one traveler's attributes being shown for the other.
    """

    def __init__(self):
        self._entries = {}
        self._ambiguous = set()

    def add(self, key, value):
        if key in self._ambiguous:
            return
        if key in self._entries and self._entries[key] != value:
            del self._entries[key]
            self._ambiguous.add(key)
            return
        self._entries[key] = value

    def get(self, key, default=None):
        return self._entries.get(key, default)

    def __contains__(self, key):
        return key in self._entries

    def __len__(self):
        return len(self._entries)

    def __bool__(self):
        return bool(self._entries)
