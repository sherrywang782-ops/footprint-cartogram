"""Combine cleaned values and cached cartograms into web-ready JSON files.

The exporter has three outputs:

    values.json   - country figures by measure/year
    shapes.json   - small index of per-measure/year shape-file paths
    metadata.json - labels, units, years, notes, and sources for map controls

The current map does not load these files yet. The intended future map flow
is to fetch metadata.json for buttons/slider ranges, values.json for figures,
and shapes.json for SVG paths.
"""

import csv
import json
from collections import defaultdict
from pathlib import Path


# Resolve inputs and outputs relative to the repository.
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "processed"
WEB_DATA = ROOT / "web" / "data"
SHAPE_DIR = WEB_DATA / "shapes"
COUNTRIES_FILE = DATA / "countries.csv"
CACHE_DIR = DATA / "cartograms"

# Exact shared CSV columns. Export should stop if cleaning changes the contract.
COUNTRY_COLUMNS = ("iso3", "year", "measure", "value", "unit", "source")

# Human-facing labels and notes. New measures fall back to a title-cased
# label, their CSV unit, and an empty note.
MEASURE_INFO = {
    "population": (
        "Population",
        "People living in each country.",
    ),
    "greenhouse_gases": (
        "Greenhouse gases",
        "Includes land-use emissions; negative values are retained.",
    ),
    "cumulative_co2": (
        "All-time carbon (CO2)",
        "Cumulative fossil and industrial CO2.",
    ),
    "consumption_co2": (
        "Consumption carbon",
        "Emissions assigned to the countries consuming the goods.",
    ),
    "ecological_footprint": (
        "Ecological footprint",
        "Consumption footprint converted from per-person values to totals.",
    ),
    "waste_generated": (
        "Waste produced",
        "Municipal solid waste generation; source values are numeric.",
    ),
}


