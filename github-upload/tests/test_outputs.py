"""Checks the pipeline's outputs against Chapter 120 (Ord. No. 2025-07-5372).

These read the files src/main.py writes, so run `python src/main.py` first.
A failure means either the pipeline broke or an output is stale.
"""
import json
import re
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
import rasterio

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "out"
CRS = "EPSG:26915"
ACRE_M2 = 4046.8564
STATE_SETBACK_M = 91.44
HALF_MILE_M = 804.672
WATERWAY_SETBACK_M = 15.24
ORDINANCE_ENACTED = pd.Timestamp("2025-07-23")

# Buffers are polygons approximating circles, so their edges cut slightly
# inside the true distance — measured at <=0.3% of r at shapely's default
# resolution across a 2,000-building sample.
def setback_tolerance(radius_m):
    return radius_m * 0.003 + 0.5

# Overlay results can differ from their inputs by floating-point slivers.
AREA_TOLERANCE_M2 = 0.01 * ACRE_M2

PRE_REGIME = "pre-ordinance industrial (300 ft state setback)"
POST_REGIME = "post-ordinance industrial (half-mile local setback)"

WEB_LAYERS = [
    "sites_public.geojson",
    "study_area_public.geojson",
    "municipal_limits_public.geojson",
    "industrial_zoning_public.geojson",
    "fema_flood_zones_public.geojson",
    "nwi_wetlands_public.geojson",
    "parish_boundary_public.geojson",
]


@pytest.fixture(scope="module")
def sites():
    return gpd.read_file(OUT / "sites.gpkg")


@pytest.fixture(scope="module")
def study():
    return gpd.read_file(OUT / "study_area.gpkg")


@pytest.fixture(scope="module")
def munis():
    return gpd.read_file(OUT / "municipal_limits.gpkg")


@pytest.fixture(scope="module")
def nwi():
    return gpd.read_file(OUT / "nwi_wetlands.gpkg")


@pytest.fixture(scope="module")
def parish():
    return gpd.read_file(OUT / "iberia_parish_boundary.gpkg")


@pytest.fixture(scope="module")
def buildings():
    return gpd.read_file(OUT / "building_footprints_iberia.gpkg").to_crs(CRS)


@pytest.fixture(scope="module")
def industrial():
    zoning = gpd.read_file(RAW / "Zoning.geojson").to_crs(CRS)
    ind = zoning[zoning["Zone"].isin(["I-1", "I-2"])].copy()
    ind["ordin_dt"] = pd.to_datetime(ind["Ordin_Date"], format="%m/%d/%y", errors="coerce")
    return ind


@pytest.fixture(scope="module")
def airports():
    return gpd.read_file(OUT / "airports_iberia.gpkg").to_crs(CRS)


@pytest.fixture(scope="module")
def parcels():
    return gpd.read_file(OUT / "parcels_iberia.gpkg").to_crs(CRS)


@pytest.fixture(scope="module")
def waterways():
    return gpd.read_file(OUT / "waterways_iberia.gpkg").to_crs(CRS)


# --- Outputs exist and use the right coordinate systems ---

@pytest.mark.parametrize("name", [
    "sites.gpkg", "study_area.gpkg", "municipal_limits.gpkg", "nwi_wetlands.gpkg",
    "building_footprints_iberia.gpkg", "airports_iberia.gpkg", "waterways_iberia.gpkg",
    "parcels_iberia.gpkg",
    "MP2023_Lower_FWOA_U00_42_42_CLARA_10.0_aep_depths50_ft_iberia.tif",
])
def test_pipeline_output_exists(name):
    assert (OUT / name).exists()


@pytest.mark.parametrize("name", ["sites.gpkg", "study_area.gpkg", "municipal_limits.gpkg", "nwi_wetlands.gpkg"])
def test_analysis_outputs_use_utm_meters(name):
    assert gpd.read_file(OUT / name).crs.to_string() == CRS


@pytest.mark.parametrize("name", WEB_LAYERS)
def test_web_layers_use_wgs84(name):
    assert gpd.read_file(ROOT / "web" / name).crs.to_epsg() == 4326


