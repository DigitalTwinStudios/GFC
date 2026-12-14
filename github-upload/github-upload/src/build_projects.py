"""Build the portal's project-tracker collections (non-solar map modes).

Separate from src/main.py so the solar pipeline's runtime and outputs don't
change. Reads data/raw/, writes data/out/ and web/projects/<collection>/.

    python src/build_projects.py            # every collection (today: cpra)
    python src/build_projects.py cpra

See docs/design/portal-design.md for the mode design and docs/sources.md
for each collection's provenance.
"""
import sys

from projects import cpra, export
from siting import boundaries


def build_cpra() -> None:
    projects = cpra.load_projects()
    iberia = boundaries.load_parish()
    local = cpra.select_parish(projects, iberia, cpra.load_louisiana_parishes())
    manifest = export.export_cpra(local, iberia)

    print(f"CPRA projects coastwide (one row per project ID): {len(projects)}")
    print(f"Overlapping Iberia Parish: {len(local)}")
    for kpi in manifest["kpis"]:
        print(f"  {kpi['label']}: {kpi['value']}")
    print(f"  same-shape template footprints: {', '.join(manifest['template_footprint_projects']) or 'none'}")
    print(f"Data built {manifest['as_of']['data_built']}, retrieved {manifest['as_of']['retrieved']}")
    print(f"Wrote {export.OUT_GPKG} and {export.WEB_DIR}/")


COLLECTIONS = {"cpra": build_cpra}


def main(argv: list[str]) -> None:
    names = argv or list(COLLECTIONS)
    unknown = set(names) - set(COLLECTIONS)
    if unknown:
        sys.exit(f"unknown collection(s): {', '.join(sorted(unknown))}. Known: {', '.join(COLLECTIONS)}")
    for name in names:
        COLLECTIONS[name]()


if __name__ == "__main__":
    main(sys.argv[1:])
