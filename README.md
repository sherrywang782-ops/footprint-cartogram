# Footprint Cartogram

An interactive world cartogram that compares countries by population,
greenhouse gases, cumulative carbon, consumption carbon, ecological
footprint, or municipal solid waste.

The web map starts on **None** and shows the world by geographic land area.
Selecting a measure changes every country's area to represent its share of
that measure. Selecting another measure or moving the year slider morphs the
whole map through one synchronized animation.

## Current web map

`web/index.html` is a standalone browser application. It fetches:

- `web/data/values.json` - country figures grouped by measure/year
- `web/data/metadata.json` - labels, units, years, notes, and sources
- `web/data/shapes.json` - paths to per-year shape files
- `web/data/shapes/<measure>-<year>.json` - selected cartogram coordinates
- `web/data/shapes/land.json` - unchanged land-area map for None
- `web/colors.js` - country-specific HSL hue values

The map:

- Starts with None selected on every refresh.
- Shows a responsive grid of circular measure buttons.
- Places each measure name directly below its circle.
- Keeps Population immediately after None.
- Builds year-slider limits from metadata.
- Loads only the selected measure/year shape file.
- Loads `data/shapes/land.json` when None is selected.
- Uses screen-coordinate SVG paths directly.
- Uses one SVG path per country.
- Updates only each path's `d` and fill after initial creation.
- Updates country fill colors from values and missing-data status.
- Lets users tap or hover a country to see its figure.
- Calculates per-person figures for measures other than Population.
- Uses 1000 ms for measure-button transitions and 150 ms for slider
  transitions.
- Uses smoothstep easing and honors `prefers-reduced-motion`.
- Cancels stale shape requests and replaces active animations when users
  interact quickly.

The current shape files use the same country, ring, and point order. The
browser interpolates every point from the current shape to the target shape,
so the entire world changes through one timeline rather than countries
replacing their paths separately.

## Current None/base setup

The current `03_cartogram.py` writes the unchanged 110m Natural Earth
topology to:

```text
web/data/shapes/land.json
```

The browser's `loadBaseShapes` function loads this file directly when None is
selected.

`05_pages.py` writes per-year measure files, rebuilds
`web/data/shapes.json`, and generates `land.json` from the 110m outline.

The Pages workflow installs the cartogram dependencies and runs
`05_pages.py`, so a clean GitHub Pages checkout generates `land.json` during
the build. The generated file is uploaded with the Pages artifact even though
`web/data/shapes/` is ignored by Git.

## Repository structure

```text
.
|-- .github/workflows/pages.yml
|-- data/
|   |-- raw/
|   |   |-- owid_co2.xlsx
|   |   |-- NFBA 2026 Public Data Package_r1.2.xlsx
|   |   |-- WB_WAW.csv
|   |   `-- ne_110m_admin_0_countries.geojson
|   `-- processed/
|       |-- countries.csv
|       |-- country_lookup.csv
|       `-- cartograms/
|-- pipeline/
|   |-- 01_clean.py
|   |-- 02_validate.py
|   |-- 03_cartogram.py
|   |-- 04_export.py
|   `-- 05_pages.py
|-- web/
|   |-- index.html
|   |-- colors.js
|   |-- .nojekyll
|   `-- data/
|       |-- values.json
|       |-- metadata.json
|       |-- shapes.json
|       `-- shapes/
|-- requirements.txt
`-- README.md
```

The current data has 138 measure/year combinations. Each combination has a
cached JSON file in `data/processed/cartograms/`. The browser-ready per-year
files are under `web/data/shapes/`.

The current `flow-v1` solver does not read or write NPY files. Legacy NPY
artifacts from an earlier Dougenik solver should not be committed.

## Data sources

1. [Our World in Data](https://ourworldindata.org/datasets/emissions/owid-co2)
   - Population
   - Greenhouse gases
   - Cumulative carbon
   - Consumption carbon
2. [Global Footprint Network](https://data.footprintnetwork.org/exploreData)
   - Ecological footprint
3. [World Bank What a Waste](https://www.worldbank.org/en/publication/what-a-waste#sr__leftnav1)
   - Municipal solid waste
4. [Natural Earth](https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_110m_admin_0_countries.geojson)
   - Admin-0 country outlines

## Raw files

The pipeline expects:

```text
data/raw/owid_co2.xlsx
data/raw/NFBA 2026 Public Data Package_r1.2.xlsx
data/raw/WB_WAW.csv
data/raw/ne_110m_admin_0_countries.geojson
```

The current solver uses the 110m Natural Earth outline. It has fewer country
features than the old 10m outline, so current output contains 176 countries.

## Pipeline

Run from the repository root:

```sh
.venv/bin/python pipeline/01_clean.py
.venv/bin/python pipeline/02_validate.py
.venv/bin/python pipeline/03_cartogram.py
.venv/bin/python pipeline/04_export.py
```

The full flow is:

```text
Raw source files
    |
    v
01_clean.py
    |
    v
data/processed/countries.csv
data/processed/country_lookup.csv
    |
    v
02_validate.py
    |
    v
03_cartogram.py
    |
    v
data/processed/cartograms/<measure>-<year>.json
web/data/shapes/land.json
    |
    v
04_export.py
    |
    v
