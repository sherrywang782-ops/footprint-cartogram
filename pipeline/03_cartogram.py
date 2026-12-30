"""Compute and cache flow-based cartograms for every measure/year."""

import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.fft import dctn, idctn
from scipy.ndimage import gaussian_filter, map_coordinates
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "processed"
COUNTRIES_FILE = DATA / "countries.csv"
OUTLINES_FILE = ROOT / "data" / "raw" / "ne_110m_admin_0_countries.geojson"
CACHE_DIR = DATA / "cartograms"
WEB = ROOT / ("docs" if (ROOT / "docs").exists() else "web")
SOLVER_VERSION = "flow-v1"


def densify(p, step=3):
    """Add points along long edges so shapes can bend smoothly.

    The flow solver moves every vertex. Without densification, a long straight
    edge could only move its endpoints and would not bend smoothly.
    """
    out = []
    for a, b in zip(p[:-1], p[1:]):
        n = max(1, int(np.hypot(*(b - a)) // step))
        out += [a + (b - a) * k / n for k in range(n)]
    return np.array(out)


class Outlines:
    """All rings in screen coordinates (1000 x 510), stored as one point array.

    The one-array layout lets NumPy calculate areas and solve the flow field
    efficiently. The starts/ends arrays preserve each original ring boundary.
    """

    def __init__(self, path):
        # Equal Earth preserves area better than a simple lon/lat-to-pixel
        # conversion, while still projecting to the same 1000 x 510 canvas.
        to_xy = Transformer.from_crs("EPSG:4326", "+proj=eqearth",
                                     always_xy=True).transform
        rings, owner, self.codes = [], [], []
        features = json.loads(path.read_text(encoding="utf-8"))["features"]
        for f in features:
            p, g = f["properties"], f["geometry"]
            # Antarctica is excluded because it would dominate the 1000 x 510
            # map and is not useful in the current interactive world view.
            if p["ADM0_A3"] == "ATA":
                continue
            code = p["ISO_A3_EH"] if p["ISO_A3_EH"] != "-99" else p["ADM0_A3"]
            if code not in self.codes:
                self.codes.append(code)
            polygons = (g["coordinates"] if g["type"] == "MultiPolygon"
                        else [g["coordinates"]])
            for polygon in polygons:
                # Project the outer ring only. The source is a Natural Earth
                # admin-0 file, and the outer ring is the visible country shape.
                x, y = to_xy(*np.array(polygon[0]).T)
                rings.append(densify(np.c_[500 + x * 0.000028,
                                           260 - y * 0.000028]))
                owner.append(self.codes.index(code))
        self.owner = np.array(owner)
        # sizes, starts, and ends let the solver recover each ring from the
        # single shared points array without changing ring order.
        self.sizes = np.array([len(r) for r in rings])
        self.points = np.vstack(rings)
        self.ends = np.cumsum(self.sizes)
        self.starts = self.ends - self.sizes
        self.next = np.arange(len(self.points)) + 1
        self.next[self.ends - 1] = self.starts
        self.areas = self.measure(self.points)[0]

    def measure(self, p):
        """Area and centroid of every ring (shoelace formula).

        np.add.reduceat calculates every ring in one vectorized pass. The
        shared next array closes each ring by pointing its last vertex to its
        first vertex.
        """
        x, y = p.T
        cross = x * y[self.next] - x[self.next] * y
        a = np.add.reduceat(cross, self.starts) / 2
        mean = np.add.reduceat(p, self.starts, axis=0) / self.sizes[:, None]
        flat = np.abs(a) < 0.05
        safe = np.where(flat, 1, a)
        cx = np.add.reduceat((x + x[self.next]) * cross, self.starts) / (6 * safe)
        cy = np.add.reduceat((y + y[self.next]) * cross, self.starts) / (6 * safe)
        centre = np.c_[cx, cy]
        centre[flat] = mean[flat]
        return np.abs(a), centre

    def as_dict(self, p):
        shapes = defaultdict(list)
        for i, (a, b) in enumerate(zip(self.starts, self.ends)):
            shapes[self.codes[self.owner[i]]].append(np.round(p[a:b], 1).tolist())
        return shapes


def solve(o, values, passes=6, steps=30):
    """Flow-based cartogram (Gastner, Seguy & More).

    Points drift from crowded areas to empty areas. The continuous velocity
    field moves all points together, which produces smooth rubber-sheet
    bending instead of independently scaling country polygons.
    """
    v = np.array([values.get(c, np.nan) for c in o.codes], float)
    # Missing, zero, and negative values receive a small shared target area.
    # This keeps every country visible while still making data gaps obvious.
    has = v > 0
    if not has.any():
        raise ValueError("Cartogram needs at least one positive value")
    country_area = np.bincount(o.owner, o.areas)
    total = country_area.sum()
    # Positive values receive 97% of the world area in proportion to value.
    # The remaining 3% is distributed to no-data countries by land area.
    want = np.where(has, v, 0)
    want = want / want.sum() * total * 0.97
    want[~has] = total * 0.03 * country_area[~has] / country_area[~has].sum()
    want = np.maximum(want, 4)

    # Build a 2-pixel grid with a margin of sea around the map. The sea
    # supplies empty space for the flow field to move countries into.
    origin, cell = np.array([-200.0, -200.0]), 2.0
    nx, ny = 700, 455
    # The DCT eigenvalues are the discrete Laplacian. Dividing the density
    # spectrum by these eigenvalues solves the Poisson equation for phi.
    lam = (2 * np.cos(np.pi * np.arange(nx) / nx) - 2 +
           (2 * np.cos(np.pi * np.arange(ny) / ny) - 2)[:, None])
    lam[0, 0] = 1

    def sample(field, q):
        # Bilinear sampling keeps the velocity smooth as points move between
        # grid cells.
        return map_coordinates(field, [q[:, 1], q[:, 0]], order=1,
                               mode="nearest")

    # Start from the original projected points in grid-cell coordinates.
    p = (o.points - origin) / cell
    order = np.argsort(-o.areas)  # draw big rings first, enclaves on top
    for _ in range(passes):
        # Measure the current country areas after the latest flow movement.
        area = np.bincount(o.owner, o.measure(p * cell)[0])
        # Density is target area divided by current area. Crowded countries
        # have high density and push points toward lower-density sea/land.
        density = np.clip(want / np.maximum(area, 1), 0.05, 40)
        # Pillow rasterizes the country polygons onto the grid. The sea starts
        # at density 1, and country polygons overwrite it with their density.
        image = Image.new("F", (nx, ny), 1.0)
        draw = ImageDraw.Draw(image)
        for i in order:
            ring = p[o.starts[i]:o.ends[i]] - 0.5
            draw.polygon(ring.ravel().tolist(), fill=float(density[o.owner[i]]))
        # Blur the density field so neighboring countries and sea create a
        # smooth, continuous velocity field instead of hard jumps.
        rho = gaussian_filter(np.array(image, float), 1.5)
        mean = rho.mean()
        # Solve for phi with a DCT/IDCT Poisson solve. The gradient of phi
        # becomes the velocity field that moves every point.
        hat = dctn(rho - mean, norm="ortho") / lam
        hat[0, 0] = 0
        phi = idctn(hat, norm="ortho")
        vy, vx = np.gradient(phi)

        def velocity(q, t):
            # Blend density from the current pass toward the mean at the
            # integration endpoint so velocity remains stable during a step.
            now = (1 - t) * sample(rho, q) + t * mean
            return np.c_[sample(vx, q), sample(vy, q)] / now[:, None]

        for k in range(steps):
            # Midpoint integration follows the flow field more accurately than
            # a single Euler step and reduces point tangling.
            mid = p + velocity(p - 0.5, k / steps) / (2 * steps)
            p = p + velocity(mid - 0.5, (k + 0.5) / steps) / steps
    return p * cell + origin


def load_records():
    """Group cleaned CSV rows by measure/year."""
    grouped = defaultdict(list)
    with COUNTRIES_FILE.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            grouped[(row["measure"], int(row["year"]))].append(row)
    return grouped


def main():
    outlines = Outlines(OUTLINES_FILE)
    outline_hash = hashlib.sha256(OUTLINES_FILE.read_bytes()).hexdigest()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    # The unchanged map, used by the "None" button. It is generated from the
    # same projected/densified topology as every cartogram output.
    land = WEB / "data" / "shapes" / "land.json"
    land.parent.mkdir(parents=True, exist_ok=True)
    land.write_text(json.dumps(outlines.as_dict(outlines.points),
                               separators=(",", ":")), encoding="utf-8")

    for (measure, year), rows in sorted(load_records().items()):
        # Include the exact outline bytes, normalized rows, and solver version.
        # A changed hash forces that measure/year to be solved again.
        key = json.dumps([rows, outline_hash, SOLVER_VERSION], sort_keys=True)
        input_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
        cache_file = CACHE_DIR / "{}-{}.json".format(measure, year)
        if cache_file.exists():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("input_hash") == input_hash:
                continue
        # Empty CSV cells are omitted, so the solver treats them as no data.
        values = {r["iso3"]: float(r["value"]) for r in rows if r["value"].strip()}
        cache_file.write_text(json.dumps({
            "input_hash": input_hash, "measure": measure, "year": year,
            "shapes": outlines.as_dict(solve(outlines, values)),
        }, separators=(",", ":")), encoding="utf-8")
        print("Solved", measure, year, flush=True)


if __name__ == "__main__":
    main()