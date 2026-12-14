"""Split eligible land into candidate sites and tag each by size tier.

Sites are split along Iberia Parish Assessor parcel lines (May 2024,
external_data.fetch_parcels) — one site per contiguous piece of eligible
land inside one parcel. Whether the 50-acre floor applies per parcel or per
multi-parcel project is still open (docs/sources.md, brief question 2), so
each site also carries the acreage of the whole contiguous eligible cluster
it sits in (`cluster_*`): the tier is the per-parcel reading, the cluster
columns let a human apply the per-project one.

PLSS sections (from the FEMA NFHL download) were the free stand-in before
parcels existed. They're kept loadable here, unused by main.py, in case the
parcel source has to be dropped — `split_into_sites(eligible,
load_plss_sections(), "plss_id", "plss_section_proxy", "unsurveyed")`.
"""
import geopandas as gpd
from shapely.geometry import MultiPolygon, Polygon

from . import config


def load_plss_sections() -> gpd.GeoDataFrame:
    plss = gpd.read_file(config.RAW / "iberiaparishfemaflood" / "S_PLSS_AR.shp").to_crs(config.CRS)
    plss["plss_id"] = plss["RANGE"].astype(str) + "-" + plss["TWP"].astype(str) + "-" + plss["SECT_NO"].astype(str)
    # NP/NP rows are unsurveyed marsh/water (one runs 296k+ acres) — splitting
    # on them wouldn't help, so leave that land ungridded rather than keep a
    # phantom "section" that isn't one.
    return plss[(plss["RANGE"] != "NP") & (plss["TWP"] != "NP")][["plss_id", "geometry"]]


def prepare_parcels(parcels: gpd.GeoDataFrame, eligible: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Assessor parcels touching eligible land, made valid and non-overlapping.

    85 of the 42,610 source polygons are invalid, and a few overlap
    (~62 acres parish-wide) — left as-is, the overlay would hand the same
    land to two sites. Overlaps go to the parcel whose ID sorts first, an
    arbitrary but deterministic tie-break. The many rows that share an
    ASSNUM are separate pieces of one assessment, not duplicates.
    """
    p = parcels[parcels.intersects(eligible.union_all())].copy()
    p["geometry"] = p.make_valid().apply(_polygonal)
    p = p[~p.geometry.is_empty].rename(columns={"ASSNUM": "parcel_id"})
    p = p.sort_values("parcel_id").reset_index(drop=True)

    left, right = p.sindex.query(p.geometry, predicate="intersects")
    for i, j in zip(left, right):
        if i < j:
            p.at[j, "geometry"] = _polygonal(p.at[j, "geometry"].difference(p.at[i, "geometry"]))
    return p[~p.geometry.is_empty][["parcel_id", "geometry"]]


def _polygonal(geom):
    """Polygon parts only — make_valid/difference can leave stray lines/points."""
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    parts = [g for g in getattr(geom, "geoms", []) if isinstance(g, (Polygon, MultiPolygon))]
    return MultiPolygon([q for g in parts for q in getattr(g, "geoms", [g])])


def split_into_sites(
    eligible: gpd.GeoDataFrame,
    divisions: gpd.GeoDataFrame,
    id_col: str = "parcel_id",
    method: str = "assessor_parcel",
    unmatched: str = "unparceled",
) -> tuple[gpd.GeoDataFrame, int]:
    """Explode eligible land into individual site polygons along division lines.

    Eligible land outside every division (between parcels — mostly road
    rights-of-way) keeps `unmatched` as its ID rather than being dropped.
    Returns (sites, sliver_count_dropped).
    """
    split = eligible.overlay(divisions, how="identity")
    split[id_col] = split[id_col].fillna(unmatched)

    sites = split.explode(index_parts=False).reset_index(drop=True)
    sites["site_split_method"] = method
    sites["acres"] = sites.area / config.ACRE_M2

    # Drop sliver artifacts from the overlay (sub-0.1-acre slices along
    # parcel/setback boundaries) — pure geometry noise, nowhere near the
    # 50-acre floor.
    n_slivers = int((sites["acres"] < config.SLIVER_ACRES).sum())
    sites = sites[sites["acres"] >= config.SLIVER_ACRES]

    # Row key joining the attribute CSV back to the GeoJSON. Sorted by
    # division then size so IDs don't depend on overlay output order, but
    # they still renumber whenever the inputs or rules change — a key
    # within one release, not a permanent identifier.
    sites = sites.sort_values([id_col, "acres"], ascending=[True, False]).reset_index(drop=True)
    sites.insert(0, "site_id", [f"S{i:04d}" for i in range(1, len(sites) + 1)])
    return _add_clusters(sites, eligible, id_col, unmatched), n_slivers


def _add_clusters(
    sites: gpd.GeoDataFrame, eligible: gpd.GeoDataFrame, id_col: str, unmatched: str
) -> gpd.GeoDataFrame:
    """Tag each site with the contiguous eligible-land cluster it belongs to.

    A cluster is one connected piece of eligible land regardless of parcel
    lines — what a multi-parcel project could assemble (Sec. 120-1(e)(7)(q)).
    cluster_acres sums its member sites, so it matches `acres` exactly.
    """
    clusters = gpd.GeoDataFrame(geometry=[eligible.union_all()], crs=config.CRS).explode(index_parts=False)
    clusters = clusters.reset_index(drop=True)
    clusters["cluster_idx"] = clusters.index

    points = gpd.GeoDataFrame(geometry=sites.representative_point(), crs=config.CRS)
    idx = points.sjoin(clusters, predicate="within", how="left")["cluster_idx"]
    sites["cluster_id"] = idx.groupby(level=0).first()

    # cluster_parcels counts real divisions only, not the unmatched strips.
    divisions = sites[id_col].where(sites[id_col] != unmatched)
    totals = sites.assign(_div=divisions).groupby("cluster_id").agg(
        cluster_acres=("acres", "sum"), cluster_parcels=("_div", "nunique")
    )
    # Number clusters largest first so C0001 is the biggest assemblable block.
    order = totals.sort_values("cluster_acres", ascending=False).index
    names = {c: f"C{i:04d}" for i, c in enumerate(order, start=1)}
    sites = sites.join(totals, on="cluster_id")
    sites["cluster_id"] = sites["cluster_id"].map(names)
    return sites


def tag_tiers(sites: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Sec. 120-1(f)(1) 50-acre parish minimum; Act 279 Sec. 1143 75-acre state permit threshold.

    Tiered on the site's own (per-parcel) acreage; see cluster_acres for
    the per-project reading.
    """
    sites["tier"] = "below parish minimum"
    sites.loc[sites["acres"] >= config.PARISH_MINIMUM_ACRES, "tier"] = "meets parish minimum"
    sites.loc[sites["acres"] >= config.STATE_PERMIT_ACRES, "tier"] = "parish minimum plus state permit"
    return sites
