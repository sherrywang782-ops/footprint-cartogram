"""Normalize every raw source into one shared countries.csv table.

Cleaning is a source adapter stage. It reads each source with its own rules,
then writes the same six-column shape for every observation. Validation is a
separate stage and decides whether the cleaned table is safe to use.
"""

import csv
import re
import unicodedata
from pathlib import Path

from openpyxl import load_workbook


# Locate raw inputs and processed outputs relative to the repository, so the
# script works from any current directory.
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
COUNTRIES_FILE = PROCESSED / "countries.csv"
LOOKUP_FILE = PROCESSED / "country_lookup.csv"

# Every source row must use this exact column contract.
COLUMNS = ("iso3", "year", "measure", "value", "unit", "source")
OWID_FILE = RAW / "owid_co2.xlsx"
GFN_FILE = RAW / "NFBA 2026 Public Data Package_r1.2.xlsx"
WASTE_FILE = RAW / "WB_WAW.csv"

# OWID field -> normalized measure name and output unit.
OWID_MEASURES = {
    "population": ("population", "people"),
    "greenhouse_gases": ("total_ghg", "million tonnes CO2e"),
    "cumulative_co2": ("cumulative_co2", "million tonnes CO2"),
    "consumption_co2": ("consumption_co2", "million tonnes CO2"),
}

# GFN's country-results sheet includes report totals, regions, income groups,
# headings, and footnotes. These names must never become country observations.
AGGREGATE_COUNTRIES = {
    "world",
    "filtered total of all countries",
    "africa",
    "asia",
    "europe",
    "north america",
    "south america",
    "oceania",
    "country",
    "asia pacific",
    "central america caribbean",
    "eu",
    "middle east central asia",
    "other europe",
    "low income li",
    "lower middle income lm",
    "upper middle income um",
    "high income hi",
}

# GFN identifies countries by name. These aliases translate GFN/OWID naming
# variants to ISO3 codes; normalize_name is applied to both sides at runtime.
RAW_ALIASES = {
    "united states of america": "USA",
    "dem. rep. congo": "COD",
    "democratic republic of the congo": "COD",
    "congo": "COG",
    "republic of the congo": "COG",
    "cote d'ivoire": "CIV",
    "ivory coast": "CIV",
    "russia": "RUS",
    "south korea": "KOR",
    "north korea": "PRK",
    "laos": "LAO",
    "syria": "SYR",
    "tanzania": "TZA",
    "venezuela": "VEN",
    "bolivia": "BOL",
    "moldova": "MDA",
    "palestine": "PSE",
    "swaziland": "SWZ",
    "congo, democratic republic of": "COD",
    "korea, republic of": "KOR",
    "russian federation": "RUS",
    "syrian arab republic": "SYR",
    "tanzania, united republic of": "TZA",
    "venezuela, bolivarian republic of": "VEN",
    "lao people's democratic republic": "LAO",
    "viet nam": "VNM",
    "türkiye": "TUR",
    "czech republic": "CZE",
    "republic of north macedonia": "MKD",
    "state of palestine": "PSE",
    "timor-leste": "TLS",
}


def normalize_name(name):
    """Normalize accents, punctuation, spacing, and case for name matching."""
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


# Normalize aliases once, after the name-normalization helper exists.
ALIASES = {normalize_name(name): iso3 for name, iso3 in RAW_ALIASES.items()}


def number_or_empty(value):
    """Convert numeric source text to float; preserve missing cells as empty."""
    if value is None or str(value).strip() in ("", "NA", "N/A", "NaN", "..", "-"):
        return ""
    try:
        return float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Expected a numeric source value, got {!r}".format(value)
        ) from error


def iso3_for(name, lookup):
    """Resolve a GFN country name through aliases or the OWID name lookup."""
    normalized = normalize_name(name)
    if normalized in ALIASES:
        return ALIASES[normalized]
    return next(
        (
            iso3
            for known_name, iso3 in lookup.items()
            if normalize_name(known_name) == normalized
        ),
        "",
    )


def write_outputs(rows, name_lookup):
    """Write the shared countries table and GFN name-to-ISO3 lookup file."""
    # Create the processed directory only when output is actually requested.
    PROCESSED.mkdir(parents=True, exist_ok=True)

    # Write every row with the exact shared columns. Empty values remain empty.
    with COUNTRIES_FILE.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    # Save all known source names and their ISO3 codes for GFN matching.
    with LOOKUP_FILE.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("name", "iso3"))
        for name, iso3 in sorted(name_lookup.items()):
            writer.writerow((name, iso3))


def read_lookup():
    """Load the existing name-to-ISO3 lookup before source adapters run."""
    lookup = {}

    # A fresh checkout has no processed lookup yet. In that case, OWID will
    # bootstrap the mapping below. On later runs, reuse the persisted mapping
    # so GFN name matching does not depend entirely on rebuilding from OWID.
    if not LOOKUP_FILE.exists():
        return lookup

    with LOOKUP_FILE.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != ("name", "iso3"):
            raise ValueError(
                "country_lookup.csv columns must be: name, iso3"
            )
        for line, row in enumerate(reader, start=2):
            name = row["name"].strip()
            iso3 = row["iso3"].strip()
            if not name:
                raise ValueError(
                    "country_lookup.csv line {} has an empty name".format(line)
                )
            if re.fullmatch(r"[A-Z]{3}", iso3):
                lookup[name] = iso3
            elif iso3:
                raise ValueError(
                    "country_lookup.csv line {} has an invalid ISO3: {!r}".format(
                        line, iso3
                    )
                )
            # Empty ISO3 rows represent a prior unmatched name. They are
            # intentionally skipped so they cannot override a later OWID/alias
            # match.
    return lookup


