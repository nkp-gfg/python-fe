"""
Sabre SOAP API client with session management.

Usage:
    with SabreClient() as client:
        status = client.get_flight_status("GF", "2006", "LHR", "2026-03-19")
        passengers = client.get_passenger_list("GF", "2006", "2026-03-19", "LHR")
        reservations = client.get_reservations("GF", "2006", "LHR", "2026-03-19T08:00:00")
"""

import os
import re
import time
import uuid
from datetime import datetime, timezone
from xml.etree import ElementTree

import requests
import structlog
import xmltodict
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from . import templates

logger = structlog.get_logger(__name__)


def _log_retry(retry_state):
    """Log retry attempts using structlog."""
    logger.warning("sabre_api_retry",
                   attempt=retry_state.attempt_number,
                   wait=f"{retry_state.next_action.sleep:.1f}s",
                   error=str(retry_state.outcome.exception()))


class SabreError(Exception):
    """Raised when a Sabre API call fails."""
    pass


class SabreClient:
    """Manages a Sabre SOAP session and provides methods for each API."""

    # Minimum delay in seconds between consecutive Sabre API calls
    API_CALL_DELAY = float(os.environ.get("SABRE_API_DELAY_SECONDS", "0.5"))
    CLOSE_ATTEMPTS = 3

    def __init__(self):
        self._token = None
        self._conversation_id = None
        base_url = os.environ["SABRE_BASE_URL"]
        self._base_url = base_url
        self._endpoint = f"{os.environ['SABRE_BASE_URL']}/{os.environ['SABRE_CPAID']}"
        self._cpaid = os.environ["SABRE_CPAID"]
        self._username = os.environ["SABRE_USERNAME"]
        self._password = os.environ["SABRE_PASSWORD"]
        self._pseudo_city_code = os.environ["SABRE_PSEUDO_CITY_CODE"]
        self._organization = os.environ["SABRE_ORGANIZATION"]
        self._domain = os.environ["SABRE_DOMAIN"]
        self._last_call_time = 0.0

    def __enter__(self):
        self.create_session()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            self.close_session()
        except SabreError:
            # Already logged as sabre_session_close_failed; the token is kept
            # on the client. Don't replace the caller's result or exception.
            pass
        return False

    @property
    def is_active(self):
        return self._token is not None

    # ── Helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _message_id():
        return f"mid:{uuid.uuid4()}@clientofsabre.com"

    @staticmethod
    def _conversation_id_new():
        return f"uuid-{uuid.uuid4()}"

    @staticmethod
    def _timestamp():
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")

    def _common_vars(self):
        """Variables shared across all authenticated templates."""
        return {
            "cpaid": self._cpaid,
            "conversation_id": self._conversation_id,
            "message_id": self._message_id(),
            "timestamp": self._timestamp(),
            "token": self._token,
        }

    def _rate_limit(self):
        """Enforce minimum delay between consecutive Sabre API calls."""
        now = time.monotonic()
        elapsed = now - self._last_call_time
        if elapsed < self.API_CALL_DELAY:
            time.sleep(self.API_CALL_DELAY - elapsed)
        self._last_call_time = time.monotonic()

    @retry(
        retry=retry_if_exception_type(
            (requests.ConnectionError, requests.Timeout)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=15),
        before_sleep=_log_retry,
        reraise=True,
    )
    def _post(self, action, body, timeout=30, endpoint=None, soap_action=None):
        """Send a SOAP POST and return (raw_response_text, http_status, duration_ms, request_body)."""
        self._rate_limit()
        target_endpoint = endpoint or self._endpoint
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": soap_action or action,
        }
        start = time.monotonic()
        resp = requests.post(target_endpoint, data=body,
                             headers=headers, timeout=timeout)
        duration_ms = int((time.monotonic() - start) * 1000)
        logger.info("sabre_api_call", action=action,
                    http_status=resp.status_code, duration_ms=duration_ms,
                    endpoint=target_endpoint)
        if resp.status_code != 200:
            raise SabreError(
                f"{action} returned HTTP {resp.status_code}: {resp.text[:500]}")
        return resp.text, resp.status_code, duration_ms, body

    @staticmethod
    def _parse_xml(xml_text):
        """Parse SOAP XML to an ordered dict."""
        return xmltodict.parse(xml_text, process_namespaces=False)

    def _extract_body(self, parsed, response_key):
        """Extract the response body from the SOAP envelope."""
        body = parsed.get("soap-env:Envelope", {}).get("soap-env:Body", {})
        if response_key in body:
            return body[response_key]
        # Try without namespace prefix
        for key in body:
            if key.endswith(response_key) or response_key in key:
                return body[key]
        raise SabreError(
            f"Response key '{response_key}' not found in SOAP body. Keys: {list(body.keys())}")

    # ── Session ────────────────────────────────────────────────────────────

    def create_session(self):
        """Authenticate and obtain a BinarySecurityToken."""
        self._conversation_id = self._conversation_id_new()
        body = templates.SESSION_CREATE.format(
            cpaid=self._cpaid,
            conversation_id=self._conversation_id,
            message_id=self._message_id(),
            timestamp=self._timestamp(),
            username=self._username,
            password=self._password,
            organization=self._organization,
            domain=self._domain,
            pseudo_city_code=self._pseudo_city_code,
        )
        xml_text, _, _, _ = self._post("SessionCreateRQ", body)
        match = re.search(
            r"<wsse:BinarySecurityToken[^>]*>([^<]+)</wsse:BinarySecurityToken>",
            xml_text, re.IGNORECASE,
        )
        if not match:
            raise SabreError(
                f"Session creation failed. Response: {xml_text[:500]}")
        self._token = match.group(1).strip()
        logger.info("sabre_session_created",
                    token_prefix=self._token[:20],
                    conversation_id=self._conversation_id)
        return self._token

    @staticmethod
    def _check_close_response(xml_text):
        """Raise SabreError unless the response is a SessionCloseRS reporting Success."""
        try:
            root = ElementTree.fromstring(xml_text)
        except ElementTree.ParseError as e:
            raise SabreError(f"SessionCloseRQ returned unparseable XML: {e}")

        def local(tag):
            return tag.rsplit("}", 1)[-1]

        for node in root.iter():
            if local(node.tag) == "Fault":
                detail = next((c.text for c in node.iter()
                               if local(c.tag) == "faultstring"), None)
                raise SabreError(f"SessionCloseRQ returned a SOAP fault: {detail}")

        close_rs = next((n for n in root.iter()
                         if local(n.tag) == "SessionCloseRS"), None)
        if close_rs is None:
            raise SabreError("SessionCloseRQ response has no SessionCloseRS")
        children = {local(c.tag) for c in close_rs}
        if "Errors" in children:
            raise SabreError("SessionCloseRS reported errors")
        if "Success" not in children:
            raise SabreError("SessionCloseRS did not report Success")

    def close_session(self):
        """Close the Sabre session. Safe to call even if no session is active.

        The token is only cleared once Sabre confirms the close. If every
        attempt fails, the token is kept and SabreError is raised.
        """
        if not self._token:
            return
        last_error = None
        for attempt in range(1, self.CLOSE_ATTEMPTS + 1):
            try:
                body = templates.SESSION_CLOSE.format(
                    **self._common_vars(),
                    pseudo_city_code=self._pseudo_city_code,
                )
                xml_text, _, _, _ = self._post(
                    "SessionCloseRQ", body,
                    soap_action=templates.SESSION_CLOSE_SOAP_ACTION)
                self._check_close_response(xml_text)
            except (SabreError, requests.RequestException) as e:
                last_error = e
                logger.warning("sabre_session_close_attempt_failed",
                               attempt=attempt, error=str(e),
                               conversation_id=self._conversation_id)
                continue
            logger.info("sabre_session_closed",
                        conversation_id=self._conversation_id)
            self._token = None
            return
        logger.error("sabre_session_close_failed",
                     attempts=self.CLOSE_ATTEMPTS, error=str(last_error),
                     conversation_id=self._conversation_id)
        raise SabreError(f"SessionCloseRQ failed: {last_error}")

    # ── Flight Status ──────────────────────────────────────────────────────

    def get_flight_status(self, airline, flight_number, origin, departure_date=None):
        """
        Call ACS_FlightDetailRQ.
        Returns (parsed_body_dict, raw_xml_string, request_meta).
        request_meta = {requestXml, httpStatus, durationMs, sessionToken, conversationId}
        """
        if departure_date is None:
            departure_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        body = templates.FLIGHT_STATUS.format(
            **self._common_vars(),
            airline=airline,
            flight_number=flight_number,
            departure_date=departure_date,
            origin=origin,
        )
        xml_text, http_status, duration_ms, request_xml = self._post(
            "ACS_FlightDetailRQ", body)
        parsed = self._parse_xml(xml_text)
        data = self._extract_body(parsed, "ns3:ACS_FlightDetailRS")
        meta = {
            "requestXml": request_xml,
            "httpStatus": http_status,
            "durationMs": duration_ms,
            "sessionToken": self._token,
            "conversationId": self._conversation_id,
        }
        return data, xml_text, meta

    # ── Passenger List ─────────────────────────────────────────────────────

    def get_passenger_list(self, airline, flight_number, departure_date, origin,
                           display_codes=None):
        """
        Call GetPassengerListRQ.
        display_codes: pre-built XML string of DisplayCode elements
                       (use templates.DISPLAY_CODES_* constants).
                       Defaults to DISPLAY_CODES_BOOKED if not supplied.
        Returns (parsed_body_dict, raw_xml_string, request_meta).
        """
        if display_codes is None:
            display_codes = templates.DISPLAY_CODES_BOOKED
        body = templates.PASSENGER_LIST.format(
            **self._common_vars(),
            airline=airline,
            flight_number=flight_number,
            departure_date=departure_date,
            origin=origin,
            display_codes=display_codes,
        )
        xml_text, http_status, duration_ms, request_xml = self._post(
            "GetPassengerListRQ", body)
        parsed = self._parse_xml(xml_text)
        data = self._extract_body(parsed, "GetPassengerListRS")
        meta = {
            "requestXml": request_xml,
            "httpStatus": http_status,
            "durationMs": duration_ms,
            "sessionToken": self._token,
            "conversationId": self._conversation_id,
        }
        return data, xml_text, meta

    # ── Reservations ───────────────────────────────────────────────────────

    def get_reservations(self, airline, flight_number, departure_airport, departure_datetime):
        """
        Call Trip_SearchRQ.
        Returns (parsed_body_dict, raw_xml_string, request_meta).
        """
        body = templates.RESERVATION.format(
            **self._common_vars(),
            airline=airline,
            flight_number=flight_number,
            departure_airport=departure_airport,
            departure_datetime=departure_datetime,
        )
        xml_text, http_status, duration_ms, request_xml = self._post(
            "Trip_SearchRQ", body, timeout=60)
        parsed = self._parse_xml(xml_text)
        data = self._extract_body(parsed, "Trip_SearchRS")
        meta = {
            "requestXml": request_xml,
            "httpStatus": http_status,
            "durationMs": duration_ms,
            "sessionToken": self._token,
            "conversationId": self._conversation_id,
        }
        return data, xml_text, meta

    # ── Passenger Data (per-passenger detail) ─────────────────────────────

    def get_passenger_data(self, airline, flight_number, departure_date, origin,
                           last_name, first_name=None, pnr=None):
        """
        Call GetPassengerDataRQ for detailed per-passenger data.
        Looks up by LastName + optional FirstName + optional PNR within a flight itinerary.
        Returns (parsed_body_dict, raw_xml_string, request_meta).
        """
        first_name_element = ""
        if first_name:
            first_name_element = f'<FirstName>{first_name}</FirstName>'
        pnr_element = ""
        if pnr:
            pnr_element = f'<PNRLocator>{pnr}</PNRLocator>'
        body = templates.PASSENGER_DATA.format(
            **self._common_vars(),
            airline=airline,
            flight_number=flight_number,
            departure_date=departure_date,
            origin=origin,
            last_name=last_name,
            first_name_element=first_name_element,
            pnr_element=pnr_element,
        )
        xml_text, http_status, duration_ms, request_xml = self._post(
            "GetPassengerDataRQ", body)
        parsed = self._parse_xml(xml_text)
        data = self._extract_body(parsed, "GetPassengerDataRS")
        meta = {
            "requestXml": request_xml,
            "httpStatus": http_status,
            "durationMs": duration_ms,
            "sessionToken": self._token,
            "conversationId": self._conversation_id,
        }
        return data, xml_text, meta

    # ── Trip Reports ───────────────────────────────────────────────────────

    def get_trip_report(self, airline, flight_number, departure_date, origin, report_type):
        """
        Call Trip_ReportsRQ with a specific report type.
        report_type: "MLX" (cancelled passengers), "MLC" (ever-booked passengers)
        Returns (parsed_body_dict, raw_xml_string, request_meta).
        """
        body = templates.TRIP_REPORT.format(
            **self._common_vars(),
            airline=airline,
            flight_number=flight_number,
            departure_date=departure_date,
            origin=origin,
            report_type=report_type,
        )
        xml_text, http_status, duration_ms, request_xml = self._post(
            "Trip_ReportsRQ", body, timeout=60)
        parsed = self._parse_xml(xml_text)
        data = self._extract_body(parsed, "Trip_ReportsRS")
        meta = {
            "requestXml": request_xml,
            "httpStatus": http_status,
            "durationMs": duration_ms,
            "sessionToken": self._token,
            "conversationId": self._conversation_id,
        }
        return data, xml_text, meta

    # ── Verify Flight Details ──────────────────────────────────────────────

    def verify_flight_details(self, airline, flight_number, departure_date,
                              origin, destination=""):
        """
        Call VerifyFlightDetailsLLSRQ to get published schedule data.
        departure_date: YYYY-MM-DD (converted to MM-DDTHH:MM for Sabre).
        Returns (parsed_body_dict, raw_xml_string, request_meta).
        """
        # Sabre expects DepartureDateTime as MM-DDTHH:MM (no year)
        mm_dd = departure_date[5:]  # "2026-03-25" → "03-25"
        departure_datetime = f"{mm_dd}T00:00"
        body = templates.VERIFY_FLIGHT_DETAILS.format(
            **self._common_vars(),
            airline=airline,
            flight_number=flight_number,
            departure_datetime=departure_datetime,
            origin=origin,
            destination=destination,
        )
        xml_text, http_status, duration_ms, request_xml = self._post(
            "VerifyFlightDetailsLLSRQ", body, timeout=30)
        parsed = self._parse_xml(xml_text)
        data = self._extract_body(parsed, "VerifyFlightDetailsRS")
        meta = {
            "requestXml": request_xml,
            "httpStatus": http_status,
            "durationMs": duration_ms,
            "sessionToken": self._token,
            "conversationId": self._conversation_id,
        }
        return data, xml_text, meta