def write_json(path, data):
    """Write compact UTF-8 JSON, creating the parent directory if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


def load_values():
    """Read countries.csv into values and metadata-row structures."""
    values = defaultdict(lambda: defaultdict(dict))
    metadata_rows = defaultdict(list)
    expected_pairs = set()

    with COUNTRIES_FILE.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != COUNTRY_COLUMNS:
            raise ValueError(
                "countries.csv columns must be: {}".format(
                    ", ".join(COUNTRY_COLUMNS)
                )
            )

        # Each CSV row becomes a value at values[measure][year][iso3].
        # Empty CSV values become None, which JSON writes as null.
        for row in reader:
            measure = row["measure"].strip()
            iso3 = row["iso3"].strip()
            year = int(row["year"])
            value = float(row["value"]) if row["value"].strip() else None
            values[measure][year][iso3] = value
            metadata_rows[measure].append(row)
            expected_pairs.add((measure, year))

    return values, metadata_rows, expected_pairs


def build_metadata(metadata_rows):
    """Build one metadata object per measure for future map controls."""
    metadata = []
    for measure, rows in sorted(metadata_rows.items()):
        # A known measure supplies its human label and note. An unknown measure
        # uses a title-cased fallback label and an empty note.
        label, note = MEASURE_INFO.get(
            measure,
            (measure.replace("_", " ").title(), ""),
        )

        # Units/sources are collected from rows rather than hard-coded. If a
        # future source has multiple units, metadata exposes the first sorted
        # unit and all source names; the map can then decide how to present it.
        units = sorted({row["unit"].strip() for row in rows if row["unit"].strip()})
        sources = sorted({
            row["source"].strip() for row in rows if row["source"].strip()
        })
        years = sorted({int(row["year"]) for row in rows})

        metadata.append({
            "id": measure,
            "label": label,
            "unit": units[0] if units else "",
            "years": years,
            "note": note,
            "source": "; ".join(sources),
        })
    return metadata


def load_shapes(expected_pairs):
    """Write per-year shape files and return a small shapes.json index."""
    index = defaultdict(dict)
    found_pairs = set()

    if not CACHE_DIR.exists():
        raise FileNotFoundError(
            "Missing cartogram cache directory: {}".format(CACHE_DIR)
        )

    # Cache filenames are expected to be <measure>-<year>.json. The file's
    # internal measure/year fields are authoritative and checked against it.
    for cache_file in sorted(CACHE_DIR.glob("*.json")):
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(
                "Could not read cartogram cache {}: {}".format(cache_file, error)
            ) from error

        if not isinstance(cached, dict):
            raise ValueError(
                "Cartogram cache {} is not a JSON object".format(cache_file)
            )
        measure = cached.get("measure")
        year = cached.get("year")
        shape_data = cached.get("shapes")
        if not isinstance(measure, str) or not isinstance(year, int):
            raise ValueError(
                "Cartogram cache {} has invalid measure/year".format(cache_file)
            )
        if not isinstance(shape_data, dict):
            raise ValueError(
                "Cartogram cache {} has invalid shapes".format(cache_file)
            )

        # A cache file named population-2023.json must contain the matching
        # measure/year fields; mismatched metadata is a hard export error.
        expected_name = "{}-{}.json".format(measure, year)
        if cache_file.name != expected_name:
            raise ValueError(
                "Cartogram cache filename {} does not match internal "
                "{}".format(cache_file.name, expected_name)
            )

        pair = (measure, year)
        if pair in found_pairs:
            raise ValueError(
                "Duplicate cartogram cache for {}-{}".format(measure, year)
            )
        found_pairs.add(pair)
        # Write one selected-year file. The browser fetches only this file
        # instead of parsing the full combined 2.8 GB shape collection.
        filename = "{}-{}.json".format(measure, year)
        write_json(SHAPE_DIR / filename, shape_data)
        index[measure][str(year)] = "data/shapes/" + filename

    # Export must not silently omit a measure/year that exists in countries.csv.
    missing = expected_pairs - found_pairs
    if missing:
        raise ValueError(
            "Missing cartogram caches for: {}".format(
                ", ".join(
                    "{}-{}".format(measure, year)
                    for measure, year in sorted(missing)
                )
            )
        )

    # Extra caches are allowed because an old cleaned measure/year may remain
    # after a source change. They are not exported unless CSV has that pair.
    extra = found_pairs - expected_pairs
    if extra:
        print(
            "WARNING: ignoring extra cartogram caches for: {}".format(
                ", ".join(
                    "{}-{}".format(measure, year)
                    for measure, year in sorted(extra)
                )
            )
        )

    return {
        "measures": {
            measure: {
                year: index[measure][year]
                for year in sorted(index[measure], key=int)
            }
            for measure in sorted(index)
            if any(
                (measure, int(year)) in expected_pairs
                for year in index[measure]
            )
        }
    }


def main():
    """Read cleaned data/caches and write the three web JSON files."""
    if not COUNTRIES_FILE.exists():
        raise FileNotFoundError(
            "Missing cleaned table: {}".format(COUNTRIES_FILE)
        )

    values, metadata_rows, expected_pairs = load_values()
    metadata = build_metadata(metadata_rows)
    shapes_index = load_shapes(expected_pairs)

    # Convert defaultdicts to ordinary dictionaries before JSON serialization.
    # Year keys become strings because JSON object keys must be strings.
    values_json = {
        measure: {
            str(year): countries
            for year, countries in sorted(years.items())
        }
        for measure, years in sorted(values.items())
    }

    WEB_DATA.mkdir(parents=True, exist_ok=True)
    write_json(WEB_DATA / "values.json", values_json)
    write_json(WEB_DATA / "shapes.json", shapes_index)
    write_json(WEB_DATA / "metadata.json", {"measures": metadata})
    print("Exported values, shapes, and metadata to {}".format(WEB_DATA))


if __name__ == "__main__":
    main()