def clean_owid(rows, name_lookup):
    """Read OWID's data sheet and append selected country/year measures.

    OWID supplies ISO3 directly. The country name is retained in the lookup
    for GFN matching. Only 1990-2023 is selected; missing source cells remain
    empty instead of becoming zero.
    """
    workbook = load_workbook(OWID_FILE, read_only=True, data_only=True)
    sheet = workbook["data"]
    values = sheet.iter_rows(values_only=True)

    # Map the source header to its column index and fail clearly if required
    # columns are missing.
    headers = next(values)
    columns = {str(name): index for index, name in enumerate(headers) if name}
    for column in ("country", "year", "iso_code"):
        if column not in columns:
            raise ValueError(
                "OWID workbook is missing the {!r} column".format(column)
            )

    # Check each selected OWID field before iterating all rows.
    missing_metrics = set(OWID_MEASURES) - {
        measure
        for measure, (field, _) in OWID_MEASURES.items()
        if field in columns
    }
    if missing_metrics:
        raise ValueError(
            "OWID workbook is missing fields for: {}".format(
                ", ".join(sorted(missing_metrics))
            )
        )

    # Skip aggregates/non-countries, retain the name lookup, and append each
    # selected measure for every valid country/year.
    for record in values:
        name = record[columns["country"]]
        iso3 = str(record[columns["iso_code"]] or "")
        if not name or not re.fullmatch(r"[A-Z]{3}", iso3):
            continue
        name_lookup[str(name)] = iso3
        year = int(record[columns["year"]])
        if year < 1990 or year > 2023:
            continue
        for measure, (field, unit) in OWID_MEASURES.items():
            rows.append({
                "iso3": iso3,
                "year": year,
                "measure": measure,
                "value": number_or_empty(record[columns[field]]),
                "unit": unit,
                "source": "Our World in Data",
            })
    workbook.close()


def clean_gfn(rows, name_lookup):
    """Read GFN 2023 consumption footprint and convert per-person to total.

    GFN's consumption footprint is global hectares per person. Multiplying
    that by population in millions produces million global hectares. GFN
    country names are resolved through the OWID lookup plus aliases.
    """
    workbook = load_workbook(GFN_FILE, read_only=True, data_only=True)
    sheet = workbook["Country Results (2023)"]
    table = sheet.iter_rows(values_only=True)

    # The sheet has title rows above the actual header, so scan until "Country".
    headers = None
    for candidate in table:
        if "Country" in candidate:
            headers = candidate
            break
    if headers is None:
        raise ValueError("Could not find the GFN country results header")

    columns = {
        str(name).strip(): index
        for index, name in enumerate(headers)
        if name
    }
    required = (
        "Country",
        "Population (millions)",
        "Total Ecological Footprint (Consumption)",
    )
    if any(name not in columns for name in required):
        raise ValueError("GFN country results are missing expected columns")

    # Iterate country rows after the header. A second Country heading is
    # skipped by AGGREGATE_COUNTRIES; NOTES starts the report footnotes.
    for record in table:
        name = record[columns["Country"]]
        if str(name).startswith("NOTES"):
            break
        if not name or normalize_name(name) in AGGREGATE_COUNTRIES:
            continue

        name = str(name).strip()
        population = number_or_empty(
            record[columns["Population (millions)"]]
        )
        footprint = number_or_empty(
            record[columns["Total Ecological Footprint (Consumption)"]]
        )

        # Resolve GFN name to ISO3. Store even unmatched names so the lookup
        # file exposes the problem to validation/debugging.
        iso3 = iso3_for(name, name_lookup)
        name_lookup[name] = iso3
        rows.append({
            "iso3": iso3,
            "year": 2023,
            "measure": "ecological_footprint",
            "value": (
                ""
                if population == "" or footprint == ""
                else population * footprint
            ),
            "unit": "million global hectares",
            "source": "Global Footprint Network",
        })
    workbook.close()


def clean_waste(rows, name_lookup):
    """Read the 2022 What a Waste municipal-solid-waste total.

    The source has projections, multiple units, and several categories.
    Select only 2022 tonnes/year rows, convert tonnes to million tonnes,
    and leave missing observations empty.
    """
    with WASTE_FILE.open(newline="", encoding="utf-8-sig") as file:
        for record in csv.DictReader(file):
            # The exact supplied selection prevents projections and mixed units.
            if (record.get("INDICATOR") != "WM_MSW_GEN"
                    or record.get("TIME_PERIOD") != "2022"
                    or record.get("UNIT_MEASURE") != "T_YR"):
                continue
            iso3 = record["REF_AREA"].strip()
            value = number_or_empty(record.get("OBS_VALUE"))
            rows.append({
                "iso3": iso3,
                "year": 2022,
                "measure": "waste_generated",
                "value": "" if value == "" else value / 1e6,
                "unit": "million tonnes",
                "source": "World Bank What a Waste 3.0",
            })


def main():
    """Run source adapters, then write the shared table and lookup."""
    rows = []

    # Read the persisted lookup first. OWID below can add/update names, while
    # existing GFN-specific mappings remain available for GFN matching.
    name_lookup = read_lookup()

    # Source order matters: OWID enriches the persisted lookup, GFN uses the
    # combined mapping, and waste supplies ISO3 directly.
    clean_owid(rows, name_lookup)
    clean_gfn(rows, name_lookup)
    clean_waste(rows, name_lookup)

    # Write after all adapters finish, avoiding partial output from a failed
    # source read.
    write_outputs(rows, name_lookup)
    print("Wrote {} rows to {}".format(len(rows), COUNTRIES_FILE))


if __name__ == "__main__":
    main()
