"""
Progress tracking for rate-load jobs.

We keep an in-memory dict (fast for SSE polling) and also persist to a
lightweight `rate_load_jobs` table so progress survives a service restart.

The table is created at startup if it doesn't exist — no migration needed.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from app.core.database import AsyncSessionLocal

_jobs: dict[str, dict[str, Any]] = {}
_lock = asyncio.Lock()


class JobStatus(str, Enum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    PARSING = "parsing"
    LOADING = "loading"
    DONE = "done"
    FAILED = "failed"


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS rate_load_jobs (
    id            TEXT PRIMARY KEY,
    vendor        TEXT,
    status        TEXT NOT NULL DEFAULT 'pending',
    step          TEXT,
    pct           INT  NOT NULL DEFAULT 0,
    message       TEXT,
    result        JSONB,
    error         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


async def init_jobs_table() -> None:
    async with AsyncSessionLocal() as session:
        await session.execute(text(CREATE_TABLE_SQL))
        await session.commit()


def new_job(vendor: str | None = None) -> str:
    job_id = str(uuid4())
    _jobs[job_id] = {
        "id": job_id,
        "vendor": vendor,
        "status": JobStatus.PENDING,
        "step": "queued",
        "pct": 0,
        "message": "Job created",
        "result": None,
        "error": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    return job_id


def get_job(job_id: str) -> dict[str, Any] | None:
    return _jobs.get(job_id)


async def update_job(
    job_id: str,
    status: JobStatus | None = None,
    step: str | None = None,
    pct: int | None = None,
    message: str | None = None,
    result: dict | None = None,
    error: str | None = None,
    vendor: str | None = None,
) -> None:
    async with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        now = datetime.now(timezone.utc).isoformat()
        if status is not None:
            job["status"] = status
        
        if vendor is not None:
            job["vendor"] = vendor

        if step is not None:
            job["step"] = step
        if pct is not None:
            job["pct"] = pct
        if message is not None:
            job["message"] = message
        if result is not None:
            job["result"] = result
        if error is not None:
            job["error"] = error
        job["updated_at"] = now

    # Persist to DB (best-effort — don't fail the job if this errors)
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(
                text("""
                    INSERT INTO rate_load_jobs
                        (id, vendor, status, step, pct, message, result, error, updated_at)
                    VALUES
                        (:id, :vendor, :status, :step, :pct, :message,
                         :result::jsonb, :error, NOW())
                    ON CONFLICT (id) DO UPDATE SET
                        status     = EXCLUDED.status,
                        step       = EXCLUDED.step,
                        pct        = EXCLUDED.pct,
                        message    = EXCLUDED.message,
                        result     = EXCLUDED.result,
                        error      = EXCLUDED.error,
                        updated_at = NOW()
                """),
                {
                    "id": job_id,
                    "vendor": _jobs[job_id].get("vendor"),
                    "status": _jobs[job_id]["status"],
                    "step": _jobs[job_id]["step"],
                    "pct": _jobs[job_id]["pct"],
                    "message": _jobs[job_id]["message"],
                    "result": str(_jobs[job_id]["result"]) if _jobs[job_id]["result"] else None,
                    "error": _jobs[job_id]["error"],
                },
            )
            await session.commit()
    except Exception:
        pass  # progress loss on restart is acceptable