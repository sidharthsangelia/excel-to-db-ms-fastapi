"""
EDS parser.

Each CSV row = one route × one flight → one RateCard + one RateSlab.
net_rate_per_kg is all-in (surcharges baked in).
"""
from __future__ import annotations

import io
from decimal import Decimal, InvalidOperation

import pandas as pd

from app.models.canonical import (
    AssembledCard,
    CanonicalRateCard,
    CanonicalSlab,
    ParsedSheet,
)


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
    return s if s and s.lower() not in ("nan", "none", "nat", "") else None


def _b(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    return str(val).strip().lower() in ("true", "1", "yes")


def parse_eds(csv_bytes: bytes, source_filename: str) -> ParsedSheet:
    df = pd.read_csv(io.BytesIO(csv_bytes))
    df.columns = [c.strip() for c in df.columns]
    df = df.dropna(subset=["origin", "destination", "net_rate_per_kg"])

    sheet = ParsedSheet(vendor="EDS", source_filename=source_filename)

    for _, row in df.iterrows():
        origin      = str(row["origin"]).strip().upper()
        destination = str(row["destination"]).strip().upper()

        if len(origin) != 3 or len(destination) != 3:
            continue

        net_rate = _d(row["net_rate_per_kg"])
        if net_rate is None or net_rate < 0:
            continue

        card = CanonicalRateCard(
            origin=origin,
            destination=destination,
            vendor="EDS",
            cargo_type="GCR",          # EDS is always GCR
            vol_divisor=6000,
            rate_includes_surcharges=True,
            flight_no=_s(row.get("flight_no")),
            airline=_s(row.get("airline")),
            dep_time=_s(row.get("dep_time")),
            arr_time=_s(row.get("arr_time")),
            time_slab=_s(row.get("time_slab")),
            consol_code=_s(row.get("consol_code")),
            is_transit=_b(row.get("is_transit", False)),
            ops_suspended=_b(row.get("ops_suspended", False)),
            component_mismatch=_b(row.get("component_mismatch", False)),
        )

        slab = CanonicalSlab(
            slab_label="N",
            weight_min=Decimal("100"),
            weight_max=None,
            rate_per_kg=net_rate,
            min_charge=None,
            rate_100kg=_d(row.get("rate_100kg")),
            flat_rate=_d(row.get("flat_rate")),
            misc_charges=_d(row.get("misc_charges")),
            airport_out=_d(row.get("airport_out")),
            airport_ret=_d(row.get("airport_ret")),
            surcharge_comp=_d(row.get("surcharge")),
        )

        sheet.cards.append(AssembledCard(card=card, slabs=[slab]))

    return sheet