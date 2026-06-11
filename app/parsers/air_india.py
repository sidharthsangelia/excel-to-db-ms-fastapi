"""
Air India parser.

Two row types:
  BASE rows     → applicable_flight is empty OR no surcharge_per_kg
                  → RateCard + N RateSlabs
  SURCHARGE rows → applicable_flight set AND surcharge_per_kg set
                  → stored in pending_flight_surcharges, attached to
                    the matching base card by the loader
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
    return s if s and s.lower() not in ("nan", "none", "nat", "") else None


def parse_air_india(csv_bytes: bytes, source_filename: str) -> ParsedSheet:
    df = pd.read_csv(io.BytesIO(csv_bytes))
    df.columns = [c.strip() for c in df.columns]

    # Normalise NaN → empty string for groupby stability
    for col in ["commodity", "applicable_flight"]:
        if col in df.columns:
            df[col] = df[col].fillna("")

    df = df.dropna(subset=["origin", "destination", "cargo_type", "rate_per_kg"])

    GROUP_KEYS = ["origin", "destination", "cargo_type", "commodity", "applicable_flight"]
    sheet = ParsedSheet(vendor="AIR_INDIA", source_filename=source_filename)

    for keys, grp in df.groupby(GROUP_KEYS):
        origin, destination, cargo_type, commodity, app_flight = keys

        origin      = str(origin).strip().upper()
        destination = str(destination).strip().upper()
        if len(origin) != 3 or len(destination) != 3:
            continue

        cargo_type = str(cargo_type).strip().upper()
        if cargo_type not in _VALID_CARGO:
            cargo_type = "GCR"

        commodity_clean  = _s(commodity)  if commodity  else None
        app_flight_clean = _s(app_flight) if app_flight else None

        sample       = grp.iloc[0]
        has_surcharge = _d(sample.get("surcharge_per_kg")) is not None

        # ── Surcharge-only row ────────────────────────────────────────────
        if app_flight_clean is not None and has_surcharge:
            surcharge_val = _d(sample["surcharge_per_kg"])
            if surcharge_val is not None:
                lookup_key = (origin, destination, cargo_type, commodity_clean or "")
                sheet.pending_flight_surcharges.append((
                    lookup_key,
                    CanonicalSurcharge(
                        surcharge_type="FLIGHT_SPECIFIC",
                        surcharge_per_kg=surcharge_val,
                        flight_no=app_flight_clean,
                        surcharge_text=_s(sample.get("surcharge_text")),
                    ),
                ))
            continue

        # ── Base card ─────────────────────────────────────────────────────
        card = CanonicalRateCard(
            origin=origin,
            destination=destination,
            vendor="AIR_INDIA",
            cargo_type=cargo_type,
            commodity=commodity_clean,
            vol_divisor=int(sample.get("vol_divisor") or 6000),
            rate_includes_surcharges=False,
            region=_s(sample.get("region")),
            sector=_s(sample.get("sector")),
            applicable_flight_scope=app_flight_clean,
            # Keep as plain string — loader's _parse_date() converts to date object
            effective_date=_s(sample.get("effective_date")),
            remarks=_s(sample.get("remarks")),
        )

        slabs: list[CanonicalSlab] = []
        for _, slab_row in grp.iterrows():
            weight_min  = _d(slab_row.get("weight_min"))
            rate_per_kg = _d(slab_row.get("rate_per_kg"))
            if weight_min is None or rate_per_kg is None:
                continue
            slabs.append(CanonicalSlab(
                slab_label=str(slab_row.get("slab_label", "N")).strip(),
                weight_min=weight_min,
                weight_max=_d(slab_row.get("weight_max")),
                rate_per_kg=rate_per_kg,
                min_charge=_d(slab_row.get("min_charge")),
            ))

        if slabs:
            sheet.cards.append(AssembledCard(card=card, slabs=slabs))

    return sheet