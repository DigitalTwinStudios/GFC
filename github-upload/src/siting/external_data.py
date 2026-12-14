"""Live external data fetches, each cached to data/out/ after the first run.

Each is read directly from the adopted ordinance text, not assumed:
- Buildings: Sec. 120-1(f)(4)(b) sets the setback from "residential property
  lines, places of worship, or occupied structures" — not zoning districts.
  Parcels don't say what's built on them and no places-of-worship layer
  exists, so Microsoft's building footprints stand in for the broadest
  category ("occupied structures").
- Airports: Sec. 120-1(e)(9)/(f)(17) require an FAA glare/height review
  within 5 nautical miles of any FAA-regulated airport, naming Acadiana
  Regional (ARA) and Le Maire Meml as examples but not limiting the trigger
  to just those two.
- Waterways: Sec. 120-1(f)(4)(c) requires a 50-ft setback from "any natural
  or navigable waterway." Pulls NHD FTYPE 460 (StreamRiver) *and* 336
  (CanalDitch) from both the Flowline layer (lines) and the Area layer
  (polygons — the mapped water surface of rivers/canals wide enough to have
  one). Canals were tried excluded at first on the assumption most are
  agricultural drainage, but candidate sites turned up sitting directly on
  top of the canals/turning basins around New Iberia's port — clearly
  navigable, not farm ditches — so CanalDitch is now included too; see
  docs/sources.md. The synthetic "artificial path" centerlines NHD draws
  through a wide waterway instead of mapping it as a line (FTYPE=558) are
  still excluded, since the same waterway's actual water surface is already
  captured via the Area layer — including 558 as well would just double up
  the same feature.
"""
import gzip
import hashlib
import io
import json
import os
import urllib.request
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import shape

from . import config

# 4 L9 quadkey tiles covering the parish (~21MB total) instead of the
# ~600MB statewide legacy file — every transformation still happens in
# code, nothing hand-edited.
BUILDING_TILES = [
    "https://bfppub.z5.web.core.windows.net/2026-08-13/global-buildings.geojsonl/RegionName=UnitedStates/quadkey=023131123/part-00056-110f5303-ff85-4c71-a2bf-c6070024fec8.c000.csv.gz",
    "https://bfppub.z5.web.core.windows.net/2026-08-13/global-buildings.geojsonl/RegionName=UnitedStates/quadkey=023131132/part-00159-110f5303-ff85-4c71-a2bf-c6070024fec8.c000.csv.gz",
    "https://bfppub.z5.web.core.windows.net/2026-08-13/global-buildings.geojsonl/RegionName=UnitedStates/quadkey=023131301/part-00018-110f5303-ff85-4c71-a2bf-c6070024fec8.c000.csv.gz",
    "https://bfppub.z5.web.core.windows.net/2026-08-13/global-buildings.geojsonl/RegionName=UnitedStates/quadkey=023131310/part-00081-110f5303-ff85-4c71-a2bf-c6070024fec8.c000.csv.gz",
]

AIRPORTS_URL = (
    "https://services6.arcgis.com/ssFJjBXIUyZDrSYZ/arcgis/rest/services/"
    "US_Airport/FeatureServer/0/query?where=STATE%3D%27LA%27&outFields=*"
    "&geometry=-92.3,29.2,-90.9,30.3&geometryType=esriGeometryEnvelope"
    "&inSR=4326&spatialRel=esriSpatialRelIntersects&f=geojson"
)

# Named by example in Sec. 120-1(f)(17)(c) as notice recipients
NAMED_AIRPORTS = {"ARA": "Acadiana Regional", "2R1": "Le Maire Meml"}

# USGS National Map hydro service. Layer 6 = "Flowline - Large Scale" (lines);
# layer 9 = "Area - Large Scale" (polygons — the mapped water surface of
# wider rivers/canals). Both filtered to FTYPE IN (460, 336) — StreamRiver
# and CanalDitch. Bbox is the parish's own extent, not a wider search radius
# like AIRPORTS_URL — this setback only cares about waterways actually in
# (or right at the edge of) the parish.
WATERWAYS_BASE = "https://hydro.nationalmap.gov/arcgis/rest/services/nhd/MapServer"
WATERWAYS_BBOX = "-92.05,29.35,-91.2,30.13"
WATERWAYS_LAYERS = [6, 9]  # Flowline, Area
WATERWAYS_FTYPES = [460, 336]  # StreamRiver, CanalDitch
WATERWAYS_PAGE_SIZE = 2000  # service's MaxRecordCount

