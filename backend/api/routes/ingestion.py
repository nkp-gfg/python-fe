"""Sabre ingestion trigger endpoints.

Provides three modes of ingestion:
  POST /flights/ingest          — synchronous, single flight
  POST /flights/ingest/batch    — background, multiple flights (Celery)
  GET  /flights/ingest/jobs/{id} — poll a background job (Redis-backed)
"""

import structlog
import uuid
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.feeder.runner import run_feeder
from backend.api.redis_client import create_job, get_job

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/flights", tags=["ingestion"])


def _new_job_id() -> str:
    return str(uuid.uuid4())


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_ingest_error(flight_result: dict | None) -> str:
    """Return the first API error from a feeder result."""
    if not flight_result:
        return "Ingestion failed"

    apis = flight_result.get("apis") or {}
    for api_name in ("flightStatus", "passengerList", "reservations", "tripReports", "schedule"):
        api_result = apis.get(api_name) or {}
        error = api_result.get("error")
        if error:
            return str(error)
    flight = flight_result.get("flight") or {}
    return (
        f"Ingestion failed for {flight.get('airline', 'GF')}{flight.get('flightNumber', '')} "
        f"{flight.get('origin', '')} {flight.get('departureDate', '')}"
    ).strip()


def _require_sequence_numbers(flights: list["SabreIngestRequest"]) -> None:
    """Refuse requests that do not name the PostgreSQL flight being ingested."""
    missing = [
        f"{f.airline}{f.flightNumber} {f.origin} {f.departureDate.isoformat()}"
        for f in flights
        if f.flightSequenceNumber is None
    ]
    if missing:
        raise HTTPException(
            status_code=422,
            detail="flightSequenceNumber is required for ingestion; missing for: "
                   + ", ".join(missing),
        )


# ── Request / Response models ─────────────────────────────────────────────

class SabreIngestRequest(BaseModel):
    """Payload required to fetch a flight from Sabre and persist it."""

    airline: str = Field(
        default="GF", min_length=2, max_length=2,
        pattern=r"^[A-Z0-9]{2}$",
        description="2-character IATA airline code",
    )
    flightNumber: str = Field(
        ..., min_length=1, max_length=5,
        pattern=r"^\d{1,5}$",
        description="Flight number (digits only)",
    )
    origin: str = Field(
        ..., min_length=3, max_length=3,
        pattern=r"^[A-Z]{3}$",
        description="3-letter IATA departure airport code",
    )
    departureDate: date = Field(..., description="Departure date YYYY-MM-DD")
    departureDateTime: datetime = Field(
        ..., description="Departure timestamp YYYY-MM-DDTHH:MM:SS"
    )
    flightSequenceNumber: int | None = Field(
        default=None,
        description="PostgreSQL flight_sequence_number from otp.flight_xml_current. "
                    "Required: requests without it are rejected with 422.",
    )
    serviceTypeCode: str | None = Field(
        default=None,
        description="IATA service type: J=scheduled, P=positioning/ferry, C=charter. "
                    "Only J flights are available in Sabre DCS.",
    )


class SabreApiResult(BaseModel):
    """Execution result for one Sabre business API."""

    status: Literal["success", "error"]
    apiType: str | None = None
    snapshotType: str | None = None
    requestId: str | None = None
    snapshotId: str | None = None
    checksum: str | None = None
    isDuplicate: bool | None = None
    changesStored: int | None = None
    httpStatus: int | None = None
    durationMs: int | None = None
    error: str | None = None


class SabreFlightPayload(BaseModel):
    """Normalized flight payload echoed back in the ingestion response."""

    airline: str
    flightNumber: str
    origin: str
    departureDate: str
    departureDateTime: str
    flightSequenceNumber: int | None = None


class SabreFlightIngestResult(BaseModel):
    """Per-flight ingestion outcome."""

    flight: SabreFlightPayload
    success: bool
    apis: dict[str, SabreApiResult]


class SabreIngestResponse(BaseModel):
    """Top-level response for the single-flight synchronous endpoint."""

    message: str
    processedFlights: int
    result: SabreFlightIngestResult


class SabreBatchRequest(BaseModel):
    """Payload for batch ingestion — accepts multiple flights."""

    flights: list[SabreIngestRequest] = Field(
        ..., min_length=1, max_length=50,
        description="One or more flights to ingest",
    )


class SabreBatchAccepted(BaseModel):
    """Returned immediately when a batch job is accepted."""

    jobId: str
    status: Literal["accepted"]
    flightsQueued: int
    message: str
    pollUrl: str


class SabreJobStatus(BaseModel):
    """Current state of a background ingestion job."""

    jobId: str
    status: Literal["accepted", "running", "completed", "partial", "failed"]
    flightsQueued: int
    flightsProcessed: int
    submittedAt: str
    startedAt: str | None = None
    completedAt: str | None = None
    results: list[SabreFlightIngestResult] | None = None
    error: str | None = None


# ── Background runner (Celery) ────────────────────────────────────────────
# Batch jobs are now dispatched to Celery workers via Redis broker.
# The in-process _run_batch_job is no longer used.


# ── Endpoints ─────────────────────────────────────────────────────────────

@router.post("/ingest", response_model=SabreIngestResponse)
async def ingest_flight(payload: SabreIngestRequest):
    """Trigger the Sabre SOAP pipeline for one flight (synchronous)."""
    _require_sequence_numbers([payload])
    feeder_payload = payload.model_dump(mode="json")
    try:
        result = await run_in_threadpool(run_feeder, [feeder_payload])
    except Exception as exc:
        logger.exception("Ingestion failed for %s%s",
                         payload.airline, payload.flightNumber)
        raise HTTPException(
            status_code=502,
            detail=f"Ingestion pipeline error: {exc}",
        )
    flight_result = result["results"][0] if result["results"] else None

    if flight_result is None:
        raise HTTPException(
            status_code=500, detail="Ingestion completed without a result")

    if not flight_result.get("success", False):
        raise HTTPException(
            status_code=409,
            detail=_extract_ingest_error(flight_result),
        )

    return {
        "message": "Sabre ingestion completed",
        "processedFlights": result["processedFlights"],
        "result": flight_result,
    }


@router.post(
    "/ingest/batch",
    response_model=SabreBatchAccepted,
    status_code=202,
)
async def ingest_batch(payload: SabreBatchRequest):
    """Accept a batch of flights for background ingestion.

    Returns immediately with a job ID.  Poll GET /flights/ingest/jobs/{jobId}
    for progress and results.  Dispatched to a Celery worker via Redis.
    """
    from backend.tasks.ingestion import run_batch_ingestion

    _require_sequence_numbers(payload.flights)
    job_id = _new_job_id()
    payloads = [f.model_dump(mode="json") for f in payload.flights]

    # Create job record in Redis
    create_job(job_id, len(payloads), job_type="ingestion")

    # Dispatch to Celery worker
    run_batch_ingestion.delay(job_id, payloads)

    return {
        "jobId": job_id,
        "status": "accepted",
        "flightsQueued": len(payloads),
        "message": f"Batch ingestion accepted — {len(payloads)} flight(s) queued",
        "pollUrl": f"/flights/ingest/jobs/{job_id}",
    }


@router.get("/ingest/jobs/{job_id}", response_model=SabreJobStatus)
async def get_job_status(job_id: str):
    """Poll the status of a background ingestion job (from Redis)."""
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job
