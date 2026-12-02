"""Live passenger detail must keep the ATPCO passenger type.

GetPassengerDataRS may include ATPCOPassengerType on each
PassengerDataResponse (schema: ADT adult, INS infant in a seat). That
element is distinct from PassengerItinerary/PassengerType, which is the
ACS fare code (F full fare, S standby, P positive space, E non-revenue),
and from ATPCOPassengerType nested under AncillaryInfo, which prices an
ancillary and is not the traveler's type.

These tests fail while convert_passenger_data omits the passenger-level
element. They pass once each converted passenger carries
atpcoPassengerType (empty string when Sabre omits the element) and the
live detail route returns that value.

Not covered here: the operations sheet
(frontend/components/dashboard/passenger-detail-sheet.tsx) does not
render this field or the itinerary fare code. There is no frontend test
runner in this repo. Passenger-list and trip-report converters read a
different PassengerType and are not this path.
"""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes import passengers as passengers_route
from backend.feeder.converter import convert_passenger_data
from backend.sabre.client import SabreClient

# Synthetic GetPassengerDataRS. Ancillary ADT is listed first so a search
# that grabs the first ATPCOPassengerType in the document cannot satisfy
# the infant-in-seat assertion. No credentials or live Sabre call.
_GET_PASSENGER_DATA_RS = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <ns3:GetPassengerDataRS xmlns:ns3="http://services.sabre.com/checkin/getPassengerData/v4"
                            xmlns:ns2="http://services.sabre.com/STL/v3">
      <AncillaryItinInfoList>
        <ns2:AncillaryItinInfo>
          <ns2:AncillaryInfo>
            <ns2:ATPCOPassengerType>ADT</ns2:ATPCOPassengerType>
            <ns2:GroupCode>SA</ns2:GroupCode>
          </ns2:AncillaryInfo>
        </ns2:AncillaryItinInfo>
      </AncillaryItinInfoList>
      <PassengerDataResponseList>
        <PassengerDataResponse>
          <LineNumber>1</LineNumber>
          <LastName>INFANT</LastName>
          <FirstName>SEAT</FirstName>
          <PassengerID>INS001</PassengerID>
          <PNRLocator nameAssociationID="1">ABC123</PNRLocator>
          <ATPCOPassengerType>INS</ATPCOPassengerType>
          <PassengerItineraryList>
            <PassengerItinerary>
              <SegmentID>1</SegmentID>
              <Airline>GF</Airline>
              <Flight>2068</Flight>
              <Origin>DMM</Origin>
              <Destination>MAA</Destination>
              <DepartureDate>2026-03-20</DepartureDate>
              <Cabin>Y</Cabin>
              <Seat>12A</Seat>
              <PassengerType>F</PassengerType>
            </PassengerItinerary>
          </PassengerItineraryList>
        </PassengerDataResponse>
        <PassengerDataResponse>
          <LineNumber>2</LineNumber>
          <LastName>ADULT</LastName>
          <FirstName>TRAVELER</FirstName>
          <PassengerID>ADT001</PassengerID>
          <PNRLocator nameAssociationID="2">ABC123</PNRLocator>
          <ATPCOPassengerType>ADT</ATPCOPassengerType>
          <PassengerItineraryList>
            <PassengerItinerary>
              <SegmentID>1</SegmentID>
              <Airline>GF</Airline>
              <Flight>2068</Flight>
              <Origin>DMM</Origin>
              <Destination>MAA</Destination>
              <DepartureDate>2026-03-20</DepartureDate>
              <Cabin>Y</Cabin>
              <Seat>12B</Seat>
              <PassengerType>F</PassengerType>
            </PassengerItinerary>
          </PassengerItineraryList>
        </PassengerDataResponse>
        <PassengerDataResponse>
          <LineNumber>3</LineNumber>
          <LastName>UNTYPED</LastName>
          <FirstName>TRAVELER</FirstName>
          <PassengerID>NON001</PassengerID>
          <PNRLocator nameAssociationID="3">ABC123</PNRLocator>
          <PassengerItineraryList>
            <PassengerItinerary>
              <SegmentID>1</SegmentID>
              <Airline>GF</Airline>
              <Flight>2068</Flight>
              <Origin>DMM</Origin>
              <Destination>MAA</Destination>
              <DepartureDate>2026-03-20</DepartureDate>
              <Cabin>Y</Cabin>
              <Seat>12C</Seat>
              <PassengerType>F</PassengerType>
            </PassengerItinerary>
          </PassengerItineraryList>
        </PassengerDataResponse>
      </PassengerDataResponseList>
    </ns3:GetPassengerDataRS>
  </soap-env:Body>
