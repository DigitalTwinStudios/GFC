"""Paths and constants shared across the pipeline.

Every number here traces back to a specific clause in Chapter 120 (Ord. No.
2025-07-5372, 7-23-2025) or Act 279 — see docs/sources.md for the legal
citations and open questions behind each one.
"""
from pathlib import Path

import pandas as pd

# Resolved from this file's location, not the working directory, so
# `python src/main.py` behaves the same regardless of where it's invoked.
ROOT = Path(__file__).resolve().parent.parent.parent
RAW = ROOT / "data" / "raw"   # downloads, never edited (see docs/sources.md)
OUT = ROOT / "data" / "out"   # this pipeline's own outputs
WEB = ROOT / "web"            # public export for the portal viewer

CRS = "EPSG:26915"  # NAD83 / UTM zone 15N, meters — all analysis happens here
ACRE_M2 = 4046.8564
NAUTICAL_MILE_M = 1852.0

# Sec. 120-1(f)(4)(b): 300 ft for industrial land already zoned as of the
# ordinance's enactment; the full half-mile for anything rezoned after.
STATE_SETBACK_M = 91.44
HALF_MILE_M = 804.672
ORDINANCE_ENACTED = pd.Timestamp("2025-07-23")

DEFAULT_BUILDING_HEIGHT_M = 4.0  # single-story fallback where Microsoft has no height estimate
SLIVER_ACRES = 0.1               # overlay artifacts below this are geometry noise, not real land

# Sec. 120-1(f)(4)(c): 50 ft on each bank of any natural or navigable
# waterway, measured from the high-water mark. Flat requirement, not split
# by setback regime like the structures setback is.
WATERWAY_SETBACK_M = 15.24

# Sec. 120-1(e)(9)/(f)(17): a site within 5 nautical miles of an airport
# needs an FAA glare-hazard report and height review. Not an exclusion —
# it sets the within_5nm_airport flag. "Nautical" as recorded in the
# 2026-09-26 session; not yet re-checked against the adopted text.
AIRPORT_REVIEW_RADIUS_NM = 5

# Open question 9 (docs/sources.md): which FAA points count as an "airport"
# for that review. The adopted text only ever says "airport", which best
# matches the middle reading, but nothing is settled, so all three are
# computed as site attributes and none is picked here. Each reading gets
# dist_<col>_nm and within_5nm_<col> columns. "airport" keeps the original
# broad columns (dist_nearest_airport_nm / within_5nm_airport) unchanged.
#   type_codes: FAA TYPE_CODE values kept (AD = airport, HP = helipad,
#               UL = ultralight, SP = seaplane base); None = all of them
#   public_only: keep only PRIVATEUSE == 0
AIRPORT_READINGS = [
    {"key": "all_faa", "col": "airport", "type_codes": None, "public_only": False,
     "label": "All FAA landing facilities, helipads included"},
    {"key": "airports", "col": "airport_ad", "type_codes": ["AD"], "public_only": False,
     "label": "Airports, public or private (no helipads)"},
    {"key": "public", "col": "public_airport", "type_codes": ["AD"], "public_only": True,
     "label": "Public-use airports only"},
]

PARISH_MINIMUM_ACRES = 50   # Sec. 120-1(f)(1)
STATE_PERMIT_ACRES = 75     # Act 279 Sec. 1143
