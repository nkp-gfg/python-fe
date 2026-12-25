"""Celery tasks for Sabre ingestion — replaces asyncio.ensure_future pattern."""

import logging

import requests
from pymongo.errors import ConnectionFailure

from backend.celery_app import app
from backend.api.redis_client import (
    set_job_running, set_job_progress, set_ingestion_job_finished, set_job_failed,
    cache_invalidate_pattern,
)

logger = logging.getLogger(__name__)

# Every attempt opens a new Sabre session, so only failures that a later
# attempt can plausibly get past are retried.
TRANSIENT_ERRORS = (requests.ConnectionError, requests.Timeout, ConnectionFailure)


@app.task(bind=True, name="falconeye.ingest_batch", max_retries=2, default_retry_delay=30)
def run_batch_ingestion(self, job_id: str, payloads: list[dict],
                        completed_results: list[dict] | None = None) -> dict:
    """Execute the Sabre feeder pipeline for a batch of flights.

    Runs in a Celery worker thread — survives API restarts and supports
    retries, timeouts, and concurrency control.

    ``completed_results`` carries the results of flights finished by earlier
    attempts; ``payloads`` then holds only the flights still to be ingested.
    """
    from backend.feeder.runner import run_feeder
    from backend.feeder import storage

    completed_results = list(completed_results or [])
    done = len(completed_results)
    total = done + len(payloads)
    finished: list[dict] = []

    if self.request.retries == 0:
        set_job_running(job_id)

    try:
        # Ensure storage layer has a DB connection in the worker process
        storage.get_db()
        storage.ensure_indexes()

        if payloads:
            run_feeder(
                payloads,
                progress_callback=_make_progress_cb(job_id, total, offset=done),
                results=finished,
            )
    except TRANSIENT_ERRORS as exc:
        if self.request.retries < self.max_retries:
            logger.warning(
                "Batch ingestion job %s hit a transient error after %d/%d flights; retrying",
                job_id, done + len(finished), total)
            raise self.retry(
                exc=exc,
                args=(job_id, payloads[len(finished):]),
                kwargs={"completed_results": completed_results + finished},
            )
        logger.exception("Batch ingestion job %s failed", job_id)
        set_job_failed(job_id, str(exc))
        raise
    except Exception as exc:
        logger.exception("Batch ingestion job %s failed", job_id)
        set_job_failed(job_id, str(exc))
        raise

    results = completed_results + finished
    set_ingestion_job_finished(job_id, len(results), results)

    # Invalidate cached flight lists so dashboard picks up new data
    cache_invalidate_pattern("flights:*")

    return {
        "jobId": job_id,
        "processedFlights": len(results),
    }


def _make_progress_cb(job_id: str, total: int, offset: int = 0):
    """Return a callback that run_feeder can call after each flight."""
    def _on_progress(index: int, flight_key: str):
        processed = offset + index
        set_job_progress(
            job_id, processed, total,
            message=f"Processing {flight_key} ({processed}/{total})",
        )
    return _on_progress