# Iberia Parish Assessor's parcels, served from the parish's own ArcGIS
# Server (maps.iberiagov.net — verified as the parish's in docs/sources.md).
# Only the two parcel-ID fields are requested: the layer also carries owner
# names/addresses, sale prices and deed numbers, which this project never
# fetches. No reuse license is stated, so the cache stays out of git
# (.gitignore) until the parish answers.
PARCELS_URL = (
    "https://maps.iberiagov.net/server/rest/services/Parcels/"
    "Parcels_May_2024/MapServer/0/query"
)
PARCEL_FIELDS = ["ASSNUM", "ParcelNumb"]
PARCELS_PAGE_SIZE = 2000  # service's MaxRecordCount


# --- Cache state -----------------------------------------------------------
# A cache file is absent, current, or stale (fetched with a different request
# than the code now makes). Each fetch records a fingerprint of its request
# next to the cache (<name>.source.json), so "stale" is detectable rather than
# looking the same as "current". A stale cache stops the run instead of
# re-fetching by itself: every download needs approval first.
# Caches written before fingerprints existed have none, so their request can't
# be checked; they are used as-is and the run says so.

def _fingerprint(*request_parts) -> str:
    return hashlib.sha256(json.dumps(request_parts, sort_keys=True).encode()).hexdigest()[:16]


def _sidecar(cache: Path) -> Path:
    return cache.with_name(cache.stem + ".source.json")


def _read_cache(cache: Path, fingerprint: str) -> gpd.GeoDataFrame | None:
    """The cached layer, or None if it has to be fetched."""
    if not cache.exists():
        return None
    sidecar = _sidecar(cache)
    if not sidecar.exists():
        print(f"Note: {cache.name} predates request fingerprints; can't confirm it matches the current request.")
    elif json.loads(sidecar.read_text())["fingerprint"] != fingerprint:
        raise RuntimeError(
            f"{cache.name} was fetched with a different request than external_data.py now makes "
            "(URL, bbox, fields or feature types changed). Get approval for the re-download, "
            f"then delete {cache} and {sidecar.name} and rerun."
        )
    return gpd.read_file(cache).to_crs(config.CRS)


def _write_cache(layer: gpd.GeoDataFrame, cache: Path, fingerprint: str) -> None:
    """Write to a temporary name and rename, so an interrupted run never leaves
    a half-written file that the next run would take for a complete cache."""
    tmp = cache.with_name(cache.stem + ".partial.gpkg")
    tmp.unlink(missing_ok=True)
    layer.to_file(tmp, driver="GPKG")
    os.replace(tmp, cache)
    _sidecar(cache).write_text(json.dumps({"fingerprint": fingerprint}) + "\n")



