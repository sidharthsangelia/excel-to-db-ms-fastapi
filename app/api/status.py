"""
GET  /status/{job_id}   → poll job progress
POST /activate          → flip a staged version to active
GET  /versions          → list recent versions per vendor
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from sqlalchemy import text

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.progress import get_job
from app.schemas.requests import ActivateVersionRequest
from datetime import datetime

router = APIRouter()


def _auth(key: str | None) -> None:
    if key != settings.service_secret_key:
        raise HTTPException(status_code=401, detail="Invalid service key")


@router.get("/status/{job_id}")
async def get_job_status(
    job_id: str,
    x_service_key: str | None = Header(default=None, alias="x-service-key"),
) -> dict:
    _auth(x_service_key)

    job = get_job(job_id)
    if job:
        return job

    # Fallback: try the DB (survives service restarts)
    async with AsyncSessionLocal() as session:
        row = await session.execute(
            text("SELECT * FROM rate_load_jobs WHERE id = :id"),
            {"id": job_id},
        )
        db_row = row.mappings().first()
        if not db_row:
            raise HTTPException(status_code=404, detail="Job not found")
        return dict(db_row)


@router.post("/activate")
async def activate_version(
    body: ActivateVersionRequest,
    x_service_key: str | None = Header(default=None, alias="x-service-key"),
) -> dict:
    _auth(x_service_key)
 
    async with AsyncSessionLocal() as session:
        # ── 1. Fetch the staged version
        #    Table: "RateVersion" (Prisma PascalCase)
        #    Columns: id, vendor, "isStaged", "isActive"  (Prisma camelCase)
        result = await session.execute(
            text("""
                SELECT id, vendor, "isStaged", "isActive"
                FROM "RateVersion"
                WHERE id = :vid
            """),
            {"vid": body.version_id},
        )
        version = result.mappings().first()
 
        if not version:
            raise HTTPException(status_code=404, detail="Version not found")
        if version["isActive"]:
            raise HTTPException(status_code=409, detail="Version is already active")
        if not version["isStaged"]:
            raise HTTPException(
                status_code=409,
                detail="Version is not in staged state",
            )
 
        vendor = version["vendor"]
 
        # ── 2. Block on unresolved conflicts (except LANE_ADDED)
        #    Table: rate_conflicts (raw SQL → snake_case columns)
        # conflict_check = await session.execute(
        #     text("""
        #         SELECT COUNT(*) AS cnt
        #         FROM rate_conflicts
        #         WHERE staging_version = :vid
        #           AND resolution IS NULL
        #           AND conflict_type != 'LANE_ADDED'
        #     """),
        #     {"vid": body.version_id},
        # )
        # unresolved = conflict_check.scalar_one()
        # if unresolved > 0:
        #     raise HTTPException(
        #         status_code=409,
        #         detail=(
        #             f"{unresolved} unresolved conflict(s) exist. "
        #             "Review and resolve them before activating."
        #         ),
        #     )
 
        now = datetime.utcnow()
        activated_by = body.activated_by or "system"
 
        try:
            # ── 3. Archive the currently active version for this vendor
            #    Set "isActive"=false, "effectiveTo"=now
            await session.execute(
                text("""
                    UPDATE "RateVersion"
                    SET "isActive"    = FALSE,
                        "effectiveTo" = :now
                    WHERE vendor     = :vendor
                      AND "isActive" = TRUE
                """),
                {"now": now, "vendor": vendor},
            )
 
            # ── 4. Apply "keep_old" conflict overrides into the staged version
            #    For any conflict resolved as 'keep_old', pull the rate from
            #    the outgoing active version's slab and write it into the
            #    staged version's corresponding slab.
            #    Tables: rate_conflicts (snake), "RateSlab" (Prisma camelCase),
            #            "RateCard" (Prisma camelCase)
            # await session.execute(
            #     text("""
            #         UPDATE "RateSlab" new_rs
            #         SET "ratePerKg" = old_rs."ratePerKg",
            #             "minCharge" = old_rs."minCharge"
            #         FROM rate_conflicts rc
            #         JOIN "RateCard" new_rc
            #             ON new_rc."versionId" = :vid
            #            AND new_rc.origin      = rc.origin
            #            AND new_rc.destination = rc.destination
            #            AND new_rc."cargoType"::TEXT = rc.cargo_type
            #         JOIN "RateSlab" old_rs
            #             ON old_rs."rateCardId" IN (
            #                 SELECT arc.id FROM "RateCard" arc
            #                 JOIN "RateVersion" arv
            #                     ON arv.id = arc."versionId"
            #                    AND arv.vendor = :vendor
            #                    AND arv."isActive" = FALSE   -- just archived above
            #                    AND arv."effectiveTo" = :now
            #                 WHERE arc.origin      = rc.origin
            #                   AND arc.destination = rc.destination
            #                   AND arc."cargoType"::TEXT = rc.cargo_type
            #             )
            #            AND old_rs."weightMin" = new_rs."weightMin"
            #         WHERE rc.staging_version = :vid
            #           AND rc.resolution      = 'keep_old'
            #           AND new_rs."rateCardId" = new_rc.id
            #     """),
            #     {"vid": body.version_id, "vendor": vendor, "now": now},
            # )
 
            # ── 5. Flip the staged version live
            await session.execute(
                text("""
                    UPDATE "RateVersion"
                    SET "isActive"    = TRUE,
                        "isStaged"    = FALSE,
                        "activatedAt" = :now,
                        "activatedBy" = :by
                    WHERE id = :vid
                """),
                {"now": now, "by": activated_by, "vid": body.version_id},
            )
 
            await session.commit()
 
        except HTTPException:
            raise
        except Exception as exc:
            await session.rollback()
            raise HTTPException(status_code=500, detail=str(exc)) from exc
 
        return {
            "success": True,
            "version_id": body.version_id,
            "vendor": vendor,
            "activated_by": activated_by,
            "activated_at": now.isoformat(),
            "message": f"{vendor} rates are now live.",
        }
 
 


@router.get("/versions")
async def list_versions(
    vendor: str | None = None,
    x_service_key: str | None = Header(default=None, alias="x-service-key"),
) -> list[dict]:
    _auth(x_service_key)

    async with AsyncSessionLocal() as session:
        query = """
            SELECT id, vendor, effective_from, is_active, is_staged,
                   source_filename, uploaded_by, uploaded_at
            FROM "RateVersion"
            WHERE 1=1
        """
        params: dict = {}
        if vendor:
            query += " AND vendor = :vendor"
            params["vendor"] = vendor.upper()
        query += " ORDER BY uploaded_at DESC LIMIT 50"

        result = await session.execute(text(query), params)
        return [dict(r) for r in result.mappings()]