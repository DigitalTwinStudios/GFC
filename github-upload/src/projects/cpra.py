"""CPRA coastal protection & restoration projects for the portal's CPRA mode.

Source: the "CPRA Projects" layer from CPRA's Coastal Information Management
System (CIMS) GIS download, saved to data/raw/cpra/ on 2026-11-11. See
docs/sources.md for the operator check, the reuse terms, and the quirks this
module handles:

- The download has fewer fields than its metadata lists. No parish, phase,
  cost, acres benefited or description; `STATUS` is only Constructed / Not
  Constructed. Those richer fields live on the CIMS project pages, which
  haven't been fetched.
- Several polygons per `PROJ_ID`. These get dissolved to one feature per
  project. Every attribute agrees across a project's rows except `BASIN`
  (a project can span basins, so all of them are kept) and `YEAR` (some rows
  carry the 9999 "unknown" code, so the known year wins).
- Codes are decoded from the layer's own metadata domains, not guessed.
- Coastwide and basin-scale *programs* (monitoring, research grants,
  studies) have footprints far larger than the parish. They intersect Iberia
  without being sited in it, so `footprint_scope` separates them from site
  projects. That cutoff is a display choice made here (PROGRAM_FOOTPRINT_FACTOR),
  not a CPRA attribute.

Not a legal or engineering source. CPRA: "generalized project location only.
Features are not of survey quality."
"""
import hashlib
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib

import geopandas as gpd
import pandas as pd
import shapely

from siting import config

RAW_DIR = config.RAW / "cpra"
RAW_ZIP = RAW_DIR / "CPRA_Projects.zip"
SHAPEFILE = RAW_DIR / "CPRA_Projects" / "shapefile" / "CPRA_Polys.shp"
METADATA = RAW_DIR / "CPRA_Projects" / "metadata" / "CPRA_Polys.xml"
COUNTIES = config.RAW / "tl_2025_us_county" / "tl_2025_us_county.shp"
LOUISIANA_FIPS = "22"

# Provenance for the one download this module reads. If the zip is replaced
# (a re-fetch, which needs approval first), the load fails until this
# and the docs/sources.md row are updated together.
RAW_ZIP_SHA256 = "f3351818f23b0a945badf3ae5dc30101458fd2b3c50d61bc199648ce1e70f4b5"
RETRIEVED = "2026-11-11"

# Built from the ID, never fetched. This is the project's public page on CIMS.
PROJECT_PAGE_URL = "https://cims.coastal.la.gov/outreach/projects/ProjectView.aspx?projID={}"

# A footprint larger than this multiple of the parish's own area is treated as a
# program covering the parish, not a project sited in it. At 1.0 the gap is wide:
# Iberia's largest site project is ~15.5k acres and its smallest program ~0.9M.
PROGRAM_FOOTPRINT_FACTOR = 1.0

UNKNOWN_CODE = 9999  # metadata: 9999 = year / priority list unknown
STATUS_VALUES = {"Constructed": "constructed", "Not Constructed": "not_constructed"}


def check_raw_download() -> None:
    """The zip is the pinned download, but the shapefile and metadata are read
    from the folder it was extracted to. Both are checked: the zip against its
    pinned hash, then each extracted file this module reads against the zip."""
    digest = hashlib.sha256(RAW_ZIP.read_bytes()).hexdigest()
    if digest != RAW_ZIP_SHA256:
        raise RuntimeError(
            f"{RAW_ZIP} has changed (sha256 {digest}). Update RAW_ZIP_SHA256, "
            "RETRIEVED, and the CPRA row in docs/sources.md together."
        )
    with zipfile.ZipFile(RAW_ZIP) as z:
        members = [i for i in z.infolist()
                   if i.filename.startswith(("shapefile/", "metadata/")) and not i.is_dir()]
    if not members:
        raise RuntimeError(f"{RAW_ZIP} has no shapefile/ or metadata/ entries to check the extracted copy against.")
    for info in members:
        extracted = RAW_DIR / "CPRA_Projects" / info.filename
        if not extracted.exists() or zlib.crc32(extracted.read_bytes()) != info.CRC:
            raise RuntimeError(
                f"{extracted} is missing or differs from {RAW_ZIP.name}. "
                "Re-extract the zip into data/raw/cpra/CPRA_Projects/."
            )


def data_date() -> str:
    """The date CPRA built the shapefile, taken from the zip entries' timestamps."""
    with zipfile.ZipFile(RAW_ZIP) as z:
        stamp = max(i.date_time for i in z.infolist() if i.filename.startswith("shapefile/"))
    return f"{stamp[0]:04d}-{stamp[1]:02d}-{stamp[2]:02d}"


def _domain(label: str) -> str:
    root = ET.parse(METADATA).getroot()
    for attr in root.iter("attr"):
        if (attr.findtext("attrlabl") or "").strip() == label:
            return (attr.findtext("attrdomv/udom") or "").strip()
    raise KeyError(f"{label} has no domain in {METADATA}")


def load_type_names() -> dict[str, str]:
    """PROJ_TYPE codes, e.g. 'MC' to 'Marsh Creation', parsed from the metadata domain.
    The domain is written as 'BH Barrier Island/Headland Restoration BS Bank ...'."""
    pairs = re.findall(r"\b([A-Z]{2}) (.+?)(?= [A-Z]{2} |$)", _domain("PROJ_TYPE"))
    return dict(pairs)


