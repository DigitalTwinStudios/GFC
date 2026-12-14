"""Public export for the portal's CPRA mode (web/projects/cpra/).

Columns are an explicit allowlist (PUBLIC_COLUMNS), not "everything except".
The CIMS metadata describes staff-name tracking fields (REC_BY, ENTERED_BY,
DIG_BY) that the current download doesn't include. If a later download does
include them, they still can't reach web/.

The manifest carries the mode's hero text, KPIs and as-of line so the page
never hard-codes a number (docs/design/portal-design.md §7). `published`
stays false until the DTS lead signs off. That's the publication gate, and
no code path here sets it to true.
"""
import json

import geopandas as gpd

from siting import config

from . import cpra

WEB_DIR = config.WEB / "projects" / "cpra"
OUT_GPKG = config.OUT / "cpra_projects_iberia.gpkg"

PUBLIC_COLUMNS = [
    "project_key", "external_id", "name",
    "project_type_code", "project_type", "status",
    "program", "sponsor", "basin_codes", "basins", "parishes",
    "authorized_year", "cwppra_priority_list",
    "footprint_scope", "area_acres", "parish_acres", "template_footprint",
    "n_features", "location_quality", "source_url",
]

PROGRAM_SIMPLIFY_M = 25

CITATION = (
    "Coastal Protection and Restoration Authority (CPRA) of Louisiana. {year}. "
    "CPRA Projects (CPRA_Polys). Coastal Information Management System (CIMS) "
    "database. https://cims.coastal.la.gov. Retrieved {retrieved}."
)


def export_cpra(projects: gpd.GeoDataFrame, parish: gpd.GeoDataFrame) -> dict:
    """Write the analysis GeoPackage (EPSG:26915) and the public files (EPSG:4326).
    Returns the manifest."""
    config.OUT.mkdir(parents=True, exist_ok=True)
    WEB_DIR.mkdir(parents=True, exist_ok=True)

    projects.to_file(OUT_GPKG, driver="GPKG")

    public = projects[PUBLIC_COLUMNS + ["geometry"]].copy()
    # The map only shows the parish, so the public footprint is clipped to it:
    # parts of projects (and whole coastwide programs) beyond the parish line
    # just cluttered the map. area_acres still describes the full footprint and
    # parish_acres the clipped part. Both are computed upstream, before this.
    public["geometry"] = public.intersection(parish.union_all()).apply(cpra._polygonal)
    # A clipped program is roughly the parish outline, drawn only when selected.
    # A light simplify keeps the file small without visibly moving that line.
    is_program = public["footprint_scope"] == "program"
    public.loc[is_program, "geometry"] = public.loc[is_program].simplify(
        PROGRAM_SIMPLIFY_M, preserve_topology=True
    ).intersection(parish.union_all()).apply(cpra._polygonal)  # re-clip: simplifying can bulge past the line
    public["area_acres"] = public["area_acres"].round(2)
    public["parish_acres"] = public["parish_acres"].round(2)
    public.to_crs("EPSG:4326").to_file(WEB_DIR / "projects_public.geojson", driver="GeoJSON")

    # The representative point is guaranteed inside the (clipped) footprint,
    # unlike a centroid, so markers never sit outside the parish. It's the
    # low-zoom marker and the CSV's stand-in for geometry.
    points = public.representative_point().to_crs("EPSG:4326")
    table = public.drop(columns="geometry")
    table["inside_point_lat"] = points.y.round(6)
    table["inside_point_lon"] = points.x.round(6)
    table.to_csv(WEB_DIR / "projects_public.csv", index=False)

    manifest = build_manifest(projects)
    (WEB_DIR / "manifest_public.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def build_manifest(projects: gpd.GeoDataFrame) -> dict:
    sites = projects[projects["footprint_scope"] == "site"]
    programs = projects[projects["footprint_scope"] == "program"]
    built = cpra.data_date()
    return {
        "mode": "cpra",
        "template": "tracker",
        "published": False,
        "eyebrow": "Iberia Parish · coastal projects",
        "title": "CPRA coastal projects in Iberia Parish",
        "lede": (
            f"{len(sites)} coastal protection and restoration projects with a footprint "
            f"in Iberia Parish, plus {len(programs)} coastwide or regional programs that "
            "cover it, from Louisiana CPRA's Coastal Information Management System."
        ),
        "disclaimer": (
            "Generalized project locations from CPRA CIMS, not survey quality. "
            "Status is CPRA's Constructed / Not Constructed field only."
        ),
        "as_of": {"data_built": built, "retrieved": cpra.RETRIEVED},
        "kpis": [
            {"key": "site_projects", "label": "projects in the parish", "value": len(sites)},
            {"key": "constructed", "label": "constructed", "value": int((sites["status"] == "constructed").sum())},
            {"key": "not_constructed", "label": "not constructed", "value": int((sites["status"] == "not_constructed").sum())},
            {"key": "programs", "label": "programs covering the parish", "value": len(programs)},
        ],
        "facets": {
            "project_type": _counts(sites, "project_type"),
            "status": _counts(sites, "status"),
            "program": _counts(sites, "program"),
            "sponsor": _counts(sites, "sponsor"),
        },
        "footprint_scope_rule": (
            f"footprint larger than {cpra.PROGRAM_FOOTPRINT_FACTOR:g}x the parish area "
            "is listed as a program, not drawn as a site"
        ),
        "template_footprint_projects": sorted(projects.loc[projects["template_footprint"], "external_id"]),
        "files": {
            name: (WEB_DIR / name).stat().st_size
            for name in ["projects_public.geojson", "projects_public.csv"]
        },
        "citation": CITATION.format(year=built[:4], retrieved=cpra.RETRIEVED),
    }


def _counts(frame, column) -> dict:
    return {str(k): int(v) for k, v in frame[column].fillna("not stated").value_counts().items()}
