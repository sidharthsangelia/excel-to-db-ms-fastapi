"""
Rate Loader Microservice
────────────────────────
Exposes three groups of endpoints:

  POST /upload/url        Submit a new load job (returns job_id immediately)
  GET  /status/{job_id}   Poll job progress
  POST /activate          Flip a staged version live
  GET  /versions          List recent versions

Designed to be called server-to-server from your Next.js app.
All endpoints require the X-Service-Key header.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import status as status_router
from app.api import upload as upload_router
from app.core.config import settings
from app.core.database import dispose_engine
from app.core.progress import init_jobs_table


@asynccontextmanager
async def lifespan(app: FastAPI):
    # startup
    await init_jobs_table()
    yield
    # shutdown
    await dispose_engine()


app = FastAPI(
    title="Rate Loader Service",
    description="Parses vendor CSV files and loads domestic air freight rates into Neon PostgreSQL.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.allowed_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.include_router(upload_router.router, tags=["upload"])
app.include_router(status_router.router, tags=["status"])


@app.get("/health", tags=["health"])
async def health() -> dict:
    return {"status": "ok"}