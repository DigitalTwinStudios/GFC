"""Build a stand-alone, public-safe demo of the web portal: CPRA mode only.

Copies only what the CPRA mode of web/index.html needs into a separate
folder (by default ../Solarmapping-demo, outside this repo so it can be its
own git repository with none of this repo's history, docs, notes or
pipeline code). web/index.html itself is left untouched: the private portal
keeps both modes and every basemap.

What the demo leaves out, and why:
  - The solar siting mode and all of its data. It depends on the parish
    zoning layer and the Assessor parcels, whose reuse terms are still
    unconfirmed (docs/sources.md), and it hasn't had DTS-lead sign-off.
  - The Esri satellite and topo basemaps. Their keyless
    server.arcgisonline.com URLs are the legacy services Esri asked apps to
    move off to comply with its terms. Only the OpenFreeMap streets
    basemap ships, with MapLibre's attribution control left on (credit to
    OpenFreeMap / OpenMapTiles / OpenStreetMap is required).
  - Build metadata in the manifest (git commit, uncommitted-changes flag),
    developer comments in the page, and visible references to internal
    files and question numbers.

Every text replacement must match exactly once, every data file the page
names must be shipped, and the result is scanned for leftover internal
references, so a change to web/index.html that this script doesn't know
about stops the build instead of slipping through.

Usage (from repo root, after src/build_projects.py):
    python src/build_demo_site.py [--out PATH]
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DEFAULT_OUT = ROOT.parent / "Solarmapping-demo"

# Files the CPRA mode loads (relative to web/). Nothing else is copied.
STATIC_FILES = [
    "parish_boundary_public.geojson",
    "municipal_limits_public.geojson",
    "projects/cpra/projects_public.geojson",
    "projects/cpra/projects_public.csv",
]
MANIFESTS = ["projects/cpra/manifest_public.json"]

# Files an earlier build of this script wrote that are no longer shipped.
# Removed from --out on every run so stale data can't linger there.
RETIRED_FILES = [
    "sites_public.geojson",
    "sites_public.csv",
    "solar_manifest_public.json",
    "study_area_public.geojson",
    "industrial_zoning_public.geojson",
    "fema_flood_zones_public.geojson",
    "nwi_wetlands_public.geojson",
]

# Manifest keys under "as_of" that describe the build machine, not the data.
AS_OF_DROP = {"git_sha", "git_dirty"}

# (old, new) pairs applied to index.html; each old must occur exactly once.
HTML_REPLACEMENTS = [
    # ── Wording: demo framing, no internal references ──────────────────────
    (
        'content="Gulf Futures Challenge Phase 2 prototype: solar siting screening and CPRA coastal projects in Iberia Parish. Draft, not for publication.">',
        'content="Gulf Futures Challenge Phase 2 demo: CPRA coastal protection and restoration projects in Iberia Parish. Draft prototype.">\n'
        '  <meta name="robots" content="noindex, nofollow">',
    ),
    (
        "<strong>Draft. Not cleared for publication.</strong> Every mode needs DTS-lead sign-off against its source terms (and, for solar, the adopted ordinance text) before this page is shared publicly.",
        "<strong>Demo prototype.</strong> Draft data for demonstration only, not an official CPRA or Iberia Parish product.",
    ),
    (
        "Gulf Futures Challenge Phase 2 (Energy Resilience) prototype. Solar results are a screening tool, not a legal determination.\n"
        "    CPRA project locations are generalized and not survey quality. Nothing on this page has been cleared for publication.",
        "Gulf Futures Challenge Phase 2 (Energy Resilience) prototype.\n"
        "    CPRA project locations are generalized and not survey quality. Draft data shown for demonstration only.",
    ),
    # Solar-only code below stays in the page but never runs (no solar mode);
    # its text is still cleaned so nothing internal ships in the source.
    (
        '[`Pipeline run ${a.run_date}`, a.git_sha ? `commit ${a.git_sha}${a.git_dirty ? " + uncommitted changes" : ""}` : null, m.kpi_note]',
        '[`Data as of ${a.run_date}`, m.kpi_note]',
    ),
    (
        '<div class="caption">Open question 9: the ordinance',
        '<div class="caption">Open question: the ordinance',
    ),
    (
        "per contiguous project? (brief question 2)",
        "per contiguous project?",
    ),
    (
        "does this include private helipads? (question 9)",
        "does this include private helipads?",
    ),
    (
        "doesn't reach incorporated cities. Not confirmed (question 8).",
        "doesn't reach incorporated cities. Not yet confirmed.",
    ),
    (
        "Full provenance, vintages and license notes are in the project's docs/sources.md.",
        "Publisher, vintage and terms of use for each layer.",
    ),
    # ── CPRA mode only ─────────────────────────────────────────────────────
    (
        '  solar: {\n'
        '    label: "Solar siting", icon: "sun", template: "screening",\n'
        '    manifest: "solar_manifest_public.json",\n'
        '    geojson: "sites_public.geojson", csv: "sites_public.csv", idField: "site_id",\n'
        '    camera: { center: [-91.83, 29.98], zoom: 10.2 },\n'
        '    contextLayers: ["parish", "munis", "industrial", "fema", "nwi"],\n'
        '    defaultContext: ["parish", "munis"],\n'
        '  },\n',
        "",
    ),
    (
        'contextLayers: ["parish", "munis", "solarFaint"],',
        'contextLayers: ["parish", "munis"],',
    ),
    (
        'mode: MODES[params.get("mode")] ? params.get("mode") : "solar",',
        'mode: "cpra",',
    ),
    (
        '  industrial: { label: "Industrial zoning (I-1/I-2)", layers: ["industrial-fill", "industrial-line"] },\n'
        '  fema:       { label: "FEMA flood zones (SFHA)", layers: ["fema-fill", "fema-line"], lazy: true },\n'
        '  nwi:        { label: "NWI wetlands", layers: ["nwi-fill", "nwi-line"], lazy: true },\n'
        '  solarFaint: { label: "Solar candidate sites (outline)", layers: ["solarfaint-line"], needs: "solar" },\n',
        "",
    ),
    (
        '  } else if (key === "industrial") {\n'
        '    addLazyGeoJSON("industrial", "industrial_zoning_public.geojson", key);\n'
        '    add({ id: "industrial-fill", type: "fill", source: "industrial", paint: { "fill-color": "#ff9900", "fill-opacity": 0.22 } });\n'
        '    add({ id: "industrial-line", type: "line", source: "industrial", paint: { "line-color": "#ff9900", "line-width": 1 } });\n'
        '  } else if (key === "fema") {\n'
        '    addLazyGeoJSON("fema", "fema_flood_zones_public.geojson", key);\n'
        '    add({ id: "fema-fill", type: "fill", source: "fema", paint: { "fill-color": "#3388ff", "fill-opacity": ["case", ["==", ["get", "SFHA_TF"], "T"], 0.3, 0.08] } });\n'
        '    add({ id: "fema-line", type: "line", source: "fema", paint: { "line-color": "#3388ff", "line-width": 0.5 } });\n'
        '  } else if (key === "nwi") {\n'
        '    addLazyGeoJSON("nwi", "nwi_wetlands_public.geojson", key);\n'
        '    add({ id: "nwi-fill", type: "fill", source: "nwi", paint: { "fill-color": "#00b8a9", "fill-opacity": 0.3 } });\n'
        '    add({ id: "nwi-line", type: "line", source: "nwi", paint: { "line-color": "#00b8a9", "line-width": 0.5 } });\n'
        '  } else if (key === "solarFaint") {\n'
        '    if (!map.getSource("sites")) {\n'
        '      map.addSource("sites", { type: "geojson", data: state.data.solar.geo, promoteId: "site_id" });\n'
        '    }\n'
        '    add({ id: "solarfaint-line", type: "line", source: "sites", paint: { "line-color": "#ffcc33", "line-width": 1, "line-opacity": 0.8 } });\n'
        '  }\n',
        "  }\n",
    ),
    # ── Streets basemap only ───────────────────────────────────────────────
    (
        '        satellite: { type: "raster", tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"], tileSize: 256, attribution: "Esri, Maxar, Earthstar Geographics" },\n'
        '        topo: { type: "raster", tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}"], tileSize: 256, attribution: "Esri, HERE, Garmin, FAO, NOAA, USGS, EPA, NPS, USFWS" },\n',
        "",
    ),
    (
        '        { id: "satellite", type: "raster", source: "satellite" },\n'
        '        { id: "topo", type: "raster", source: "topo", layout: { visibility: "none" } },\n'
        '        ...ofm.layers.map((l) => ({ ...l, layout: { ...l.layout, visibility: "none" } })),\n',
        "        ...ofm.layers,\n",
    ),
    (
        '  map.addControl(new BasemapToggleControl(ofmIds), "top-left");\n'
        "  wireBasemapWatchdog();\n",
        "",
    ),
]

# Strings that must not survive into the demo page or data.
FORBIDDEN = [
    "TODO", "docs/", "sources.md", "handoff", "CLAUDE", "chatcontext",
    "git_sha", "git_dirty", "GRIIDC", "question 8", "question 9", "brief question",
    "DTS-lead", "arcgisonline", *RETIRED_FILES,
]

README = """\
# GFC Phase 2 — Iberia Parish coastal projects (demo)

