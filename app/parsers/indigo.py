"""
IndiGo parser.

The CSV has one row per weight slab. Rows sharing the same
(origin, destination, cargo_type, applicable_flights, applicable_commodity)
form one RateCard with N RateSlabs.

Surcharges (sector_surcharge_amt, commodity_surcharge_amt) are stored
once per card.
"""
from __future__ import annotations

import io
from decimal import Decimal, InvalidOperation

import pandas as pd

from app.models.canonical import (
    AssembledCard,
    CanonicalRateCard,
    CanonicalSlab,
    CanonicalSurcharge,
    ParsedSheet,
)

_VALID_CARGO = {"GCR", "LEAN", "SCR", "HEA", "XPS", "DGR", "PRIME"}


def _d(val) -> Decimal | None:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    try:
        return Decimal(str(val))
    except InvalidOperation:
        return None


def _s(val) -> str | None:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    s = str(val).strip()
    return s if s and s.lower() not in ("nan", "none", "nat") else None


def _read_input_file(file_bytes: bytes) -> pd.DataFrame:
    """
    Accept both CSV and XLSX uploads.
    Tries common encodings before failing.
    """

    # XLSX files always start with PK
    if file_bytes[:4] == b"PK\x03\x04":
        return pd.read_excel(io.BytesIO(file_bytes))

    encodings = [
        "utf-8",
        "utf-8-sig",
        "cp1252",
        "latin1",
        "utf-16",
    ]

    last_error = None

    for encoding in encodings:
        try:
            return pd.read_csv(
                io.BytesIO(file_bytes),
                encoding=encoding,
                low_memory=False,
            )
        except UnicodeDecodeError as exc:
            last_error = exc

    raise ValueError(
        f"Unable to read uploaded file. Last decode error: {last_error}"
    )


def parse_indigo(csv_bytes: bytes, source_filename: str) -> ParsedSheet:
    df = _read_input_file(csv_bytes)
    df.columns = [
    str(col).strip().lower()
    for col in df.columns
    ]

    # Fill NaN with empty string for groupby keys
    for col in ["applicable_flights", "applicable_commodity"]:
        if col in df.columns:
            df[col] = df[col].fillna("")

    df = df.dropna(subset=["origin", "destination", "cargo_type", "rate_per_kg"])

    GROUP_KEYS = [
        "origin", "destination", "cargo_type",
        "applicable_flights", "applicable_commodity",
    ]

    sheet = ParsedSheet(vendor="INDIGO", source_filename=source_filename)

    for keys, grp in df.groupby(GROUP_KEYS):
        origin, destination, cargo_type, app_flights, app_commodity = keys

        origin = str(origin).strip().upper()
        destination = str(destination).strip().upper()

        if not (len(origin) == 3 and len(destination) == 3):
            continue

        cargo_type = str(cargo_type).strip().upper()
        if cargo_type not in _VALID_CARGO:
            cargo_type = "GCR"

        sample = grp.iloc[0]

        card = CanonicalRateCard(
            origin=origin,
            destination=destination,
            vendor="INDIGO",
            cargo_type=cargo_type,
            commodity=_s(app_commodity) if app_commodity else None,
            vol_divisor=int(sample.get("vol_divisor", 6000) or 6000),
            rate_includes_surcharges=False,
            region=_s(sample.get("region")),
            applicable_flight_scope=_s(app_flights) if app_flights else None,
        )

        slabs: list[CanonicalSlab] = []
        for _, slab_row in grp.iterrows():
            weight_min = _d(slab_row.get("weight_min"))
            rate_per_kg = _d(slab_row.get("rate_per_kg"))
            if weight_min is None or rate_per_kg is None:
                continue
            slabs.append(
                CanonicalSlab(
                    slab_label=str(slab_row.get("slab_label", "N")).strip(),
                    weight_min=weight_min,
                    weight_max=_d(slab_row.get("weight_max")),
                    rate_per_kg=rate_per_kg,
                    min_charge=_d(slab_row.get("min_charge")),
                )
            )

        surcharges: list[CanonicalSurcharge] = []

        sec_sur = _d(sample.get("sector_surcharge_amt"))
        if sec_sur is not None:
            surcharges.append(
                CanonicalSurcharge(
                    surcharge_type="SECTOR",
                    surcharge_per_kg=sec_sur,
                    surcharge_text=f"INR {sec_sur}/kg sector surcharge",
                )
            )

        com_sur = _d(sample.get("commodity_surcharge_amt"))
        if com_sur is not None:
            surcharges.append(
                CanonicalSurcharge(
                    surcharge_type="COMMODITY",
                    surcharge_per_kg=com_sur,
                    surcharge_text=f"INR {com_sur}/kg commodity surcharge",
                    applies_to_commodity=_s(app_commodity) if app_commodity else None,
                )
            )

        if slabs:
            sheet.cards.append(AssembledCard(card=card, slabs=slabs, surcharges=surcharges))

    return sheet