def load_basin_names() -> dict[str, str]:
    """BASIN codes, e.g. 'TV' to 'Teche/Vermilion'. The domain is written as 'AT-Atchafalaya BA-Barataria ...'."""
    pairs = re.findall(r"\b([A-Z]{2})-(.+?)(?= [A-Z]{2}-|$)", _domain("BASIN"))
    return dict(pairs)


def _polygonal(geom):
    """make_valid can return a GeometryCollection holding stray lines and points.
    Only the polygon parts are kept."""
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    parts = [p for p in shapely.get_parts(geom) if p.geom_type in ("Polygon", "MultiPolygon")]
    return shapely.union_all(parts)


def _known_year(years: pd.Series):
    known = [int(y) for y in years if str(y).isdigit() and int(y) != UNKNOWN_CODE]
    return min(known) if known else None


def load_projects() -> gpd.GeoDataFrame:
    """One row per CPRA project, coastwide, in EPSG:26915, with decoded codes."""
    check_raw_download()
    raw = gpd.read_file(SHAPEFILE).to_crs(config.CRS)
    raw["geometry"] = raw.geometry.make_valid().apply(_polygonal)

    unknown_status = set(raw["STATUS"]) - set(STATUS_VALUES)
    if unknown_status:
        raise ValueError(f"unexpected STATUS values: {unknown_status}")
    type_names, basin_names = load_type_names(), load_basin_names()

    grouped = raw.groupby("PROJ_ID", sort=True)
    projects = gpd.GeoDataFrame(
        {
            "external_id": grouped["PROJ_ID"].first(),
            "name": grouped["PROJ_NAME"].first(),
            "project_type_code": grouped["PROJ_TYPE"].first(),
            "status": grouped["STATUS"].first().map(STATUS_VALUES),
            "program": grouped["PROGRAM"].first(),
            "sponsor": grouped["SPONSOR"].first().replace("N/A", None),
            "basin_codes": grouped["BASIN"].agg(lambda s: "; ".join(sorted(set(s)))),
            "authorized_year": grouped["YEAR"].agg(_known_year),
            "cwppra_priority_list": grouped["PPL"].first().where(lambda s: s != UNKNOWN_CODE),
            "n_features": grouped.size(),
        },
        geometry=grouped["geometry"].agg(shapely.union_all),
        crs=config.CRS,
    ).reset_index(drop=True)

    projects["project_type"] = projects["project_type_code"].map(type_names)
    projects["basins"] = projects["basin_codes"].map(
        lambda codes: "; ".join(basin_names.get(c, c) for c in codes.split("; "))
    )
    projects["authorized_year"] = projects["authorized_year"].astype("Int64")
    projects["cwppra_priority_list"] = projects["cwppra_priority_list"].astype("Int64")
    projects.insert(0, "project_key", "cpra:" + projects["external_id"])
    projects["source_url"] = projects["external_id"].map(PROJECT_PAGE_URL.format)
    projects["location_quality"] = "generalized"
    return projects


def load_louisiana_parishes() -> gpd.GeoDataFrame:
    counties = gpd.read_file(COUNTIES)
    return counties[counties["STATEFP"] == LOUISIANA_FIPS][["NAME", "geometry"]].to_crs(config.CRS)


def select_parish(projects: gpd.GeoDataFrame, parish: gpd.GeoDataFrame,
                  la_parishes: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Projects whose footprint overlaps the parish, tagged with where they sit.

    The parish boundary (TIGER, water included) and CPRA's generalized footprints
    weren't digitized together. A project that only touches the line shares a
    boundary and no area, so it has zero `parish_acres` and is left out.
    """
    parish_geom = parish.union_all()
    parish_acres_total = parish_geom.area / config.ACRE_M2

    hit = projects[projects.intersects(parish_geom)].copy()
    hit["parish_acres"] = hit.intersection(parish_geom).area / config.ACRE_M2
    hit = hit[hit["parish_acres"] > 0].copy()
    hit["area_acres"] = hit.area / config.ACRE_M2
    hit["footprint_scope"] = (
        hit["area_acres"] > PROGRAM_FOOTPRINT_FACTOR * parish_acres_total
    ).map({True: "program", False: "site"})

    # Every Louisiana parish the footprint overlaps, for display. Long for programs.
    pairs = gpd.sjoin(hit[["project_key", "geometry"]], la_parishes, predicate="intersects")
    pairs = pairs[pairs.apply(
        lambda r: hit.loc[r.name, "geometry"].intersection(la_parishes.loc[r["index_right"], "geometry"]).area > 0,
        axis=1,
    )]
    hit["parishes"] = pairs.groupby(level=0)["NAME"].agg(lambda s: "; ".join(sorted(set(s))))

    # Several site projects with the exact same shape and size at different
    # places (TV-0092 to TV-0095: 17.45 ac each, 0.4 to 1.8 km apart) suggest a
    # standard footprint drawn around a structure's location, not its real
    # extent. The portal can caption these. Programs are left out: several
    # share the coastwide outline, which is expected and means nothing here.
    is_site = hit["footprint_scope"] == "site"
    shape = pd.Series(list(zip(hit.area.round(-1), hit.length.round())), index=hit.index)
    hit["template_footprint"] = is_site & shape.where(is_site).duplicated(keep=False) & shape.where(is_site).notna()
    return hit.sort_values(["footprint_scope", "external_id"], ascending=[False, True]).reset_index(drop=True)
