"""Validate the cleaned countries table before later pipeline stages run.

Validation is intentionally a hard-stop stage. Any structural, duplicate,
country, year, numeric, or disallowed-negative error raises SystemExit(1).
Large year-to-year jumps are warnings because they may be real source changes;
they are flagged for review but do not stop the build.
"""

import csv
import re
import sys
from collections import defaultdict
from pathlib import Path


# Resolve inputs relative to the repository, so validation works from any
# current directory.
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "processed"
COUNTRIES_FILE = DATA / "countries.csv"
LOOKUP_FILE = DATA / "country_lookup.csv"

# The cleaned table and lookup must have these exact headers.
EXPECTED_COUNTRY_COLUMNS = ("iso3", "year", "measure", "value", "unit", "source")
EXPECTED_LOOKUP_COLUMNS = ("name", "iso3")

# Land-use change can make some emissions negative. The cleaned greenhouse
# gases measure is the only measure currently allowed to retain negatives.
NEGATIVE_MEASURES = {"greenhouse_gases"}

# A consecutive-year change greater than 300% of the prior value is "large".
# The absolute comparison handles both positive and negative prior values.
JUMP_RATIO = 3.0


def read_lookup():
    """Read the name-to-ISO3 lookup and return the valid ISO3 code set."""
    # A missing lookup file is a hard error because GFN names are resolved
    # through it and unmatched countries must be detectable.
    if not LOOKUP_FILE.exists():
        raise ValueError("Missing lookup file: {}".format(LOOKUP_FILE))

    with LOOKUP_FILE.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != EXPECTED_LOOKUP_COLUMNS:
            raise ValueError(
                "country_lookup.csv columns must be: {}".format(
                    ", ".join(EXPECTED_LOOKUP_COLUMNS)
                )
            )

        # Collect ISO3 codes from every lookup row. A lookup row with an invalid
        # code is an error; an empty code is also an error because it represents
        # a GFN name that could not be matched.
        valid_iso3 = set()
        lookup_errors = []
        for line, row in enumerate(reader, start=2):
            name = row["name"].strip()
            iso3 = row["iso3"].strip()
            if not name:
                lookup_errors.append(
                    "lookup line {} has an empty country name".format(line)
                )
            if not re.fullmatch(r"[A-Z]{3}", iso3):
                lookup_errors.append(
                    "lookup line {} has an invalid ISO3 code: {!r}".format(
                        line, iso3
                    )
                )
            else:
                valid_iso3.add(iso3)
        if lookup_errors:
            raise ValueError("; ".join(lookup_errors))
        if not valid_iso3:
            raise ValueError("country_lookup.csv contains no valid ISO3 codes")
    return valid_iso3


def validate():
    """Validate the cleaned table and return a list of hard-stop errors."""
    errors = []
    grouped = defaultdict(list)

    # Load lookup codes first. This set is used to reject GFN names whose
    # cleaning result was an empty/unmatched ISO3.
    try:
        valid_iso3 = read_lookup()
    except (OSError, csv.Error, ValueError) as error:
        return ["lookup error: {}".format(error)]

    # A missing table is an immediate structural error.
    if not COUNTRIES_FILE.exists():
        return ["Missing cleaned table: {}".format(COUNTRIES_FILE)]

    with COUNTRIES_FILE.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)

        # Exact header order prevents silent column drift between cleaning,
        # validation, and export.
        if tuple(reader.fieldnames or ()) != EXPECTED_COUNTRY_COLUMNS:
            return [
                "countries.csv columns must be: {}".format(
                    ", ".join(EXPECTED_COUNTRY_COLUMNS)
                )
            ]

        # Validate each source row in its CSV line order. The line number is
        # retained in errors so a user can locate the bad record quickly.
        for line, row in enumerate(reader, start=2):
            iso3 = row["iso3"].strip()
            year_text = row["year"].strip()
            measure = row["measure"].strip()
            value_text = row["value"].strip()
            unit = row["unit"].strip()
            source = row["source"].strip()

            # A valid uppercase ISO3 must either be in the lookup or come from
            # What a Waste, which supplies ISO3 directly. GFN unmatched names
            # were written with an empty ISO3, so they still fail here.
            direct_waste_iso3 = (
                source == "World Bank What a Waste 3.0"
                and re.fullmatch(r"[A-Z]{3}", iso3)
            )
            if (
                not re.fullmatch(r"[A-Z]{3}", iso3)
                or (iso3 not in valid_iso3 and not direct_waste_iso3)
            ):
                errors.append(
                    "line {} has an unmatched ISO3 country: {!r}".format(
                        line, iso3
                    )
                )
                continue

            # Year must be a whole number. This also rejects decimal years.
            try:
                year = int(year_text)
            except ValueError:
                errors.append(
                    "line {} has an invalid year: {!r}".format(
                        line, year_text
                    )
                )
                continue

            # Measure, unit, and source are required by the shared contract.
            # Missing values are allowed only in the value column.
            if not measure:
                errors.append(
                    "line {} has an empty measure".format(line)
                )
            if not unit:
                errors.append(
                    "line {} has an empty unit".format(line)
                )
            if not source:
                errors.append(
                    "line {} has an empty source".format(line)
                )

            # Empty value means missing observation. It is kept as None in
            # grouped data and is never converted to zero.
            value = None
            if value_text:
                try:
                    value = float(value_text)
                except ValueError:
                    errors.append(
                        "line {} has a non-numeric value: {!r}".format(
                            line, value_text
                        )
                    )
                    continue

                # Negative values are invalid except for the GHG measure,
                # where land-use change can make an emission result negative.
                if value < 0 and measure not in NEGATIVE_MEASURES:
                    errors.append(
                        "line {} has a negative value for {}".format(
                            line, measure
                        )
                    )

            # Group the valid row by country/year/measure. Duplicate keys are
            # checked after the full file has been read.
            key = (iso3, year, measure)
            grouped[key].append((line, value))

    # A duplicate key is an error even if the duplicate values are identical.
    # The line numbers are included to make cleanup straightforward.
    for key, records in grouped.items():
        if len(records) > 1:
            errors.append(
                "duplicate row for {}: {}".format(
                    key, [line for line, _ in records]
                )
            )

    # Build each country/measure series from the validated rows. Duplicates
    # are already errors, so records[0] is the one valid value for each key.
    by_series = defaultdict(list)
    for (iso3, year, measure), records in grouped.items():
        value = records[0][1]
        if value is not None:
            by_series[(iso3, measure)].append((year, value))

    # Flag consecutive-year changes above the threshold. Missing years and
    # missing values are skipped; warnings are not hard-stop errors.
    for key, values in by_series.items():
        values.sort()
        for (prior_year, prior), (year, current) in zip(values, values[1:]):
            if year != prior_year + 1:
                continue
            if prior == 0:
                continue
            change_ratio = abs(current - prior) / abs(prior)
            if change_ratio > JUMP_RATIO:
                print(
                    "WARNING: large year-to-year jump for {} in {}: "
                    "{} -> {}".format(key, year, prior, current)
                )

    return errors


def main():
    """Run validation and stop the build on any hard-stop error."""
    errors = validate()
    if errors:
        for error in errors:
            print("ERROR: " + error, file=sys.stderr)
        raise SystemExit(1)
    print("Validation passed.")


if __name__ == "__main__":
    main()
