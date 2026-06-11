"""
Ensure all IATA codes exist in the airports table.

Prisma schema:
  model Airport {
    iataCode String @id @db.Char(3)   ← iataCode IS the primary key, no id column
    @@map("airports")
  }
"""
from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.canonical import ParsedSheet

_IATA_RE = re.compile(r"^[A-Z]{3}$")


async def ensure_airports(session: AsyncSession, sheet: ParsedSheet) -> int:
    codes: set[str] = set()
    for assembled in sheet.cards:
        codes.add(assembled.card.origin)
        codes.add(assembled.card.destination)

    valid = [c for c in codes if _IATA_RE.match(c)]
    if not valid:
        return 0

    await session.execute(
        text("""
            INSERT INTO airports ("iataCode")
            VALUES (:iataCode)
            ON CONFLICT ("iataCode") DO NOTHING
        """),
        [{"iataCode": code} for code in valid],
    )
    return len(valid)