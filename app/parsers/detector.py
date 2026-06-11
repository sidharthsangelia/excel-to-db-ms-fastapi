"""
Vendor detector.

Looks at the CSV column set and returns 'EDS', 'INDIGO', or 'AIR_INDIA'.
This lets the API caller skip the vendor field when the file is unambiguous
(all three parsers expect different column shapes).
"""
from __future__ import annotations

import io

import pandas as pd

# Columns that are unique to each vendor's output CSV
_EDS_SIGNATURE = {"net_rate_per_kg", "ops_suspended", "component_mismatch", "has_flat_discount"}
_INDIGO_SIGNATURE = {"applicable_flights", "sector_surcharge_amt", "commodity_surcharge_amt"}
_AI_SIGNATURE = {"applicable_flight", "surcharge_text", "seasonal_surcharge", "sector"}


def detect_vendor(csv_bytes: bytes) -> str:
    """
    Read just the header row and return the vendor string.
    Raises ValueError if the file can't be matched.
    """
    header_line = csv_bytes.split(b"\n", 1)[0].decode("utf-8", errors="replace")
    cols = {c.strip().lower() for c in header_line.split(",")}

    if _EDS_SIGNATURE.issubset(cols):
        return "EDS"
    if _INDIGO_SIGNATURE.issubset(cols):
        return "INDIGO"
    if _AI_SIGNATURE.issubset(cols):
        return "AIR_INDIA"

    raise ValueError(
        f"Cannot auto-detect vendor from columns: {sorted(cols)}. "
        "Pass vendor= explicitly."
    )