# --- Jurisdiction: parish rules cover unincorporated land only ---

def test_municipal_limits_stay_inside_parish(munis, parish):
    outside = munis.difference(parish.union_all()).area
    assert (outside < AREA_TOLERANCE_M2).all(), munis.loc[outside >= AREA_TOLERANCE_M2, "NAME"].tolist()


def test_nwi_wetlands_stay_inside_parish(nwi, parish):
    outside = nwi.difference(parish.union_all()).area
    assert (outside < AREA_TOLERANCE_M2).all()


def test_parish_boundary_has_no_municipal_holes(parish):
    """The portal's parish-boundary line layer must trace only the outer
    parish edge. study_area (parish minus munis) has each municipality
    punched out as an interior ring, so a line drawn from it duplicates the
    municipal-limits outline; parish_boundary_public.geojson must not."""
    web = gpd.read_file(ROOT / "web" / "parish_boundary_public.geojson").to_crs(CRS)
    interior_rings = sum(
        len(poly.interiors)
        for geom in web.geometry
        for poly in (geom.geoms if geom.geom_type == "MultiPolygon" else [geom])
    )
    assert interior_rings == 0
    assert web.union_all().symmetric_difference(parish.union_all()).area < AREA_TOLERANCE_M2


def test_study_area_excludes_municipalities(study, munis):
    overlap = study.union_all().intersection(munis.union_all()).area
    assert overlap < AREA_TOLERANCE_M2


def test_sites_inside_study_area(sites, study):
    outside = sites.difference(study.union_all()).area
    assert (outside < AREA_TOLERANCE_M2).all()


def test_sites_avoid_municipalities(sites, munis):
    overlap = sites.intersection(munis.union_all()).area
    assert (overlap < AREA_TOLERANCE_M2).all()


# --- Sec. 120-1(f)(4)(b): industrial zoning and structure setbacks ---

def test_sites_are_on_industrial_zoning(sites, industrial):
    outside = sites.difference(industrial.union_all()).area
    assert (outside < AREA_TOLERANCE_M2).all(), sites.loc[outside >= AREA_TOLERANCE_M2, "parcel_id"].tolist()


def test_setback_regime_values_are_known(sites):
    assert set(sites["setback_regime"]) <= {PRE_REGIME, POST_REGIME}


def test_industrial_split_is_by_ordinance_date(industrial):
    assert industrial["ordin_dt"].notna().all(), "unparseable Ordin_Date on an industrial parcel"


@pytest.mark.parametrize("regime,radius_m", [
    (PRE_REGIME, STATE_SETBACK_M),
    (POST_REGIME, HALF_MILE_M),
])
def test_sites_respect_structure_setback(sites, buildings, regime, radius_m):
    regime_sites = sites[sites["setback_regime"] == regime]
    if regime_sites.empty:
        pytest.skip(f"no sites in regime: {regime}")
    reach = regime_sites.buffer(radius_m - setback_tolerance(radius_m)).union_all()
    too_close = buildings[buildings.intersects(reach)]
    assert too_close.empty, f"{len(too_close)} buildings inside the {radius_m:.0f} m setback"


# --- Sec. 120-1(f)(4)(c): 50 ft waterway setback ---

def test_sites_respect_waterway_setback(sites, waterways):
    reach = sites.buffer(WATERWAY_SETBACK_M - setback_tolerance(WATERWAY_SETBACK_M)).union_all()
    too_close = waterways[waterways.intersects(reach)]
    assert too_close.empty, f"{len(too_close)} waterway segments inside the {WATERWAY_SETBACK_M:.0f} m setback"


# --- Sec. 120-1(f)(1) size minimum and Act 279 permit tiers ---

def test_acres_match_geometry(sites):
    assert ((sites.area / ACRE_M2 - sites["acres"]).abs() < 0.01).all()


def test_tier_matches_acres(sites):
    expected = pd.Series("below parish minimum", index=sites.index)
    expected[sites["acres"] >= 50] = "meets parish minimum"
    expected[sites["acres"] >= 75] = "parish minimum plus state permit"
    mismatched = sites[sites["tier"] != expected]
    assert mismatched.empty, mismatched[["parcel_id", "acres", "tier"]].to_string()