</soap-env:Envelope>
"""

_SINGLE_INFANT_RS = """<?xml version="1.0" encoding="UTF-8"?>
<soap-env:Envelope xmlns:soap-env="http://schemas.xmlsoap.org/soap/envelope/">
  <soap-env:Body>
    <ns3:GetPassengerDataRS xmlns:ns3="http://services.sabre.com/checkin/getPassengerData/v4">
      <PassengerDataResponseList>
        <PassengerDataResponse>
          <LineNumber>1</LineNumber>
          <LastName>INFANT</LastName>
          <FirstName>ONLY</FirstName>
          <PassengerID>INS002</PassengerID>
          <PNRLocator nameAssociationID="9">ZZZ999</PNRLocator>
          <ATPCOPassengerType>INS</ATPCOPassengerType>
          <PassengerItineraryList>
            <PassengerItinerary>
              <SegmentID>1</SegmentID>
              <Origin>DMM</Origin>
              <Destination>MAA</Destination>
              <Seat>14F</Seat>
              <PassengerType>F</PassengerType>
            </PassengerItinerary>
          </PassengerItineraryList>
        </PassengerDataResponse>
      </PassengerDataResponseList>
    </ns3:GetPassengerDataRS>
  </soap-env:Body>
</soap-env:Envelope>
"""


def _parsed_body(xml_text):
    """Run the same SOAP parse the Sabre client uses on a live response."""
    parsed = SabreClient._parse_xml(xml_text)
    return SabreClient._extract_body(
        SimpleNamespace(), parsed, "GetPassengerDataRS")


def _convert(xml_text):
    raw = _parsed_body(xml_text)
    return convert_passenger_data(raw, "GF", "2068", "2026-03-20", "DMM")


def test_converter_keeps_infant_in_seat_apart_from_fare_code_and_ancillary_type():
    doc = _convert(_GET_PASSENGER_DATA_RS)
    by_id = {p["passengerId"]: p for p in doc["passengers"]}

    infant = by_id["INS001"]
    adult = by_id["ADT001"]
    untyped = by_id["NON001"]

    assert infant["atpcoPassengerType"] == "INS"
    assert infant["itinerary"][0]["passengerType"] == "F"
    assert infant["itinerary"][0]["seat"] == "12A"
    assert adult["atpcoPassengerType"] == "ADT"
    assert adult["atpcoPassengerType"] != infant["atpcoPassengerType"]
    assert untyped["atpcoPassengerType"] == ""


def test_converter_keeps_type_when_response_has_one_passenger_dict():
    doc = _convert(_SINGLE_INFANT_RS)
    assert len(doc["passengers"]) == 1
    only = doc["passengers"][0]
    assert only["atpcoPassengerType"] == "INS"
    assert only["itinerary"][0]["passengerType"] == "F"


class _PassengerList:
    def find_one(self, query, sort=None):
        assert query["passengers.pnr"] == "ABC123"
        return {
            "flightNumber": "2068",
            "departureDate": "2026-03-20",
            "passengers": [
                {
                    "pnr": "ABC123",
                    "lastName": "INFANT",
                    "firstName": "SEAT",
                }
            ],
        }


class _Db:
    def __getitem__(self, name):
        assert name == "passenger_list"
        return _PassengerList()


class _SabreSession:
    """Stand-in for the network call only. Parsing stays in SabreClient."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get_passenger_data(self, **kwargs):
        assert kwargs["pnr"] == "ABC123"
        assert kwargs["last_name"] == "INFANT"
        assert kwargs["origin"] == "DMM"
        return _parsed_body(_GET_PASSENGER_DATA_RS), "", {}


def test_live_detail_route_returns_infant_in_seat_without_credentials(monkeypatch):
    monkeypatch.setattr(passengers_route, "get_db", lambda: _Db())
    monkeypatch.setattr(passengers_route, "SabreClient", _SabreSession)

    app = FastAPI()
    app.include_router(passengers_route.router)
    client = TestClient(app)
    response = client.get(
        "/flights/2068/passengers/ABC123/detail",
        params={"origin": "DMM", "date": "2026-03-20", "airline": "GF"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    by_id = {p["passengerId"]: p for p in body["passengers"]}
    assert by_id["INS001"]["atpcoPassengerType"] == "INS"
    assert by_id["INS001"]["itinerary"][0]["passengerType"] == "F"
    assert by_id["ADT001"]["atpcoPassengerType"] == "ADT"
    assert by_id["NON001"]["atpcoPassengerType"] == ""


def test_detail_handler_returns_the_same_passenger_type_the_converter_emits(monkeypatch):
    monkeypatch.setattr(passengers_route, "get_db", lambda: _Db())
    monkeypatch.setattr(passengers_route, "SabreClient", _SabreSession)

    result = passengers_route.get_passenger_detail(
        flight_number="2068",
        pnr="ABC123",
        origin="DMM",
        date="2026-03-20",
        airline="GF",
    )
    direct = _convert(_GET_PASSENGER_DATA_RS)
    assert [p["atpcoPassengerType"] for p in result["passengers"]] == [
        p["atpcoPassengerType"] for p in direct["passengers"]
    ]
    assert result["passengers"][0]["atpcoPassengerType"] == "INS"
