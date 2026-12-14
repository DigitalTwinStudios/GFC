"""Parish boundary, municipal limits, and the unincorporated study area.

Chapter 120 is a parish ordinance; it has no textual carve-out for
incorporated municipalities, but parish ordinances generally don't reach
home-rule cities absent language extending them there — see open question
8 in docs/sources.md. The study area (parish minus municipal limits) rests
on that inference, not on anything the ordinance itself says.
"""
import geopandas as gpd

from . import config


PARISH_BOUNDARY = config.OUT / "iberia_parish_boundary.gpkg"
IBERIA_GEOID = "22045"  # state 22 (Louisiana) + county 045 (Iberia Parish)


def load_parish() -> gpd.GeoDataFrame:
    """The single-row parish boundary, extracted from Census TIGER counties.

    The extract in data/out/ is committed, so a normal run just reads it. If
    data/out/ has been cleared it is rebuilt from the raw TIGER download (no
    network), so the file is an ordinary derived output and not a one-time
    bootstrap the pipeline can't recreate.
    """
    if not PARISH_BOUNDARY.exists():
        parishes = gpd.read_file(config.RAW / "tl_2025_us_county" / "tl_2025_us_county.shp")
        iberia = parishes[parishes["GEOID"] == IBERIA_GEOID].to_crs(config.CRS)
        config.OUT.mkdir(parents=True, exist_ok=True)
        iberia.to_file(PARISH_BOUNDARY, driver="GPKG")
    return gpd.read_file(PARISH_BOUNDARY)


def build_municipal_limits(iberia: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Incorporated places clipped to the parish boundary.

    Places that merely touch the parish (Youngsville, Cade — both sit
    entirely in neighboring parishes) or straddle it (Delcambre is 67%
    outside) previously kept their full unclipped geometry, which drew red
    outlines outside the parish in QGIS/the portal. Clipping to the actual
    overlap fixes it at the source for every downstream consumer.
    """
    places = gpd.read_file(config.RAW / "tl_2025_22_place" / "tl_2025_22_place.shp").to_crs(config.CRS)
    touching = places[places.intersects(iberia.union_all())]
    munis = gpd.overlay(touching, iberia[["geometry"]], how="intersection")
    munis = munis[munis.area > config.ACRE_M2 * 0.1].reset_index(drop=True)  # drop boundary-touch slivers
    return munis


def build_study_area(iberia: gpd.GeoDataFrame, munis: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Unincorporated parish land — parish boundary minus municipal limits.

    Geometry only: the parish's TIGER county attributes (STATEFP, GEOID, ...)
    would otherwise ride along through every overlay into eligible land and
    then onto each site, as 18 columns with the same value on every row.
    """
    return iberia[["geometry"]].overlay(munis[["geometry"]], how="difference")
