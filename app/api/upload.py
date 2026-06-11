"""
POST /upload/url
───────────────
Called by Next.js immediately after UploadThing finishes storing the file.

Flow:
  1. Validate the shared service secret (X-Service-Key header).
  2. Create a job record and return job_id immediately (202 Accepted).
  3. Kick off process_rate_job as a BackgroundTask.
  4. Next.js polls GET /status/{job_id} for progress.
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, status

from app.core.config import settings
from app.core.progress import new_job
from app.jobs.process_job import process_rate_job
from app.schemas.requests import UploadJobRequest

router = APIRouter()


@router.post("/upload/url", status_code=status.HTTP_202_ACCEPTED)
async def submit_upload_job(
    body: UploadJobRequest,
    background_tasks: BackgroundTasks,
    x_service_key: str | None = Header(default=None, alias="x-service-key"),
) -> dict:
    # ── Auth ──────────────────────────────────────────────────────────────
    if x_service_key != settings.service_secret_key:
        raise HTTPException(status_code=401, detail="Invalid service key")

    # ── Create job ────────────────────────────────────────────────────────
    job_id = new_job(vendor=body.vendor)

    # ── Kick off background work ──────────────────────────────────────────
    background_tasks.add_task(
        process_rate_job,
        job_id=job_id,
        file_url=body.file_url,
        file_name=body.file_name,
        vendor=body.vendor,
        effective_from=body.effective_from,
        uploaded_by=body.uploaded_by,
    )

    return {
        "job_id": job_id,
        "message": "Job queued. Poll /status/{job_id} for progress.",
    }