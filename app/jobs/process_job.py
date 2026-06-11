"""
Background job: download CSV → detect vendor → parse → load → update progress.

This runs in a FastAPI BackgroundTask so it doesn't block the HTTP response.
Progress is written to the in-memory store (and DB) at each step so the
Next.js front-end can poll /status/{job_id}.
"""
from __future__ import annotations

import io
from datetime import date

import httpx

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.progress import JobStatus, update_job
from app.loaders.rate_loader import load_sheet
from app.parsers.air_india import parse_air_india
from app.parsers.detector import detect_vendor
from app.parsers.eds import parse_eds
from app.parsers.indigo import parse_indigo


async def process_rate_job(
    job_id: str,
    file_url: str,
    file_name: str,
    vendor: str | None,
    effective_from: date | None,
    uploaded_by: str | None,
) -> None:
    """Entry point called by the FastAPI BackgroundTask."""
    eff = effective_from or date.today()

    # ── Step 1: Download ──────────────────────────────────────────────────
    await update_job(job_id, status=JobStatus.DOWNLOADING, step="downloading", pct=5,
                     message="Downloading file from storage…")
    try:
        max_bytes = settings.max_download_mb * 1024 * 1024
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(file_url)
            resp.raise_for_status()
            csv_bytes = resp.content
            if len(csv_bytes) > max_bytes:
                raise ValueError(
                    f"File too large: {len(csv_bytes) // 1024} KB "
                    f"(max {settings.max_download_mb} MB)"
                )
    except Exception as exc:
        await update_job(job_id, status=JobStatus.FAILED, step="download_failed",
                         pct=0, error=str(exc),
                         message=f"Download failed: {exc}")
        return

    # ── Step 2: Detect vendor ──────────────────────────────────────────────
    await update_job(job_id, step="detecting_vendor", pct=10,
                     message="Detecting vendor from CSV headers…")
    try:
        if not vendor:
            vendor = detect_vendor(csv_bytes)
        await update_job(job_id, vendor=vendor)
    except Exception as exc:
        await update_job(job_id, status=JobStatus.FAILED, step="detection_failed",
                         pct=10, error=str(exc),
                         message=f"Vendor detection failed: {exc}")
        return

    # ── Step 3: Parse ──────────────────────────────────────────────────────
    await update_job(job_id, status=JobStatus.PARSING, step="parsing", pct=20,
                     message=f"Parsing {vendor} CSV…")
    try:
        if vendor == "EDS":
            sheet = parse_eds(csv_bytes, file_name)
        elif vendor == "INDIGO":
            sheet = parse_indigo(csv_bytes, file_name)
        elif vendor == "AIR_INDIA":
            sheet = parse_air_india(csv_bytes, file_name)
        else:
            raise ValueError(f"Unknown vendor: {vendor}")

        if not sheet.cards:
            raise ValueError("Parsed sheet has 0 cards. Check CSV format.")

        await update_job(
            job_id, step="parsed", pct=35,
            message=f"Parsed {len(sheet.cards)} rate cards. Loading into DB…",
        )
    except Exception as exc:
        await update_job(job_id, status=JobStatus.FAILED, step="parse_failed",
                         pct=20, error=str(exc),
                         message=f"Parse failed: {exc}")
        return

    # ── Step 4: Load ───────────────────────────────────────────────────────
    await update_job(job_id, status=JobStatus.LOADING, step="loading", pct=40,
                     message="Loading rate cards into database…")

    total_cards = len(sheet.cards)

    async def on_progress(done: int, total: int, step: str) -> None:
        pct = 40 + int((done / max(total, 1)) * 55)   # 40 → 95
        await update_job(
            job_id, pct=pct,
            message=f"Loading… {done}/{total} cards",
        )

    try:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                result = await load_sheet(
                    session=session,
                    sheet=sheet,
                    effective_from=eff,
                    uploaded_by=uploaded_by,
                    on_progress=on_progress,
                )
    except Exception as exc:
        await update_job(job_id, status=JobStatus.FAILED, step="load_failed",
                         pct=40, error=str(exc),
                         message=f"DB load failed: {exc}")
        return

    # ── Done ───────────────────────────────────────────────────────────────
    await update_job(
        job_id,
        status=JobStatus.DONE,
        step="done",
        pct=100,
        message=(
            f"✓ Loaded {result['cards_inserted']} cards, "
            f"{result['slabs_inserted']} slabs. "
            f"Version staged — activate from the dashboard."
        ),
        result=result,
    )