def test_no_sliver_sites(sites):
    assert (sites["acres"] >= 0.1).all()


def test_sites_are_single_polygons(sites):
    assert (sites.geom_type == "Polygon").all()


# --- Assessor parcel split ---

def test_parcel_cache_holds_ids_only(parcels):
    # Owner names/addresses, sale prices and deed numbers stay on the
    # parish's server — only the two ID fields are ever requested.
    assert set(parcels.columns) == {"ASSNUM", "ParcelNumb", "geometry"}


def test_sites_are_split_by_parcel(sites):
    assert (sites["site_split_method"] == "assessor_parcel").all()
    assert sites["parcel_id"].notna().all()


def test_sites_do_not_overlap(sites):
    left, right = sites.sindex.query(sites.geometry, predicate="intersects")
    pairs = [(i, j) for i, j in zip(left, right) if i < j]
    overlap = [sites.geometry[i].intersection(sites.geometry[j]).area for i, j in pairs]
    assert max(overlap, default=0) < AREA_TOLERANCE_M2


def test_sites_fall_inside_their_parcel(sites, parcels):
    by_id = parcels.make_valid().groupby(parcels["ASSNUM"]).agg(lambda g: g.union_all())
    on_parcel = sites[sites["parcel_id"] != "unparceled"]
    outside = [geom.difference(by_id[pid]).area for pid, geom in zip(on_parcel["parcel_id"], on_parcel.geometry)]
    assert max(outside) < AREA_TOLERANCE_M2


def test_unparceled_sites_avoid_parcels(sites, parcels):
    strips = sites[sites["parcel_id"] == "unparceled"]
    if strips.empty:
        pytest.skip("no unparceled eligible land this run")
    covered = strips.intersection(parcels.make_valid().union_all()).area
    assert (covered < AREA_TOLERANCE_M2).all()


def test_cluster_acres_sum_member_sites(sites):
    totals = sites.groupby("cluster_id")["acres"].sum()
    assert (sites["cluster_acres"] - sites["cluster_id"].map(totals)).abs().max() < 1e-6
    assert (sites["cluster_acres"] >= sites["acres"] - 1e-9).all()


def test_cluster_parcel_count_matches_members(sites):
    real = sites[sites["parcel_id"] != "unparceled"]
    counts = real.groupby("cluster_id")["parcel_id"].nunique()
    expected = sites["cluster_id"].map(counts).fillna(0)
    assert (sites["cluster_parcels"] == expected).all()


# --- Constraint flags are attributes, not exclusions ---

@pytest.mark.parametrize("col", ["pct_fema_sfha", "pct_nwi_wetlands"])
def test_flag_percentages_in_range(sites, col):
    assert sites[col].notna().all()
    assert sites[col].between(0, 100).all()


# --- Sec. 120-1(e)(9)/(f)(17): airport glare/height review flag ---

def test_named_airports_present(airports):
    # Sec. 120-1(f)(17)(c) names these two explicitly as notice recipients
    assert {"ARA", "2R1"} <= set(airports["IDENT"])


# Open question 9: three readings of "FAA-regulated airport", each its own
# columns. (column stem, FAA TYPE_CODEs kept or None for all, public-use only)
AIRPORT_READINGS = [
    ("airport", None, False),          # broad: every FAA point, helipads included
    ("airport_ad", ["AD"], False),     # airports, public or private, no helipads
    ("public_airport", ["AD"], True),  # public-use airports only
]


def _reading_points(airports, type_codes, public_only):
    keep = airports if type_codes is None else airports[airports["TYPE_CODE"].isin(type_codes)]
    return keep[keep["PRIVATEUSE"] == 0] if public_only else keep


@pytest.mark.parametrize("col,type_codes,public_only", AIRPORT_READINGS)
def test_airport_distance_matches_geometry(sites, airports, col, type_codes, public_only):
    points = _reading_points(airports.to_crs(CRS), type_codes, public_only)
    recomputed = (sites.distance(points.union_all()) / 1852.0).round(2)
    assert (recomputed == sites[f"dist_nearest_{col}_nm"]).all()


