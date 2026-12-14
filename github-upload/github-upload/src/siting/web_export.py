"""Public GeoJSON export for the MapLibre portal (web/index.html).

EPSG:4326 for the web. Sites carry the assessor parcel ID but no owner
fields — those are never fetched (external_data.PARCEL_FIELDS); keep it
that way if ownership is ever joined for the internal layer. The parcel
polygons themselves aren't exported as their own layer (no reuse license
stated yet), nor is the old PLSS grid (no longer the site splitter). No
airport pins/buffer layer (removed on request) — the flag lives on each
site instead.
"""
import datetime
import json
import subprocess

import geopandas as gpd

from . import config, zoning


def export_public_layers(
    sites: gpd.GeoDataFrame,
    study: gpd.GeoDataFrame,
    munis: gpd.GeoDataFrame,
    industrial: gpd.GeoDataFrame,
    fema: gpd.GeoDataFrame,
    nwi: gpd.GeoDataFrame,
    iberia: gpd.GeoDataFrame,
) -> None:
    config.WEB.mkdir(exist_ok=True)

    sites.to_crs("EPSG:4326").to_file(config.WEB / "sites_public.geojson", driver="GeoJSON")
    _export_sites_csv(sites)
    _export_manifest(sites)
    study.to_crs("EPSG:4326").to_file(config.WEB / "study_area_public.geojson", driver="GeoJSON")
    munis.to_crs("EPSG:4326").to_file(config.WEB / "municipal_limits_public.geojson", driver="GeoJSON")
    # Plain parish outline (no interior rings around municipalities) — unlike
    # `study` (parish minus munis), which has each municipality punched out
    # as a hole, so a "line" layer drawn from it also traces an outline
    # around every municipality, duplicating municipal_limits_public.geojson.
    iberia[["geometry"]].to_crs("EPSG:4326").to_file(
        config.WEB / "parish_boundary_public.geojson", driver="GeoJSON"
    )

    # Context layers are clipped to the parish for display. The map is locked to
    # the parish, and edge slivers past the line (FEMA panels, zoning edges, NWI
    # simplification) only added clutter. The analysis copies in data/out/ are
    # untouched.
    industrial = gpd.clip(industrial, iberia)
    industrial[["Zone", "Ordin_Date", "geometry"]].to_crs("EPSG:4326").to_file(
        config.WEB / "industrial_zoning_public.geojson", driver="GeoJSON"
    )
    fema = gpd.clip(fema, iberia)
    fema[["FLD_ZONE", "SFHA_TF", "geometry"]].to_crs("EPSG:4326").to_file(
        config.WEB / "fema_flood_zones_public.geojson", driver="GeoJSON"
    )

    # Building footprints are deliberately not exported: they feed the structures
    # setback in zoning.py and nothing on the map, so the 15 MB layer would only
    # have cost every visitor who turned it on.

    # NWI wetlands: 9,343 features / 72MB raw is too heavy for a browser;
    # 20m simplification is imperceptible at parish viewing scale and cuts
    # the web file to a size that actually loads.
    nwi_pub = nwi.copy()
    nwi_pub["geometry"] = nwi_pub.simplify(20, preserve_topology=True)
    nwi_pub = gpd.clip(nwi_pub[~nwi_pub.geometry.is_empty], iberia)  # simplifying can nudge edges past the line
    nwi_pub[["WETLAND_TYPE", "geometry"]].to_crs("EPSG:4326").to_file(
        config.WEB / "nwi_wetlands_public.geojson", driver="GeoJSON"
    )


def _export_sites_csv(sites: gpd.GeoDataFrame) -> None:
    """Site attributes as CSV (GRIIDC's preferred tabular format), joined to
    sites_public.geojson by site_id. A representative point stands in for
    the geometry — guaranteed inside the polygon, unlike a centroid, which
    can fall outside an irregular site."""
    points = sites.representative_point().to_crs("EPSG:4326")
    table = sites.drop(columns="geometry")
    table["inside_point_lat"] = points.y.round(6)
    table["inside_point_lon"] = points.x.round(6)
    table.to_csv(config.WEB / "sites_public.csv", index=False)


