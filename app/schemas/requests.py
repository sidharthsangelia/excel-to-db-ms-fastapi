from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, HttpUrl, field_validator


class UploadJobRequest(BaseModel):
    """
    POST /upload/url
    Called by Next.js after UploadThing finishes storing the file.
    """
    file_url: str                            # UploadThing CDN URL
    file_name: str                           # original filename for audit
    vendor: Optional[Literal["EDS", "INDIGO", "AIR_INDIA"]] = None
    # If None, auto-detect from CSV column headers
    effective_from: Optional[date] = None    # defaults to today
    uploaded_by: Optional[str] = None        # Clerk userId


class JobStatusResponse(BaseModel):
    id: str
    vendor: Optional[str]
    status: str      # pending | downloading | parsing | loading | done | failed
    step: str
    pct: int
    message: str
    result: Optional[dict] = None
    error: Optional[str] = None
    created_at: str
    updated_at: str


class ActivateVersionRequest(BaseModel):
    version_id: str
    activated_by: Optional[str] = None