def fetch_buildings(iberia: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Building footprints in the parish, with a height column (meters).

    Every building is presumed occupied for screening purposes. ~0.7% have
    no Microsoft height estimate (sentinel: -1 or missing) and get a
    single-story fallback instead.
    """
    cache = config.OUT / "building_footprints_iberia.gpkg"
    fingerprint = _fingerprint(BUILDING_TILES)
    cached = _read_cache(cache, fingerprint)
    if cached is not None:
        return cached

    iberia_wgs84 = iberia.to_crs("EPSG:4326").union_all()
    geoms, heights = [], []
    for url in BUILDING_TILES:
        with urllib.request.urlopen(url) as resp:
            raw = gzip.decompress(resp.read())
        for line in raw.decode("utf-8").splitlines():
            if not line.strip():
                continue
            feat = json.loads(line)
            geom = shape(feat["geometry"])
            if geom.intersects(iberia_wgs84):
                geoms.append(geom)
                h = feat["properties"].get("height")
                heights.append(h if h and h > 0 else config.DEFAULT_BUILDING_HEIGHT_M)

    buildings = gpd.GeoDataFrame({"height": heights, "geometry": geoms}, crs="EPSG:4326").to_crs(config.CRS)
    _write_cache(buildings, cache, fingerprint)
    return buildings


def fetch_airports() -> gpd.GeoDataFrame:
    """FAA airports/airstrips/helipads near the parish (point geometries)."""
    cache = config.OUT / "airports_iberia.gpkg"
    fingerprint = _fingerprint(AIRPORTS_URL)
    cached = _read_cache(cache, fingerprint)
    if cached is not None:
        return cached

    with urllib.request.urlopen(AIRPORTS_URL) as resp:
        airports = gpd.read_file(io.BytesIO(resp.read())).to_crs(config.CRS)
    _write_cache(airports, cache, fingerprint)
    return airports


def _fetch_nhd_layer(layer: int, ftype: int) -> list[dict]:
    """Page through one NHD layer's query results for a single FTYPE.

    One FTYPE per request, not a `WHERE FTYPE IN (...)` — the Area layer's
    query endpoint 500s on a multi-value IN clause even though each value
    works fine alone (an ArcGIS service quirk, not a data issue: querying
    FTYPE=336 on layer 9 by itself returns results normally).
    """
    features, offset = [], 0
    while True:
        url = (
            f"{WATERWAYS_BASE}/{layer}/query?geometry={WATERWAYS_BBOX}"
            "&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects"
            f"&where=FTYPE%3D{ftype}&outFields=*&f=geojson"
            f"&resultOffset={offset}&resultRecordCount={WATERWAYS_PAGE_SIZE}"
        )
        with urllib.request.urlopen(url) as resp:
            page = json.load(resp)
        batch = page.get("features", [])
        features.extend(batch)
        if len(batch) < WATERWAYS_PAGE_SIZE:
            return features
        offset += WATERWAYS_PAGE_SIZE


def fetch_waterways(iberia: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Natural/navigable waterways in the parish: NHD Flowline (lines) plus
    Area (polygons — wide rivers'/canals' mapped water surface), both
    filtered to StreamRiver + CanalDitch.

    Each (layer, FTYPE) pair pages through resultOffset until a short page
    signals the end — same idea as the multi-tile building fetch above,
    just paginated instead of tiled.
    """
    cache = config.OUT / "waterways_iberia.gpkg"
    fingerprint = _fingerprint(WATERWAYS_BASE, WATERWAYS_BBOX, WATERWAYS_LAYERS, WATERWAYS_FTYPES)
    cached = _read_cache(cache, fingerprint)
    if cached is not None:
        return cached

    features = [
        f
        for layer in WATERWAYS_LAYERS
        for ftype in WATERWAYS_FTYPES
        for f in _fetch_nhd_layer(layer, ftype)
    ]
    geoms = [shape(f["geometry"]) for f in features if f.get("geometry")]
    waterways = gpd.GeoDataFrame(geometry=geoms, crs="EPSG:4326").to_crs(config.CRS)
    waterways = waterways[waterways.intersects(iberia.union_all())]
    _write_cache(waterways, cache, fingerprint)
    return waterways


def fetch_parcels() -> gpd.GeoDataFrame:
    """Assessor parcel polygons (May 2024), parcel IDs only.

    Requested as Esri JSON in the layer's native EPSG:26915 so geometry
    never round-trips through lat/lon, paged by OBJECTID until a short page.
    """
    cache = config.OUT / "parcels_iberia.gpkg"
    fingerprint = _fingerprint(PARCELS_URL, PARCEL_FIELDS)
    cached = _read_cache(cache, fingerprint)
    if cached is not None:
        return cached

    pages, offset = [], 0
    while True:
        url = (
            f"{PARCELS_URL}?where=1%3D1&outFields={','.join(PARCEL_FIELDS)}"
            "&returnGeometry=true&outSR=26915&orderByFields=OBJECTID"
            f"&resultOffset={offset}&resultRecordCount={PARCELS_PAGE_SIZE}&f=json"
        )
        with urllib.request.urlopen(url) as resp:
            body = json.load(resp)
        # GDAL's ESRIJSON driver tries to follow this flag to the next page
        # itself (and fails, having no URL) — paging is handled here instead.
        body.pop("exceededTransferLimit", None)
        page = gpd.read_file(io.BytesIO(json.dumps(body).encode()))
        pages.append(page)
        if len(page) < PARCELS_PAGE_SIZE:
            break
        offset += PARCELS_PAGE_SIZE

    parcels = gpd.GeoDataFrame(pd.concat(pages, ignore_index=True), crs=pages[0].crs).to_crs(config.CRS)
    parcels = parcels[PARCEL_FIELDS + ["geometry"]]
    _write_cache(parcels, cache, fingerprint)
    return parcels
