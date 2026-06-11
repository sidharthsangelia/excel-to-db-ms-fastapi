"""
Core loader — Prisma-compatible.

Tables : PascalCase  → "RateVersion", "RateCard", "RateSlab",
                       "FlightSurcharge", "VendorAwbCharge"
         Exception   → airports  (@@map("airports") in Prisma schema)
Columns: camelCase   → "versionId", "cargoType", "ratePerKg", etc.
IDs    : Prisma @default(cuid()) is app-side — no DB default exists.
         Every id is generated in Python with cuid2 before INSERT.

IMPORTANT — asyncpg + SQLAlchemy named params:
  asyncpg uses $1,$2 positional params internally.
  The :: cast operator (e.g. :foo::date) breaks param parsing because
  asyncpg sees "::date" as part of the parameter name.
  Fix: pass typed Python objects (date, Decimal) directly — SQLAlchemy
  handles the DB type mapping. Never use :param::type syntax.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Awaitable, Callable

from cuid2 import Cuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.loaders.airports import ensure_airports
from app.loaders.awb import insert_awb_charges
from app.models.canonical import AssembledCard, ParsedSheet

_cuid = Cuid()

def _id() -> str:
    return _cuid.generate()

def _dec(val: str | None) -> Decimal | None:
    """Convert string to Decimal, return None for NULL strings."""
    if val is None:
        return None
    try:
        return Decimal(val)
    except InvalidOperation:
        return None

_BATCH = 200

ProgressCallback = Callable[[int, int, str], Awaitable[None]]

_DATE_RE = re.compile(r"(\d{1,2})[-/](\w{3,9})[-/](\d{2,4})")

def _parse_date(val: str | None) -> date | None:
    """Return a Python date object (not a string) so asyncpg maps it correctly."""
    if not val:
        return None
    try:
        return datetime.fromisoformat(val).date()
    except ValueError:
        pass
    for fmt in ("%d-%b-%Y", "%d-%b-%y", "%d/%b/%Y", "%d/%b/%y"):
        try:
            return datetime.strptime(val, fmt).date()
        except ValueError:
            pass
    return None


async def load_sheet(
    session: AsyncSession,
    sheet: ParsedSheet,
    effective_from: date,
    uploaded_by: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> dict:

    # ── 1. RateVersion ────────────────────────────────────────────────────
    version_id = _id()
    await session.execute(
        text("""
            INSERT INTO "RateVersion" (
                id, vendor, "effectiveFrom", "isActive",
                "isStaged", "sourceFilename", "uploadedBy"
            ) VALUES (
                :id, :vendor, :eff_from, FALSE,
                TRUE, :filename, :uploaded_by
            )
        """),
        {
            "id":          version_id,
            "vendor":      sheet.vendor,
            "eff_from":    effective_from,        # Python date → asyncpg maps correctly
            "filename":    sheet.source_filename,
            "uploaded_by": uploaded_by,
        },
    )

    # ── 2. Airports ───────────────────────────────────────────────────────
    await ensure_airports(session, sheet)

    # ── 3. Cards + slabs + surcharges ─────────────────────────────────────
    total               = len(sheet.cards)
    cards_inserted      = 0
    slabs_inserted      = 0
    surcharges_inserted = 0
    base_card_index: dict[tuple[str, str, str, str], str] = {}

    for batch_start in range(0, total, _BATCH):
        batch: list[AssembledCard] = sheet.cards[batch_start : batch_start + _BATCH]

        # ── 3a. RateCard ──────────────────────────────────────────────────
        card_ids = [_id() for _ in batch]
        card_params = []
        for i, ac in enumerate(batch):
            c = ac.card
            card_params.append({
                "id":                    card_ids[i],
                "versionId":             version_id,
                "vendor":                c.vendor,
                "origin":                c.origin,
                "destination":           c.destination,
                "cargoType":             c.cargo_type,
                "commodity":             c.commodity,
                "volDivisor":            c.vol_divisor,
                "rateIncludesSurcharges": c.rate_includes_surcharges,
                "region":                c.region,
                "flightNo":              c.flight_no,
                "airline":               c.airline,
                "depTime":               c.dep_time,
                "arrTime":               c.arr_time,
                "timeSlab":              c.time_slab,
                "consolCode":            c.consol_code,
                "isTransit":             c.is_transit,
                "opsSuspended":          c.ops_suspended,
                "componentMismatch":     c.component_mismatch,
                "sector":                c.sector,
                "applicableFlightScope": c.applicable_flight_scope,
                # Pass Python date object — no ::date cast needed
                "effectiveDate":         _parse_date(c.effective_date),
                "remarks":               c.remarks,
            })

        await session.execute(
            text("""
                INSERT INTO "RateCard" (
                    id, "versionId", vendor, origin, destination,
                    "cargoType", commodity, "volDivisor",
                    "rateIncludesSurcharges", region,
                    "flightNo", airline, "depTime", "arrTime",
                    "timeSlab", "consolCode",
                    "isTransit", "opsSuspended", "componentMismatch",
                    sector, "applicableFlightScope",
                    "effectiveDate", remarks
                ) VALUES (
                    :id, :versionId, :vendor, :origin, :destination,
                    :cargoType, :commodity, :volDivisor,
                    :rateIncludesSurcharges, :region,
                    :flightNo, :airline, :depTime, :arrTime,
                    :timeSlab, :consolCode,
                    :isTransit, :opsSuspended, :componentMismatch,
                    :sector, :applicableFlightScope,
                    :effectiveDate, :remarks
                )
            """),
            card_params,
        )
        cards_inserted += len(batch)

        for i, ac in enumerate(batch):
            c = ac.card
            if not c.applicable_flight_scope:
                key = (c.origin, c.destination, c.cargo_type, c.commodity or "")
                base_card_index[key] = card_ids[i]

        # ── 3b. RateSlab ──────────────────────────────────────────────────
        slab_params = []
        for i, ac in enumerate(batch):
            for s in ac.slabs:
                slab_params.append({
                    "id":           _id(),
                    "rateCardId":   card_ids[i],
                    "slabLabel":    s.slab_label,
                    # Pass Decimal objects directly — no ::numeric cast needed
                    "weightMin":    s.weight_min,
                    "weightMax":    s.weight_max,
                    "ratePerKg":    s.rate_per_kg,
                    "minCharge":    s.min_charge,
                    "rate100kg":    s.rate_100kg,
                    "flatRate":     s.flat_rate,
                    "miscCharges":  s.misc_charges,
                    "airportOut":   s.airport_out,
                    "airportRet":   s.airport_ret,
                    "surchargeComp": s.surcharge_comp,
                })

        if slab_params:
            await session.execute(
                text("""
                    INSERT INTO "RateSlab" (
                        id, "rateCardId", "slabLabel",
                        "weightMin", "weightMax", "ratePerKg", "minCharge",
                        "rate100kg", "flatRate", "miscCharges",
                        "airportOut", "airportRet", "surchargeComp"
                    ) VALUES (
                        :id, :rateCardId, :slabLabel,
                        :weightMin, :weightMax, :ratePerKg, :minCharge,
                        :rate100kg, :flatRate, :miscCharges,
                        :airportOut, :airportRet, :surchargeComp
                    )
                """),
                slab_params,
            )
            slabs_inserted += len(slab_params)

        # ── 3c. FlightSurcharge (per-card) ────────────────────────────────
        sur_params = []
        for i, ac in enumerate(batch):
            for sur in ac.surcharges:
                sur_params.append({
                    "id":                 _id(),
                    "rateCardId":         card_ids[i],
                    "surchargeType":      sur.surcharge_type,
                    "flightNo":           sur.flight_no,
                    "surchargePerKg":     sur.surcharge_per_kg,   # already Decimal
                    "surchargeText":      sur.surcharge_text,
                    "appliesToCommodity": sur.applies_to_commodity,
                })

        if sur_params:
            await session.execute(
                text("""
                    INSERT INTO "FlightSurcharge" (
                        id, "rateCardId", "surchargeType",
                        "flightNo", "surchargePerKg",
                        "surchargeText", "appliesToCommodity"
                    ) VALUES (
                        :id, :rateCardId, :surchargeType,
                        :flightNo, :surchargePerKg,
                        :surchargeText, :appliesToCommodity
                    )
                """),
                sur_params,
            )
            surcharges_inserted += len(sur_params)

        if on_progress:
            await on_progress(min(batch_start + _BATCH, total), total, "loading_cards")

    # ── 4. Pending Air India flight-specific surcharges ───────────────────
    pending_params = []
    for lookup_key, sur in sheet.pending_flight_surcharges:
        base_card_id = base_card_index.get(lookup_key)
        if base_card_id:
            pending_params.append({
                "id":                 _id(),
                "rateCardId":         base_card_id,
                "surchargeType":      sur.surcharge_type,
                "flightNo":           sur.flight_no,
                "surchargePerKg":     sur.surcharge_per_kg,
                "surchargeText":      sur.surcharge_text,
                "appliesToCommodity": sur.applies_to_commodity,
            })

    if pending_params:
        await session.execute(
            text("""
                INSERT INTO "FlightSurcharge" (
                    id, "rateCardId", "surchargeType",
                    "flightNo", "surchargePerKg",
                    "surchargeText", "appliesToCommodity"
                ) VALUES (
                    :id, :rateCardId, :surchargeType,
                    :flightNo, :surchargePerKg,
                    :surchargeText, :appliesToCommodity
                )
            """),
            pending_params,
        )
        surcharges_inserted += len(pending_params)

    # ── 5. AWB charges ────────────────────────────────────────────────────
    awb_inserted = await insert_awb_charges(session, version_id, sheet.vendor)

    if on_progress:
        await on_progress(total, total, "done")

    return {
        "version_id":           version_id,
        "vendor":               sheet.vendor,
        "cards_inserted":       cards_inserted,
        "slabs_inserted":       slabs_inserted,
        "surcharges_inserted":  surcharges_inserted,
        "awb_charges_inserted": awb_inserted,
    }