@pytest.mark.parametrize("col", [r[0] for r in AIRPORT_READINGS])
def test_within_5nm_flag_matches_distance(sites, col):
    expected = sites[f"dist_nearest_{col}_nm"] <= 5
    assert (sites[f"within_5nm_{col}"] == expected).all()


@pytest.mark.parametrize("col", [r[0] for r in AIRPORT_READINGS])
def test_airport_distance_non_negative(sites, col):
    assert (sites[f"dist_nearest_{col}_nm"] >= 0).all()


def test_narrower_airport_readings_are_never_closer(sites):
    # Each reading keeps a subset of the previous one's points, so the nearest
    # one can only be as far or farther away.
    assert (sites["dist_nearest_airport_ad_nm"] >= sites["dist_nearest_airport_nm"]).all()
    assert (sites["dist_nearest_public_airport_nm"] >= sites["dist_nearest_airport_ad_nm"]).all()


def test_named_airports_count_under_every_reading(airports):
    # ARA and Le Maire Meml are the two the ordinance names; any reading that
    # dropped them would contradict Sec. 120-1(f)(17)(c).
    for _, type_codes, public_only in AIRPORT_READINGS:
        assert {"ARA", "2R1"} <= set(_reading_points(airports, type_codes, public_only)["IDENT"])


def test_no_sites_on_ara_parcel(sites, airports):
    # Regression test: a "meets parish minimum" site was found sitting
    # exactly on Acadiana Regional Airport's reference point (distance
    # 0.0m) — the ARA parcel is now excluded from eligible land before the
    # site split, so no site should ever intersect it again.
    ara_point = airports[airports["IDENT"] == "ARA"]
    if ara_point.empty:
        pytest.skip("ARA not present in this run's airport pull")
    overlapping = sites[sites.intersects(ara_point.union_all())]
    assert overlapping.empty, overlapping[["parcel_id", "acres", "tier"]].to_string()


# --- Public web export ---

def test_web_sites_match_analysis_sites(sites):
    web = gpd.read_file(ROOT / "web" / "sites_public.geojson")
    assert len(web) == len(sites)
    assert web["acres"].sum() == pytest.approx(sites["acres"].sum(), rel=1e-6)


@pytest.mark.parametrize("name", ["sites_public.geojson", "study_area_public.geojson"])
def test_no_census_county_carryover_columns(name):
    # The parish's TIGER attributes used to ride through the overlays onto
    # every site — same value on every row, meaningless as site data.
    web = gpd.read_file(ROOT / "web" / name)
    assert not {"STATEFP", "GEOID", "NAMELSAD", "ALAND"} & set(web.columns)


def test_site_ids_unique(sites):
    assert sites["site_id"].is_unique
    assert sites["site_id"].notna().all()


def test_sites_csv_matches_geojson():
    web = gpd.read_file(ROOT / "web" / "sites_public.geojson")
    csv = pd.read_csv(ROOT / "web" / "sites_public.csv")
    assert list(csv["site_id"]) == list(web["site_id"])
    assert set(web.columns) - {"geometry"} <= set(csv.columns)
    merged = web.merge(csv, on="site_id", suffixes=("", "_csv"))
    assert (merged["acres"] - merged["acres_csv"]).abs().max() < 1e-6


def test_sites_csv_points_fall_inside_their_sites():
    web = gpd.read_file(ROOT / "web" / "sites_public.geojson").to_crs(CRS)
    csv = pd.read_csv(ROOT / "web" / "sites_public.csv")
    points = gpd.GeoSeries(
        gpd.points_from_xy(csv["inside_point_lon"], csv["inside_point_lat"]), crs="EPSG:4326"
    ).to_crs(CRS)
    # 6-decimal rounding moves a point up to ~0.1 m
    assert web.geometry.buffer(0.5).contains(points).all()


@pytest.mark.parametrize("name", [n for n in WEB_LAYERS if n != "study_area_public.geojson"])
def test_web_layers_stay_inside_parish(name, parish):
    # The portal is locked to the parish, and the export clips to it; anything
    # past the line is clutter. 1 m of slack for reprojection rounding.
    layer = gpd.read_file(ROOT / "web" / name).to_crs(CRS)
    outside = layer.geometry.difference(parish.union_all().buffer(1)).area.sum() / ACRE_M2
    assert outside < 0.5, f"{outside:.2f} acres outside the parish"


