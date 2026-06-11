"""
Insert per-vendor AWB charges.
- Table  : "VendorAwbCharge"  (Prisma PascalCase)
- Columns: camelCase → "versionId", "chargeType", "amountPerKg", etc.
- id     : app-generated cuid
- No :: casts — pass Python Decimal objects directly
"""
from __future__ import annotations

from decimal import Decimal

from cuid2 import Cuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_cuid = Cuid()

_AWB_CHARGES: dict[str, list[dict]] = {
    "INDIGO": [
        {"chargeType": "AWB_AGENT",   "amountPerKg": Decimal("2.0"),  "amountFlat": None,           "minAmount": Decimal("500"),  "appliesTo": None,        "notes": "Air waybill charges due agent"},
        {"chargeType": "AWB_CARRIER", "amountPerKg": Decimal("3.0"),  "amountFlat": None,           "minAmount": Decimal("300"),  "appliesTo": None,        "notes": "Air waybill charges due carrier"},
        {"chargeType": "TRANSACTION", "amountPerKg": None,            "amountFlat": Decimal("500"), "minAmount": None,            "appliesTo": "COUNTER",   "notes": "Counter AWB transaction charge"},
        {"chargeType": "DO",          "amountPerKg": None,            "amountFlat": Decimal("150"), "minAmount": None,            "appliesTo": None,        "notes": "DO charges per AWB"},
        {"chargeType": "ADMIN_METRO", "amountPerKg": Decimal("3.0"),  "amountFlat": None,           "minAmount": None,            "appliesTo": "METRO",     "notes": "Admin charge from DEL/BOM/BLR/MAA/CCU/HYD"},
        {"chargeType": "ADMIN_OTHER", "amountPerKg": Decimal("2.0"),  "amountFlat": None,           "minAmount": None,            "appliesTo": "NON_METRO", "notes": "Admin charge from all other stations"},
        {"chargeType": "DRY_ICE",     "amountPerKg": Decimal("3.0"),  "amountFlat": Decimal("1000"),"minAmount": None,            "appliesTo": "DRY_ICE",   "notes": "Dry ice handling + surcharge"},
    ],
    "AIR_INDIA": [
        {"chargeType": "DD_AWB",          "amountPerKg": Decimal("3.0"),    "amountFlat": None,           "minAmount": Decimal("500"), "appliesTo": None,  "notes": "DD AWB fee effective 16-Feb-24"},
        {"chargeType": "MISC_HANDLING",   "amountPerKg": None,              "amountFlat": Decimal("125"), "minAmount": None,           "appliesTo": None,  "notes": "Miscellaneous handling charges per AWB"},
        {"chargeType": "FL_HANDLING",     "amountPerKg": Decimal("2.35"),   "amountFlat": None,           "minAmount": Decimal("235"), "appliesTo": "FL",  "notes": "FL handling all stations except BLR/RAP"},
        {"chargeType": "FL_HANDLING_BLR", "amountPerKg": Decimal("2.5"),    "amountFlat": None,           "minAmount": None,           "appliesTo": "BLR", "notes": "FL handling for BLR"},
        {"chargeType": "SS_SURCHARGE",    "amountPerKg": Decimal("5.0"),    "amountFlat": None,           "minAmount": None,           "appliesTo": None,  "notes": "SS surcharge effective 03-Apr-2026"},
    ],
    "EDS": [],
}


async def insert_awb_charges(
    session: AsyncSession,
    version_id: str,
    vendor: str,
) -> int:
    charges = _AWB_CHARGES.get(vendor, [])
    if not charges:
        return 0

    rows = [
        {
            "id":          _cuid.generate(),
            "versionId":   version_id,
            "vendor":      vendor,
            "chargeType":  c["chargeType"],
            "amountPerKg": c["amountPerKg"],   # Decimal or None — no cast needed
            "amountFlat":  c["amountFlat"],
            "minAmount":   c["minAmount"],
            "appliesTo":   c["appliesTo"],
            "notes":       c["notes"],
        }
        for c in charges
    ]

    await session.execute(
        text("""
            INSERT INTO "VendorAwbCharge" (
                id, "versionId", vendor, "chargeType",
                "amountPerKg", "amountFlat", "minAmount",
                "appliesTo", notes
            ) VALUES (
                :id, :versionId, :vendor, :chargeType,
                :amountPerKg, :amountFlat, :minAmount,
                :appliesTo, :notes
            )
        """),
        rows,
    )
    return len(rows)