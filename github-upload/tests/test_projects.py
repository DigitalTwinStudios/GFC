"""Checks the CPRA mode's outputs (src/projects/) against its raw download.

These read what src/build_projects.py writes, so run `python src/build_projects.py`
first. A failure means either the build broke or an output is stale.
"""
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "cpra" / "CPRA_Projects"
OUT = ROOT / "data" / "out"
WEB = ROOT / "web" / "projects" / "cpra"
CRS = "EPSG:26915"
ACRE_M2 = 4046.8564

# Fields the CIMS metadata describes as internal staff tracking (people's names).
# The current download doesn't carry them; they must never reach web/ if one does.
STAFF_FIELDS = {"REC_BY", "ENTERED_BY", "DIG_BY"}


@pytest.fixture(scope="module")
def projects():
    return gpd.read_file(OUT / "cpra_projects_iberia.gpkg")


@pytest.fixture(scope="module")
def public():
    return gpd.read_file(WEB / "projects_public.geojson")


@pytest.fixture(scope="module")
def table():
    return pd.read_csv(WEB / "projects_public.csv")


@pytest.fixture(scope="module")
def manifest():
    return json.loads((WEB / "manifest_public.json").read_text())


@pytest.fixture(scope="module")
def parish():
    return gpd.read_file(OUT / "iberia_parish_boundary.gpkg")


@pytest.fixture(scope="module")
def raw():
    shp = RAW / "shapefile" / "CPRA_Polys.shp"
    if not shp.exists():
        pytest.skip("raw CPRA download not present (data/raw/cpra/ is gitignored)")
    return gpd.read_file(shp).to_crs(CRS)


def test_outputs_exist():
    for path in [OUT / "cpra_projects_iberia.gpkg", WEB / "projects_public.geojson",
                 WEB / "projects_public.csv", WEB / "manifest_public.json"]:
        assert path.exists(), path


def test_analysis_output_uses_utm_meters(projects):
    assert projects.crs.to_string() == CRS


def test_public_layer_uses_wgs84(public):
    assert public.crs.to_epsg() == 4326


def test_one_row_per_project(projects):
    assert projects["project_key"].is_unique
    assert (projects["project_key"] == "cpra:" + projects["external_id"]).all()


def test_no_project_lost_in_dissolve(projects, raw, parish):
    """Every raw PROJ_ID with area inside the parish shows up once in the export."""
    raw = raw.copy()
    raw["geometry"] = raw.geometry.make_valid()
    parish_geom = parish.union_all()
    hit = raw[raw.intersects(parish_geom)]
    hit = hit[hit.intersection(parish_geom).area > 0]
    assert set(hit["PROJ_ID"]) == set(projects["external_id"])


def test_every_project_overlaps_parish(projects, parish):
    parish_geom = parish.union_all()
    assert (projects["parish_acres"] > 0).all()
    assert projects.intersects(parish_geom).all()
    assert projects["parishes"].str.contains(r"\bIberia\b").all()


def test_acres_match_geometry(projects, parish):
    assert ((projects.area / ACRE_M2 - projects["area_acres"]).abs() < 0.01).all()
    inside = projects.intersection(parish.union_all()).area / ACRE_M2
    assert ((inside - projects["parish_acres"]).abs() < 0.01).all()
    assert (projects["parish_acres"] <= projects["area_acres"] + 0.01).all()


def test_footprint_scope_follows_parish_area(projects, parish):
    parish_acres = parish.area.sum() / ACRE_M2
    expected = (projects["area_acres"] > parish_acres).map({True: "program", False: "site"})
    assert (projects["footprint_scope"] == expected).all()
    assert set(projects["footprint_scope"]) <= {"site", "program"}