def test_viewer_locks_map_to_parish():
    html = (ROOT / "web" / "index.html").read_text()
    assert "map.setMaxBounds(" in html


@pytest.mark.parametrize("name", WEB_LAYERS)
def test_web_layers_carry_no_owner_fields(name):
    with open(ROOT / "web" / name) as f:
        features = json.load(f)["features"]
    props = set().union(*(feat["properties"].keys() for feat in features)) if features else set()
    owner_like = {p for p in props if re.search(r"owner|ownr|taxpayer", p, re.I)}
    assert not owner_like


def test_viewer_references_existing_layers():
    # Paths may sit in subfolders now (web/projects/cpra/...), so match those too.
    html = (ROOT / "web" / "index.html").read_text()
    referenced = set(re.findall(r'"([\w/-]+\.(?:geojson|csv|json))"', html))
    assert {"sites_public.geojson", "solar_manifest_public.json",
            "projects/cpra/projects_public.geojson"} <= referenced
    missing = [name for name in referenced if not (ROOT / "web" / name).exists()]
    assert not missing


@pytest.fixture(scope="module")
def solar_manifest():
    return json.loads((ROOT / "web" / "solar_manifest_public.json").read_text())


def test_solar_manifest_stays_unpublished(solar_manifest):
    # The publication gate: only DTS-lead sign-off flips this, never the pipeline.
    assert solar_manifest["published"] is False


def test_solar_manifest_kpis_match_sites(solar_manifest, sites):
    kpis = {k["key"]: k["value"] for k in solar_manifest["kpis"]}
    clusters = sites.drop_duplicates("cluster_id")
    big = clusters[clusters["cluster_acres"] >= 50]
    assert kpis["sites"] == len(sites)
    assert kpis["site_acres"] == pytest.approx(sites["acres"].sum(), abs=0.05)
    assert kpis["sites_50"] == int((sites["acres"] >= 50).sum())
    assert kpis["clusters_50"] == len(big)
    assert sum(solar_manifest["facets"]["tier"].values()) == len(sites)


def test_solar_manifest_rules_match_config(solar_manifest):
    rules = {r["key"]: r for r in solar_manifest["rules"]}
    assert solar_manifest["thresholds"] == {"parish_minimum_acres": 50, "state_permit_acres": 75}
    assert rules["setback_pre"]["value"] == round(STATE_SETBACK_M / 0.3048)
    assert rules["waterway_setback"]["value"] == round(WATERWAY_SETBACK_M / 0.3048)
    assert rules["setback_pre"]["regime"] == PRE_REGIME and rules["setback_post"]["regime"] == POST_REGIME
    assert all(r["clause"] for r in rules.values())


def test_solar_manifest_airport_readings_match_sites(solar_manifest, sites):
    readings = solar_manifest["airport_readings"]
    assert [r["key"] for r in readings] == ["all_faa", "airports", "public"]
    for r in readings:
        assert r["sites_within"] == int(sites[r["within_field"]].sum())
        assert r["dist_field"] in sites.columns


def test_viewer_hides_parcel_id_by_default():
    # parcel_id leads to the owner via the Assessor's site; showing it is
    # pending the GRIIDC/DIG answer (TODO.md).
    html = (ROOT / "web" / "index.html").read_text()
    assert "const SHOW_PARCEL_ID = false;" in html


# --- Clipped CPRA raster ---

def test_cpra_raster_clipped_to_parish(parish):
    with rasterio.open(OUT / "MP2023_Lower_FWOA_U00_42_42_CLARA_10.0_aep_depths50_ft_iberia.tif") as src:
        pixel = max(abs(src.res[0]), abs(src.res[1]))
        b = src.bounds
        assert src.crs.to_string() == CRS
    minx, miny, maxx, maxy = parish.total_bounds
    assert b.left >= minx - pixel and b.bottom >= miny - pixel
    assert b.right <= maxx + pixel and b.top <= maxy + pixel
