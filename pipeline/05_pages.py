"""Build the per-year shape files needed by the GitHub Pages web app."""

import importlib
import json
import sys
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "data" / "processed" / "cartograms"
OUTLINES_FILE = ROOT / "data" / "raw" / "ne_110m_admin_0_countries.geojson"
WEB_DATA = ROOT / "web" / "data"
SHAPE_DIR = WEB_DATA / "shapes"
PIPELINE_DIR = ROOT / "pipeline"


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


def main():
    if not CACHE_DIR.exists():
        raise FileNotFoundError("Missing cartogram cache directory: {}".format(CACHE_DIR))

    index = defaultdict(dict)
    cache_files = sorted(CACHE_DIR.glob("*.json"))
    if not cache_files:
        raise FileNotFoundError("No cartogram cache files found in {}".format(CACHE_DIR))

    sys.path.insert(0, str(PIPELINE_DIR))
    cartogram = importlib.import_module("03_cartogram")
    outlines = cartogram.Outlines(OUTLINES_FILE)
    write_json(
        SHAPE_DIR / "land.json",
        outlines.as_dict(outlines.points),
    )

    for cache_file in cache_files:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        measure = cached.get("measure")
        year = cached.get("year")
        shapes = cached.get("shapes")
        if not isinstance(measure, str) or not isinstance(year, int):
            raise ValueError("Invalid measure/year in {}".format(cache_file))
        if not isinstance(shapes, dict):
            raise ValueError("Invalid shapes in {}".format(cache_file))

        filename = "{}-{}.json".format(measure, year)
        if cache_file.name != filename:
            raise ValueError(
                "{} does not match internal measure/year".format(cache_file)
            )

        write_json(SHAPE_DIR / filename, shapes)
        index[measure][str(year)] = "data/shapes/" + filename

    shapes_index = {
        "measures": {
            measure: {
                year: index[measure][year]
                for year in sorted(index[measure], key=int)
            }
            for measure in sorted(index)
        }
    }
    write_json(WEB_DATA / "shapes.json", shapes_index)
    (ROOT / "web" / ".nojekyll").touch()
    print(
        "Built land.json and {} per-year shape files for GitHub Pages".format(
            len(cache_files)
        )
    )


if __name__ == "__main__":
    main()
