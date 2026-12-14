# Iberia Parish Solar Siting

Gulf Futures Challenge Phase 2, Energy Resilience pillar. A screening layer
showing which unincorporated land in Iberia Parish, Louisiana appears to meet
the local and state rules for a utility-scale solar power plant.

**This is a screening tool, not a legal determination.** It shows where land
*appears* to meet the rules encoded below — actual permitting is a separate
process through the parish and the state.

## What it does

1. Builds the unincorporated study area (parish boundary minus municipal
   limits).
2. Filters to land zoned industrial (I-1/I-2) — Iberia Parish Code of
   Ordinances, Chapter 120, Sec. 120-1(f)(4)(b) requires solar power plants
   to sit on industrial-zoned property.
3. Applies the setback from residential property lines, places of worship,
   and occupied structures (approximated with Microsoft building
   footprints, since no parcel or places-of-worship data is available):
   300 ft for land already zoned industrial as of the ordinance's
   enactment (2025-07-23), or the full half-mile for land zoned
   industrial afterward.
4. Splits the remaining eligible land into candidate sites along PLSS
   section lines (a free proxy for real parcel boundaries).
5. Tags each site with its acreage tier (50-acre parish minimum, 75-acre
   state permit threshold) and non-exclusionary constraint flags (percent
   overlap with FEMA flood zones and NWI wetlands).
6. Exports a public, ownerless GeoJSON set for the `web/` MapLibre portal
   prototype.

A second build (`src/build_projects.py`) produces the portal's CPRA coastal
projects mode.

## Directory layout

```
Solarmapping/
  README.md
  requirements.txt        pinned Python dependencies
  src/
    main.py                the solar siting pipeline — reads data/raw, writes data/out and web/
    siting/                one module per pipeline stage
    build_projects.py      the portal's CPRA projects mode
    projects/              CPRA loading and public export
    build_demo_site.py     stand-alone CPRA-only demo build
  index.html               redirects to web/ (GitHub Pages entry point)
  web/
    index.html             MapLibre portal prototype
    *_public.*, projects/  the portal's data layers
  tests/                   pytest checks against the ordinance rules and the public export
```

Input data (`data/raw/`) and pipeline outputs (`data/out/`) are not in this
repository. The portal's generated web layers (`web/*_public.*`,
`web/projects/`) are, so the map runs straight from GitHub Pages.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`data/raw/` needs to be populated before the first run: parish zoning
(Iberia Parish Planning & Zoning), FEMA NFHL flood zones, TIGER/Line 2025
places and counties, the NWI Louisiana wetlands geopackage, and the CPRA
2023 Master Plan flood-depth raster. Building footprints and FAA airport
points are fetched by `src/siting/external_data.py` and cached to
`data/out/`.

## Running

```bash
python src/main.py            # solar siting pipeline, 2–3 minutes
python src/build_projects.py  # CPRA projects mode
python -m pytest tests/ -q
```

The tests read whatever's currently in `data/out/` and `web/`, so rerun the
pipeline first after any change.

## Viewing the map

On GitHub Pages, the repository root redirects to `web/`. Locally:

```bash
python -m http.server 8420 --directory web
```

then open `http://localhost:8420/`. Everything in `data/out/` is in
EPSG:26915 (NAD83 UTM 15N, meters) and opens directly in QGIS.