# The rules the portal's "What applies here" panel cites. Values come from
# config.py; the clause and wording sit next to them so the page never
# restates the ordinance on its own. `question` points at the open item in
# docs/sources.md that the rule's current reading rests on, if any.
def _rules() -> list[dict]:
    return [
        {"key": "industrial_zoning", "kind": "exclusion", "clause": "Sec. 120-1(f)(4)(b)",
         "text": "Solar power plants must be on industrial-zoned land (I-1/I-2)."},
        {"key": "setback_pre", "kind": "exclusion", "clause": "Sec. 120-1(f)(4)(b)",
         "value": round(config.STATE_SETBACK_M / 0.3048), "unit": "ft",
         "text": "Land zoned industrial before the ordinance (7/23/2025) keeps the state's 300-ft setback from occupied structures.",
         "regime": zoning.PRE_ORDINANCE_REGIME},
        {"key": "setback_post", "kind": "exclusion", "clause": "Sec. 120-1(f)(4)(b)",
         "value": 0.5, "unit": "mi",
         "text": "Land zoned industrial after the ordinance owes a half-mile setback from occupied structures.",
         "regime": zoning.POST_ORDINANCE_REGIME},
        {"key": "waterway_setback", "kind": "exclusion", "clause": "Sec. 120-1(f)(4)(c)",
         "value": round(config.WATERWAY_SETBACK_M / 0.3048), "unit": "ft",
         "text": "50-ft setback from natural or navigable waterways."},
        {"key": "parish_minimum", "kind": "tier", "clause": "Sec. 120-1(f)(1)",
         "value": config.PARISH_MINIMUM_ACRES, "unit": "ac",
         "text": "Parish minimum site size of 50 acres.", "question": "brief-2"},
        {"key": "state_permit", "kind": "tier", "clause": "Act 279 Sec. 1143",
         "value": config.STATE_PERMIT_ACRES, "unit": "ac",
         "text": "75 acres or more needs a state permit."},
        {"key": "airport_review", "kind": "flag", "clause": "Sec. 120-1(e)(9)/(f)(17)",
         "value": config.AIRPORT_REVIEW_RADIUS_NM, "unit": "nm",
         "text": "Within 5 nm of an FAA-regulated airport: glare-hazard report, height review and 90-day notice.",
         "question": "q9-airport"},
    ]


def _git_version() -> dict:
    def git(*args):
        try:
            return subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True,
                                  text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    sha = git("rev-parse", "--short", "HEAD")
    status = git("status", "--porcelain", "--untracked-files=no")
    return {"git_sha": sha, "git_dirty": bool(status) if status is not None else None}


def _export_manifest(sites: gpd.GeoDataFrame) -> None:
    """Hero text, KPIs and as-of line for the portal's solar mode, so the page
    never hard-codes a number (docs/design/portal-design.md §7). Both readings
    of the 50-acre minimum are reported because brief question 2 is open.
    `published` stays false; only the DTS lead's sign-off changes that."""
    clusters = sites.drop_duplicates("cluster_id")
    big_clusters = clusters[clusters["cluster_acres"] >= config.PARISH_MINIMUM_ACRES]
    manifest = {
        "mode": "solar",
        "template": "screening",
        "published": False,
        "eyebrow": "Iberia Parish · solar screening",
        "title": "Where Chapter 120 appears to allow solar",
        "lede": (
            f"{len(sites):,} candidate sites on unincorporated, industrial-zoned land in Iberia "
            "Parish after the ordinance's structure and waterway setbacks."
        ),
        "disclaimer": "Screening tool, not a legal determination.",
        "as_of": {"run_date": datetime.date.today().isoformat(), **_git_version()},
        "kpis": [
            {"key": "site_acres", "label": "acres in candidate sites", "value": round(float(sites["acres"].sum()), 1)},
            {"key": "sites", "label": "candidate sites", "value": len(sites)},
            {"key": "sites_50", "label": "sites ≥ 50 ac (per parcel)*",
             "value": int((sites["acres"] >= config.PARISH_MINIMUM_ACRES).sum())},
            {"key": "clusters_50", "label": "clusters ≥ 50 ac (per project)*",
             "value": len(big_clusters), "detail_acres": round(float(big_clusters["cluster_acres"].sum()), 1)},
        ],
        "kpi_note": "* Two readings of the 50-acre minimum. The parish hasn't said which applies.",
        "facets": {"tier": {str(k): int(v) for k, v in sites["tier"].value_counts().items()}},
        "thresholds": {"parish_minimum_acres": config.PARISH_MINIMUM_ACRES,
                       "state_permit_acres": config.STATE_PERMIT_ACRES},
        "rules": _rules(),
        # Every reading of "airport" for the 5 nm review (open question 9), with
        # its counts, so the page can offer the choice without picking one.
        "airport_readings": [
            {"key": r["key"], "label": r["label"],
             "dist_field": f"dist_nearest_{r['col']}_nm", "within_field": f"within_5nm_{r['col']}",
             "sites_within": int(sites[f"within_5nm_{r['col']}"].sum())}
            for r in config.AIRPORT_READINGS
        ],
    }
    (config.WEB / "solar_manifest_public.json").write_text(json.dumps(manifest, indent=2) + "\n")