Interactive demo of a Gulf Futures Challenge Phase 2 (Energy Resilience)
prototype for Iberia Parish, Louisiana. It maps the coastal protection and
restoration projects in the parish from Louisiana CPRA's Coastal
Information Management System (CIMS), with filters by project type,
status, program and sponsor.

**Draft data for demonstration only**, not an official CPRA or Iberia
Parish product. CPRA project locations are generalized and not survey
quality.

## Run locally

Any static file server works, e.g.:

    python3 -m http.server 8000

then open http://localhost:8000.

## Data credits

- **Coastal projects:** Coastal Protection and Restoration Authority (CPRA)
  of Louisiana, CPRA Projects layer, Coastal Information Management System
  (CIMS), https://cims.coastal.la.gov. CPRA asks to be credited and gives
  no warranty of accuracy.
- **Parish and municipal limits:** US Census Bureau TIGER/Line.
- **Basemap:** [OpenFreeMap](https://openfreemap.org)
  [© OpenMapTiles](https://www.openmaptiles.org/), data
  [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
"""


def strip_comments(html: str) -> str:
    """Drop CSS /* */ comments and JS // comments from the page."""
    head, sep, rest = html.partition("<script>\n")
    if not sep:
        raise SystemExit("index.html: inline <script> block not found")
    script, sep2, tail = rest.partition("</script>")
    head = re.sub(r"[ \t]*/\*.*?\*/", "", head, flags=re.S)
    script = re.sub(r"^[ \t]*//.*\n", "", script, flags=re.M)   # whole-line comments
    script = re.sub(r"[ \t]+// .*$", "", script, flags=re.M)     # trailing comments
    return head + sep + script + sep2 + tail


def build_html() -> str:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for old, new in HTML_REPLACEMENTS:
        n = html.count(old)
        if n != 1:
            raise SystemExit(f"index.html: expected 1 match, found {n}: {old[:70]!r}")
        html = html.replace(old, new)
    return strip_comments(html)


def build_manifest(rel: str) -> str:
    m = json.loads((WEB / rel).read_text(encoding="utf-8"))
    for k in AS_OF_DROP:
        m.get("as_of", {}).pop(k, None)
    return json.dumps(m, indent=2)


def check(name: str, text: str) -> None:
    hits = [s for s in FORBIDDEN if s in text]
    if hits:
        raise SystemExit(f"{name}: internal or retired references left in demo output: {hits}")


def check_page_files(html: str, shipped: set[str]) -> None:
    """Every local data file the page names must be in the demo."""
    named = set(re.findall(r'"([\w/]+_public\.(?:geojson|csv|json))"', html))
    missing = named - shipped
    if missing:
        raise SystemExit(f"index.html names data files the demo doesn't ship: {sorted(missing)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    out: Path = ap.parse_args().out.resolve()
    if out == ROOT or ROOT in out.parents:
        raise SystemExit(f"--out must be outside this repo: {out}")

    generated = {
        "index.html": build_html(),
        **{rel: build_manifest(rel) for rel in MANIFESTS},
        "README.md": README,
        ".nojekyll": "",
    }
    for name, text in generated.items():
        check(name, text)
    check_page_files(generated["index.html"], {*generated, *STATIC_FILES})

    # Touch only files this script owns; leave .git/ and anything else alone.
    for rel in RETIRED_FILES:
        (out / rel).unlink(missing_ok=True)
    for rel in [*generated, *STATIC_FILES]:
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if rel in generated:
            dest.write_text(generated[rel], encoding="utf-8")
        else:
            shutil.copyfile(WEB / rel, dest)

    files = [p for p in out.rglob("*") if p.is_file() and ".git" not in p.parts]
    total = sum(p.stat().st_size for p in files)
    print(f"Demo site written to {out} ({total / 1e6:.1f} MB, {len(files)} files)")


if __name__ == "__main__":
    main()