def test_project_types_decode_from_metadata(projects):
    domain = None
    for attr in ET.parse(RAW / "metadata" / "CPRA_Polys.xml").getroot().iter("attr"):
        if (attr.findtext("attrlabl") or "").strip() == "PROJ_TYPE":
            domain = attr.findtext("attrdomv/udom")
    assert domain, "PROJ_TYPE domain missing from metadata"
    for code, name in projects[["project_type_code", "project_type"]].itertuples(index=False):
        assert pd.notna(name), f"undecoded type {code}"
        assert f"{code} {name}" in domain


def test_status_values_are_known(projects):
    assert set(projects["status"]) <= {"constructed", "not_constructed"}


def test_unknown_codes_are_null_not_9999(projects):
    assert not (projects["authorized_year"] == 9999).any()
    assert not (projects["cwppra_priority_list"] == 9999).any()
    assert not (projects["sponsor"] == "N/A").any()


def test_source_url_is_cims_project_page(projects):
    pattern = r"https://cims\.coastal\.la\.gov/outreach/projects/ProjectView\.aspx\?projID=.+"
    assert projects["source_url"].str.fullmatch(pattern).all()
    assert (projects["source_url"].str.split("projID=").str[1] == projects["external_id"]).all()


def test_template_footprints_are_sites_with_a_twin(projects):
    flagged = projects[projects["template_footprint"].astype(bool)]
    assert (flagged["footprint_scope"] == "site").all()
    for _, row in flagged.iterrows():
        twins = flagged[(flagged["area_acres"] - row["area_acres"]).abs() < 0.01]
        assert len(twins) >= 2


@pytest.mark.parametrize("frame", ["public", "table"])
def test_public_outputs_carry_no_staff_fields(frame, request):
    columns = {c.upper() for c in request.getfixturevalue(frame).columns}
    assert not columns & STAFF_FIELDS


def test_public_columns_are_the_allowlist(public, table):
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from projects.export import PUBLIC_COLUMNS
    assert set(public.columns) - {"geometry"} == set(PUBLIC_COLUMNS)
    assert set(table.columns) - {"inside_point_lat", "inside_point_lon"} == set(PUBLIC_COLUMNS)


def test_public_footprints_stay_inside_parish(public, parish):
    # The map only shows the parish, so the export clips footprints to it.
    shapes = public.to_crs(CRS)
    outside = shapes.difference(parish.union_all().buffer(1)).area / ACRE_M2
    assert (outside < 0.01).all(), shapes.loc[outside >= 0.01, "external_id"].tolist()
    assert not shapes.is_empty.any()


def test_public_matches_analysis(projects, public, table):
    assert set(public["project_key"]) == set(projects["project_key"]) == set(table["project_key"])


def test_csv_points_fall_inside_their_projects(projects, table):
    points = gpd.GeoDataFrame(
        table[["project_key"]],
        geometry=gpd.points_from_xy(table["inside_point_lon"], table["inside_point_lat"]),
        crs="EPSG:4326",
    ).to_crs(CRS).set_index("project_key")
    shapes = projects.set_index("project_key").geometry
    # 6 decimal places of lat/lon is ~0.1 m, so allow that much slack at the edge.
    gaps = points.geometry.distance(shapes.loc[points.index], align=False)
    assert (gaps < 0.5).all()


def test_manifest_stays_unpublished(manifest):
    assert manifest["published"] is False


def test_manifest_kpis_match_data(manifest, projects):
    sites = projects[projects["footprint_scope"] == "site"]
    kpis = {k["key"]: k["value"] for k in manifest["kpis"]}
    assert kpis == {
        "site_projects": len(sites),
        "constructed": int((sites["status"] == "constructed").sum()),
        "not_constructed": int((sites["status"] == "not_constructed").sum()),
        "programs": int((projects["footprint_scope"] == "program").sum()),
    }
    assert sum(manifest["facets"]["project_type"].values()) == len(sites)
    assert re.search(r"\b%d\b" % len(sites), manifest["lede"])


def test_manifest_file_sizes_are_current(manifest):
    for name, size in manifest["files"].items():
        assert (WEB / name).stat().st_size == size
