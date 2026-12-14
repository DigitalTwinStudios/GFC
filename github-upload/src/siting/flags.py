"""Non-exclusionary constraint flags — attributes on each site, not exclusions.

The distinction matters: only the industrial-zoning gate, the structures
setback, and the airport-parcel exclusion (zoning.py) remove land from
candidacy, because those are what the ordinance/practicality actually
require. Everything here stays a percentage or distance a human can filter
on, per the original project brief's design philosophy.
"""
import geopandas as gpd

from . import config


def load_fema_sfha() -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """FEMA NFHL flood hazard polygons: (all zones, SFHA-only zones A/AE/VE)."""
    fema = gpd.read_file(config.RAW / "iberiaparishfemaflood" / "S_FLD_HAZ_AR.shp").to_crs(config.CRS)
    return fema, fema[fema["SFHA_TF"] == "T"]


def load_nwi_wetlands(iberia: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """NWI wetlands clipped to the parish.

    The raw file was built with an intersects() filter, same bug as the old municipal-limits extract — it
    keeps whole polygons for any wetland that merely touches the parish, so
    wetlands bled outside the parish boundary on the map. Clip to the
    actual overlap, same fix as municipal limits.
    """
    raw = gpd.read_file(config.RAW / "nwi_iberia.gpkg").to_crs(config.CRS)
    nwi = gpd.overlay(raw, iberia[["geometry"]], how="intersection")
    nwi.to_file(config.OUT / "nwi_wetlands.gpkg", driver="GPKG")
    return nwi


def add_pct_overlap_flags(sites: gpd.GeoDataFrame, sfha: gpd.GeoDataFrame, nwi: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Percent of each site's area overlapping FEMA SFHA and NWI wetlands."""
    for col, layer in [("pct_fema_sfha", sfha), ("pct_nwi_wetlands", nwi)]:
        mask_geom = layer.union_all()
        sites[col] = (sites.intersection(mask_geom).area / sites.area * 100).round(1)
    return sites


def airport_points(airports: gpd.GeoDataFrame, reading: dict) -> gpd.GeoDataFrame:
    """The FAA points that count as an airport under one reading (config.AIRPORT_READINGS)."""
    keep = airports
    if reading["type_codes"] is not None:
        keep = keep[keep["TYPE_CODE"].isin(reading["type_codes"])]
    if reading["public_only"]:
        keep = keep[keep["PRIVATEUSE"] == 0]
    return keep


def add_airport_distance_flag(sites: gpd.GeoDataFrame, airports: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Distance in nautical miles to the nearest airport, plus the 5 nm review
    flag, under each reading of "FAA-regulated airport" in config.AIRPORT_READINGS
    (open question 9 in docs/sources.md). The broad reading keeps the original
    column names: dist_nearest_airport_nm / within_5nm_airport. All three stay
    attributes; none is applied as an exclusion or picked as the answer."""
    for reading in config.AIRPORT_READINGS:
        points = airport_points(airports, reading)
        dist = f"dist_nearest_{reading['col']}_nm"
        sites[dist] = (sites.distance(points.union_all()) / config.NAUTICAL_MILE_M).round(2)
        sites[f"within_5nm_{reading['col']}"] = sites[dist] <= config.AIRPORT_REVIEW_RADIUS_NM
    return sites