web/data/values.json
web/data/metadata.json
web/data/shapes.json
web/data/shapes/<measure>-<year>.json
```

### 1. Clean: `01_clean.py`

`01_clean.py` converts source-specific inputs to:

```text
iso3, year, measure, value, unit, source
```

It:

- Reads OWID's workbook for Population, Greenhouse gases, Cumulative CO2,
  and Consumption CO2 for 1990-2023.
- Reads GFN's 2023 country-results sheet.
- Converts ecological footprint from global hectares per person to million
  global hectares by multiplying per-person footprint by population in
  millions.
- Reads What a Waste and converts 2022 municipal-solid-waste tonnes/year to
  million tonnes.
- Keeps missing observations as empty CSV cells.
- Loads `country_lookup.csv`, adds/updates OWID names, and uses the combined
  lookup for GFN name matching.
- Writes `countries.csv` and `country_lookup.csv`.

### 2. Validate: `02_validate.py`

`02_validate.py` checks the cleaned table before later stages. It stops on:

- Missing or invalid CSV headers
- Missing lookup/table files
- Invalid lookup ISO3 codes
- Empty lookup names
- Unmatched ISO3 countries
- Invalid years
- Empty measure/unit/source fields
- Nonnumeric values
- Negative values other than greenhouse gases
- Duplicate `iso3/year/measure` rows

Missing values remain allowed and become JSON `null`, not zero.

### 3. Flow cartogram: `03_cartogram.py`

`03_cartogram.py` uses the current `flow-v1` Gastner-Seguy-More flow solver.

The solver:

- Uses the Equal Earth projection through PyProj.
- Converts Natural Earth coordinates to 1000×510 screen coordinates.
- Densifies long edges at a 3-pixel step.
- Stores every ring in one shared point array.
- Builds a 2-pixel grid with sea around the map.
- Rasterizes country polygons with Pillow.
- Calculates a density field from target area/current area.
- Uses SciPy DCT/IDCT to solve a flow potential.
- Moves every point through a smooth flow field.
- Runs 6 passes with 30 integration steps per pass.
- Uses 97% of the world area for positive values.
- Gives missing, zero, and negative values 3% of the world area distributed
  by original country area.
- Uses a minimum target area of 4 square pixels.
- Splits each country's target area between polygons by original polygon area.

The current solver is a continuous flow-based cartogram, not the earlier
centroid-scaling solver.

The current JSON cache file contains:

```text
input_hash
measure
year
shapes
```

The input hash includes normalized rows, exact 110m outline bytes, and
`flow-v1`. The script skips a measure/year when its cache hash matches.

The script also writes:

```text
web/data/shapes/land.json
```

This is the unchanged 110m topology for the None button.

### 4. Export: `04_export.py`

`04_export.py` combines cleaned values and cached shapes into:

- `web/data/values.json`
- `web/data/metadata.json`
- `web/data/shapes.json`
- `web/data/shapes/<measure>-<year>.json`

`values.json` stores figures by:

```text
measure -> year -> ISO3 -> value
```

Missing values become JSON `null`.

`metadata.json` contains labels, units, available years, notes, and sources.

`shapes.json` contains the per-year shape-file index.

### 5. GitHub Pages: `05_pages.py`

`05_pages.py` reads JSON cartogram caches and writes browser-ready per-year
files under `web/data/shapes/`. It rebuilds `web/data/shapes.json` and touches
`web/.nojekyll`.

It generates `land.json` from the 110m outline. It does not generate
`base.json`.

The Pages workflow:

1. Checks out the repository.
2. Runs `python pipeline/05_pages.py`.
3. Uploads `web/` as the Pages artifact.
4. Deploys it with the Pages deployment action.

The workflow runs on pushes to `main` and manual dispatch.

## Dependencies

`requirements.txt` currently includes:

```text
openpyxl>=3.1,<4
numpy>=1.26,<3
pyproj>=3.6,<4
Pillow>=10,<12
scipy>=1.11,<2
```

Install with:

```sh
.venv/bin/python -m pip install -r requirements.txt
```

## Install and run locally

```sh
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python pipeline/01_clean.py
.venv/bin/python pipeline/02_validate.py
.venv/bin/python pipeline/03_cartogram.py
.venv/bin/python pipeline/04_export.py
.venv/bin/python -m http.server 8000 --directory web
```

Open:

```text
http://127.0.0.1:8000/index.html
```

To recreate browser shape files from JSON caches:

```sh
.venv/bin/python pipeline/05_pages.py
```

This writes `land.json`, all 138 per-year files, and rebuilds `shapes.json`.

## GitHub Pages

The workflow is `.github/workflows/pages.yml`. It deploys `web/` to GitHub
Pages on every push to `main` and manual dispatch.

Expected site URL:

```text
https://sherrywang782-ops.github.io/footprint-cartogram/
```

## Data limitations

- Some figures are estimates.
- GFN's 2026 edition spans 1961-2025, but the country-results sheet used by
  this pipeline is for 2023.
- OWID's latest CO2 figures may be preliminary.
- Consumption-based CO2 is missing for many countries.
- Land-use and waste statistics vary in completeness and method.
- National averages hide differences within countries.
- Territorial emissions count emissions where they happen; consumption
  emissions assign them to the buyer.
- Ecological footprint is a model measured in standardized global hectares.
