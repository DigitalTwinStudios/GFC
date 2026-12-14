"""Iberia Parish solar siting pipeline.

Reads data/raw/, writes data/out/ and web/*.geojson. Run from anywhere:

    python src/main.py

See docs/sources.md for the legal citations and open questions behind every
rule encoded here.
"""
import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from siting import boundaries, config, external_data, flags, raster, web_export, zoning
from siting import sites as sites_step

ACRE_M2 = config.ACRE_M2


def main() -> None:
    config.OUT.mkdir(parents=True, exist_ok=True)

    # --- Boundaries ---
    iberia = boundaries.load_parish()
    munis = boundaries.build_municipal_limits(iberia)
    study = boundaries.build_study_area(iberia, munis)
    munis.to_file(config.OUT / "municipal_limits.gpkg", driver="GPKG")
    study.to_file(config.OUT / "study_area.gpkg", driver="GPKG")

    print("Municipalities found:", munis["NAME"].tolist())
    print(f"Full parish acres: {iberia.area.sum() / ACRE_M2:,.1f}")
    print(f"Study area acres (unincorporated): {study.area.sum() / ACRE_M2:,.1f}")

    # --- External data (fetched early: the airport exclusion below needs
    # it before eligible land is final) ---
    buildings = external_data.fetch_buildings(iberia)
    airports = external_data.fetch_airports()
    waterways = external_data.fetch_waterways(iberia)
    parcels = external_data.fetch_parcels()
    named = sum(1 for ident in external_data.NAMED_AIRPORTS if (airports["IDENT"] == ident).any())
    print(f"Building footprints in parish (occupied-structures proxy): {len(buildings)}")
    print(f"FAA airports/airstrips/helipads near the parish: {len(airports)} "
          f"(includes {named} named in Sec. 120-1(f)(17): "
          f"{', '.join(external_data.NAMED_AIRPORTS.values())})")
    print(f"Natural/navigable waterways in the parish (NHD StreamRiver + CanalDitch): {len(waterways)}")
    print(f"Assessor parcels (May 2024, parcel IDs only): {len(parcels)}")

    # --- Industrial zoning gate + structures setback ---
    zoning_layer = zoning.load_zoning()
    industrial = zoning.split_industrial_by_ordinance_date(zoning_layer)
    print(f"Industrial-zoned parcels: {len(industrial.all)} "
          f"({len(industrial.pre)} pre-ordinance -> 300ft setback, "
          f"{len(industrial.post)} post-ordinance -> half-mile setback)")

    eligible = zoning.build_eligible_land(industrial, study, buildings)
    eligible, excluded_acres = zoning.exclude_airport_parcel(eligible, zoning_layer, airports)
    if excluded_acres:
        print(f"Excluded Acadiana Regional Airport parcel: {excluded_acres:,.1f} acres")

    eligible, waterway_excluded_acres = zoning.exclude_waterway_setback(eligible, waterways)
    print(f"Excluded waterway setback (Sec. 120-1(f)(4)(c), 50 ft): {waterway_excluded_acres:,.1f} acres")

    industrial_in_study = study.overlay(
        gpd.GeoDataFrame(geometry=[industrial.all.union_all()], crs=config.CRS),
        how="intersection",
    )
    print(f"Industrial-zoned (unincorporated) acres: {industrial_in_study.area.sum() / ACRE_M2:,.1f}")
    print(f"Eligible acres (industrial zoning + structures + waterway setbacks applied): "
          f"{eligible.area.sum() / ACRE_M2:,.1f}")

    _save_eligibility_overview(study, industrial_in_study, eligible)

    # --- Split into candidate sites, tag tiers ---
    # PLSS sections are no longer the splitter (see sites.py's docstring to
    # switch back) — real parcel lines replace that proxy.
    parcels_on_eligible = sites_step.prepare_parcels(parcels, eligible)
    sites, n_slivers = sites_step.split_into_sites(eligible, parcels_on_eligible)
    sites = sites_step.tag_tiers(sites)
    print(f"Dropped {n_slivers} sliver polygons under {config.SLIVER_ACRES} acres")
    print(f"Total sites: {len(sites)} across {sites.loc[sites['parcel_id'] != 'unparceled', 'parcel_id'].nunique()} parcels "
          f"({(sites['parcel_id'] == 'unparceled').sum()} unparceled strips, "
          f"{sites.loc[sites['parcel_id'] == 'unparceled', 'acres'].sum():,.1f} acres)")
    clusters = sites.drop_duplicates("cluster_id")
    print(f"Contiguous eligible clusters: {len(clusters)} "
          f"({(clusters['cluster_acres'] >= config.PARISH_MINIMUM_ACRES).sum()} of them >= "
          f"{config.PARISH_MINIMUM_ACRES} acres)")
    print(sites["tier"].value_counts())
    print(f"Largest site: {sites['acres'].max():,.1f} acres — smallest: {sites['acres'].min():,.1f} acres")
    print(f"Sites under 1 acre: {(sites['acres'] < 1).sum()}")

    # --- Constraint flags (attributes, not exclusions) ---
    fema, sfha = flags.load_fema_sfha()
    nwi = flags.load_nwi_wetlands(iberia)
    sites = flags.add_pct_overlap_flags(sites, sfha, nwi)
    sites = flags.add_airport_distance_flag(sites, airports)

    print(sites[["parcel_id", "acres", "tier", "setback_regime", "pct_fema_sfha", "pct_nwi_wetlands",
                 "dist_nearest_airport_nm", "within_5nm_airport"]])
    print(sites["setback_regime"].value_counts())

    sites.to_file(config.OUT / "sites.gpkg", driver="GPKG")

    # --- Clip the CPRA flood-depth raster ---
    raw_bytes, clipped_bytes = raster.clip_cpra_raster(iberia)
    print(f"CPRA raster clipped: {raw_bytes / 1e6:,.1f} MB -> {clipped_bytes / 1e6:,.1f} MB")

    # --- Public web export ---
    web_export.export_public_layers(sites, study, munis, industrial.all, fema, nwi, iberia)
    print("Wrote web/*.geojson: sites, study_area, municipal_limits, industrial_zoning, "
          "fema_flood_zones, nwi_wetlands, parish_boundary; web/sites_public.csv; "
          "web/solar_manifest_public.json")


def _save_eligibility_overview(study, industrial_in_study, eligible) -> None:
    """Diagnostic map: study area, industrial zoning, and what's left after
    the setback. Saved to a file rather than plt.show() — this runs
    headless, and a saved PNG is a more useful artifact than a GUI call
    that just warns under a non-interactive backend."""
    fig, ax = plt.subplots(figsize=(10, 10))
    study.plot(ax=ax, color="lightgray", edgecolor="black", label="Study area (unincorporated)")
    industrial_in_study.plot(ax=ax, color="orange", alpha=0.4, label="Industrial-zoned (I-1/I-2)")
    eligible.plot(ax=ax, color="green", alpha=0.6, label="Eligible land")
    ax.legend()
    ax.set_title("Iberia Parish: eligible land (industrial zoning + structures + waterway setbacks)")
    fig.savefig(config.OUT / "eligibility_overview.png", dpi=120, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
