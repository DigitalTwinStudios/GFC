"""Industrial zoning gate, structures setback, and eligible-land assembly.

Sec. 120-1(f)(4)(b): solar power plants must be sited on industrial-zoned
property (I-1/I-2). Land already zoned industrial as of the ordinance's
enactment (7/23/2025) is exempt from the local half-mile setback and owes
only the state's 300-ft setback instead; land zoned industrial afterward
owes the full half-mile.
"""
from dataclasses import dataclass

import geopandas as gpd
import pandas as pd

from . import config

PRE_ORDINANCE_REGIME = "pre-ordinance industrial (300 ft state setback)"
POST_ORDINANCE_REGIME = "post-ordinance industrial (half-mile local setback)"


def load_zoning() -> gpd.GeoDataFrame:
    return gpd.read_file(config.RAW / "Zoning.geojson").to_crs(config.CRS)


@dataclass
class IndustrialSplit:
    """Industrial-zoned (I-1/I-2) parcels, split by whether their zoning
    predates the ordinance's enactment — each half owes a different setback."""
    all: gpd.GeoDataFrame
    pre: gpd.GeoDataFrame
    post: gpd.GeoDataFrame


def split_industrial_by_ordinance_date(zoning: gpd.GeoDataFrame) -> IndustrialSplit:
    industrial = zoning[zoning["Zone"].isin(["I-1", "I-2"])].copy()
    industrial["ordin_dt"] = pd.to_datetime(industrial["Ordin_Date"], format="%m/%d/%y", errors="coerce")
    # A missing or unreadable date fits neither regime below, so the parcel
    # would count as industrial yet contribute no eligible land: a silent
    # exclusion the ordinance doesn't call for. Which setback such a parcel
    # owes is a legal call, so stop instead of picking one.
    undated = industrial[industrial["ordin_dt"].isna()]
    if not undated.empty:
        raise ValueError(
            f"{len(undated)} industrial-zoned parcel(s) have no readable Ordin_Date "
            f"(values: {sorted(set(undated['Ordin_Date'].astype(str)))}), so their setback "
            "regime can't be decided. Log it in docs/sources.md and ask before assigning one."
        )
    pre = industrial[industrial["ordin_dt"] <= config.ORDINANCE_ENACTED]
    post = industrial[industrial["ordin_dt"] > config.ORDINANCE_ENACTED]
    return IndustrialSplit(all=industrial, pre=pre, post=post)


def _eligible_for_regime(
    zone_rows: gpd.GeoDataFrame, buffer_m: float, study: gpd.GeoDataFrame, buildings: gpd.GeoDataFrame
) -> gpd.GeoDataFrame:
    """Industrial-zoned land in one setback regime, minus the structures setback.

    A first attempt buffered the union of all ~37k parish buildings by half
    a mile in one shot — GEOS had to resolve one enormous, topologically
    messy merged shape and the machine thrashed on it for 50+ minutes
    without finishing. Two fixes: (1) only buildings within buffer_m of
    THIS regime's own parcels can possibly affect its setback, so filter
    down first (cuts 37k to a few hundred/thousand); (2) buffer each simple
    original footprint individually (vectorized, GEOS handles many small
    buffers far faster than one huge one) and union the results afterward,
    rather than unioning first and buffering that. Keep shapely's default
    buffer resolution too: a resolution=4 approximation was tried for extra
    speed and undershot the true distance by up to 4.3% (~35m at the
    half-mile); the default resolution stays within ~0.3%.
    """
    if zone_rows.empty:
        return gpd.GeoDataFrame(geometry=[], crs=config.CRS)

    zone_union = zone_rows.union_all()
    zone_in_study = study.overlay(gpd.GeoDataFrame(geometry=[zone_union], crs=config.CRS), how="intersection")

    nearby = buildings[buildings.intersects(zone_union.buffer(buffer_m))]
    if nearby.empty:
        return zone_in_study

    setback_geom = nearby.buffer(buffer_m).union_all()
    return zone_in_study.overlay(gpd.GeoDataFrame(geometry=[setback_geom], crs=config.CRS), how="difference")


def build_eligible_land(
    industrial: IndustrialSplit, study: gpd.GeoDataFrame, buildings: gpd.GeoDataFrame
) -> gpd.GeoDataFrame:
    """Industrial-zoned, unincorporated land minus each regime's structures setback."""
    pre = _eligible_for_regime(industrial.pre, config.STATE_SETBACK_M, study, buildings)
    pre["setback_regime"] = PRE_ORDINANCE_REGIME
    post = _eligible_for_regime(industrial.post, config.HALF_MILE_M, study, buildings)
    post["setback_regime"] = POST_ORDINANCE_REGIME
    return gpd.GeoDataFrame(pd.concat([pre, post], ignore_index=True), crs=config.CRS)


def exclude_airport_parcel(
    eligible: gpd.GeoDataFrame, zoning: gpd.GeoDataFrame, airports: gpd.GeoDataFrame, ident: str = "ARA"
) -> tuple[gpd.GeoDataFrame, float]:
    """Subtract the zoning parcel containing the named airport's reference point.

    Chapter 120 doesn't ban siting on airport land by rule — Sec.
    120-1(e)(9)/(f)(17) call for an FAA glare/height review within 5nm, not
    an exclusion — but an active runway obviously can't host a candidate
    solar site regardless of what the zoning says. This is a practical
    screening judgment beyond the ordinance's literal text (see
    docs/sources.md); it's separate from (and doesn't replace) the
    non-exclusionary airport-distance flag applied to every site later.

    Returns (possibly-unchanged eligible land, acres excluded).
    """
    point_rows = airports[airports["IDENT"] == ident]
    if point_rows.empty:
        return eligible, 0.0

    parcel = zoning[zoning.contains(point_rows.geometry.iloc[0])]
    if parcel.empty:
        return eligible, 0.0

    excluded_acres = parcel.area.sum() / config.ACRE_M2
    return eligible.overlay(parcel[["geometry"]], how="difference"), excluded_acres


def exclude_waterway_setback(
    eligible: gpd.GeoDataFrame, waterways: gpd.GeoDataFrame
) -> tuple[gpd.GeoDataFrame, float]:
    """Subtract the Sec. 120-1(f)(4)(c) 50-ft waterway setback from eligible land.

    Flat 50 ft on both banks, regardless of setback regime — this clause
    isn't keyed to the pre-/post-ordinance industrial split the structures
    setback is. Same nearby-filter-then-buffer approach as the structures
    setback in _eligible_for_regime, for the same reason: buffering every
    waterway in the parish before checking which ones are even close to
    eligible land is the kind of thing that thrashed for 50+ minutes before.

    Returns (eligible land minus the waterway setback, acres excluded).
    """
    if eligible.empty or waterways.empty:
        return eligible, 0.0

    eligible_union = eligible.union_all()
    nearby = waterways[waterways.intersects(eligible_union.buffer(config.WATERWAY_SETBACK_M))]
    if nearby.empty:
        return eligible, 0.0

    before_m2 = eligible.area.sum()
    setback_geom = nearby.buffer(config.WATERWAY_SETBACK_M).union_all()
    after = eligible.overlay(gpd.GeoDataFrame(geometry=[setback_geom], crs=config.CRS), how="difference")
    excluded_acres = (before_m2 - after.area.sum()) / config.ACRE_M2
    return after, excluded_acres
