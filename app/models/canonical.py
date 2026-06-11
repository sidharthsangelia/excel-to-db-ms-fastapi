"""
Canonical in-memory models.

The parsers (eds.py, indigo.py, air_india.py) each return a ParsedSheet
containing these dataclasses.  The loader writes them to Postgres.
Using dataclasses (not Pydantic) keeps serialisation overhead near zero
for 30 000+ rows.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional


# ── Rate card ──────────────────────────────────────────────────────────────

@dataclass
class CanonicalRateCard:
    origin: str
    destination: str
    vendor: str                         # EDS | INDIGO | AIR_INDIA
    cargo_type: str                     # GCR | LEAN | SCR | HEA | XPS | DGR | PRIME
    commodity: Optional[str] = None
    vol_divisor: int = 6000
    rate_includes_surcharges: bool = False
    region: Optional[str] = None

    # EDS-specific
    flight_no: Optional[str] = None
    airline: Optional[str] = None
    dep_time: Optional[str] = None
    arr_time: Optional[str] = None
    time_slab: Optional[str] = None
    consol_code: Optional[str] = None
    is_transit: bool = False
    ops_suspended: bool = False
    component_mismatch: bool = False

    # AI-specific
    sector: Optional[str] = None
    applicable_flight_scope: Optional[str] = None
    effective_date: Optional[str] = None
    remarks: Optional[str] = None


# ── Rate slab ──────────────────────────────────────────────────────────────

@dataclass
class CanonicalSlab:
    slab_label: str
    weight_min: Decimal
    weight_max: Optional[Decimal]
    rate_per_kg: Decimal
    min_charge: Optional[Decimal] = None
    # EDS audit columns
    rate_100kg: Optional[Decimal] = None
    flat_rate: Optional[Decimal] = None
    misc_charges: Optional[Decimal] = None
    airport_out: Optional[Decimal] = None
    airport_ret: Optional[Decimal] = None
    surcharge_comp: Optional[Decimal] = None


# ── Flight surcharge ───────────────────────────────────────────────────────

@dataclass
class CanonicalSurcharge:
    surcharge_type: str                 # FLIGHT_SPECIFIC | SECTOR | COMMODITY
    surcharge_per_kg: Decimal
    flight_no: Optional[str] = None
    surcharge_text: Optional[str] = None
    applies_to_commodity: Optional[str] = None


# ── Assembled card (card + its slabs + its surcharges) ────────────────────

@dataclass
class AssembledCard:
    card: CanonicalRateCard
    slabs: list[CanonicalSlab] = field(default_factory=list)
    surcharges: list[CanonicalSurcharge] = field(default_factory=list)


# ── Top-level output from each parser ─────────────────────────────────────

@dataclass
class ParsedSheet:
    vendor: str
    source_filename: str
    cards: list[AssembledCard] = field(default_factory=list)

    # Flight-surcharge-only rows (AI): keyed by (origin, dest, cargo_type, commodity or "")
    # These get attached to matching base cards during the load phase.
    pending_flight_surcharges: list[tuple[tuple[str, str, str, str], CanonicalSurcharge]] \
        = field(default_factory=list)