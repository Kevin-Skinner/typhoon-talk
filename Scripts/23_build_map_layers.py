"""
23_build_map_layers.py — Build the self-contained vector layers for the showcase map.

Layers (GeoJSON, EPSG:4326, simplified for the browser):
  - Flood extent per event, from CEMS Global Flood Monitoring (GFM) ensemble
    flood extent (Sentinel-1, 20 m). All acquisitions in each event window are
    unioned into a maximum observed extent. Covers 2020, 2021 and 2024 only;
    GFM starts in 2015.
  - Yolanda 2013: Copernicus EMS EMSR058 AOI01 "Flooded Area" delineation
    (2013-11-09). This is a different product type and covers only Panay,
    N. Negros, Cebu and W. Leyte — not Tacloban or Samar.
  - Province outlines from Natural Earth admin-1 (public domain). These replace a
    tile basemap, so the map needs no API key and no network access.

Why vector rather than tiles: CARTO tiles now require an API key, and bulk
tile downloads violate the OSM and CARTO usage policies (see project_log 12-01-2026).

License / attribution (must appear on the site):
  "Contains modified Copernicus Emergency Management Service information [2013, 2020, 2021, 2024]"
  Natural Earth: public domain.

Inputs (downloaded and cached; data/ is git-ignored):
  - GFM tiles found via STAC search  -> data/flood_layers/gfm_raw/<event>/
  - EMSR058 vector zip               -> data/flood_layers/emsr058/
  - Natural Earth admin-1 GeoJSON    -> data/flood_layers/natural_earth/

Outputs (versioned, never overwritten):
  - data/flood_layers/<DATE>[_vN]/flood_<event>.geojson
  - data/flood_layers/<DATE>[_vN]/coverage_<event>.geojson  (where the source could observe;
    lets the map separate "observed dry" from "not observed")
  - data/flood_layers/<DATE>[_vN]/provinces.geojson
  - data/flood_layers/<DATE>[_vN]/layers_log.txt

Usage:
  python Scripts/23_build_map_layers.py
"""

import json
import tempfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np
import pyogrio
import rasterio
import shapely
from pyproj import Transformer
from rasterio import features
from shapely.geometry import mapping, shape

ROOT = Path("data/flood_layers")
STAC_SEARCH = "https://stac.eodc.eu/api/v1/search"
EMSR058_URL = ("https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/"
               "EMSR058/EMSR058_01CENTRALPHILIPPINES_DELINEATION_OVERVIEW_v2_vector.zip")
NE_URL = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/"
          "geojson/ne_10m_admin_1_states_provinces.geojson")

# Event windows: landfall minus ~2 days to ~10 days after the last landfall.
GFM_EVENTS = {
    "rolly_ulysses_2020": ("2020-10-30T00:00:00Z/2020-11-20T23:59:59Z", [119.5, 12.0, 125.0, 19.0]),
    "odette_2021": ("2021-12-15T00:00:00Z/2021-12-24T23:59:59Z", [117.0, 8.5, 127.0, 12.5]),
    "kristine_2024": ("2024-10-21T00:00:00Z/2024-10-30T23:59:59Z", [119.5, 12.0, 125.0, 19.0]),
}

POOL = 5              # 20 m pixels -> 100 m blocks (block is flooded if any pixel is)
MIN_AREA_KM2 = 0.05   # drop specks smaller than ~5 blocks
SIMPLIFY_DEG = 0.0008  # ~90 m
PRECISION = 4          # decimal places in output coordinates (~11 m)
COVER_POOL = 50        # 20 m -> 1 km blocks for the observed-coverage footprint
COVER_SIMPLIFY_DEG = 0.01

log_lines = []


def log(msg):
    print(msg, flush=True)
    log_lines.append(msg)


def next_out_dir():
    stamp = date.today().isoformat()
    out, n = ROOT / stamp, 1
    while out.exists():
        n += 1
        out = ROOT / f"{stamp}_v{n}"
    return out


def fetch(url, dest):
    """Download url to dest unless it is already cached."""
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        f.write(r.read())
    tmp.rename(dest)
    return dest


def stac_flood_hrefs(dt, bbox):
    body = json.dumps({"collections": ["GFM"], "datetime": dt, "bbox": bbox, "limit": 500}).encode()
    req = urllib.request.Request(STAC_SEARCH, data=body, headers={"Content-Type": "application/json"})
    items = json.load(urllib.request.urlopen(req, timeout=120))["features"]
    if len(items) >= 500:
        raise RuntimeError("STAC search hit the page limit; add pagination")
    return [i["assets"]["ensemble_flood_extent"]["href"] for i in items
            if "ensemble_flood_extent" in i["assets"]]


def to_wgs84(geoms, crs):
    tr = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    return [shapely.transform(g, lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1]))) for g in geoms]


def pooled_shapes(mask, transform, min_km2):
    """Polygonize a boolean grid; drop polygons under min_km2 (grid CRS is metric)."""
    if not mask.any():
        return []
    return [g for g in (shape(geom) for geom, _ in
                        features.shapes(mask.astype(np.uint8), mask=mask, transform=transform))
            if g.area / 1e6 >= min_km2]


def pool(a, k, how):
    h, w = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    blocks = a[:h, :w].reshape(h // k, k, w // k, k)
    return blocks.any(axis=(1, 3)) if how == "any" else blocks.mean(axis=(1, 3)) > 0.5


def tile_polygons(path):
    """(flooded polygons at 100 m, observed-coverage polygons at 1 km) from one GFM tile, EPSG:4326.

    Coverage = pixels that are not nodata (255). GFM writes nodata both outside the
    satellite swath and inside its exclusion mask (e.g. dense urban areas, steep terrain),
    so "not covered" means "the sensor could not say", not "dry".
    """
    with rasterio.open(path) as src:
        a = src.read(1)
        flood = pooled_shapes(pool(a == 1, POOL, "any"),
                              src.transform * src.transform.scale(POOL, POOL), MIN_AREA_KM2)
        cover = pooled_shapes(pool(a != 255, COVER_POOL, "mean"),
                              src.transform * src.transform.scale(COVER_POOL, COVER_POOL), 1.0)
        return to_wgs84(flood, src.crs), to_wgs84(cover, src.crs)


def write_layer(geom, path, props, simplify=None):
    geom = shapely.set_precision(geom.simplify(simplify or SIMPLIFY_DEG, preserve_topology=True),
                                 10 ** -PRECISION)
    fc = {"type": "FeatureCollection",
          "features": [{"type": "Feature", "geometry": mapping(geom), "properties": props}]}
    path.write_text(json.dumps(fc, separators=(",", ":")))
    log(f"  wrote {path.name}: {path.stat().st_size / 1e6:.2f} MB")


def build_gfm(out_dir):
    for event, (dt, bbox) in GFM_EVENTS.items():
        hrefs = stac_flood_hrefs(dt, bbox)
        raw = ROOT / "gfm_raw" / event
        with ThreadPoolExecutor(8) as ex:
            paths = list(ex.map(lambda u: fetch(u, raw / u.rsplit("/", 1)[1]), hrefs))
        log(f"{event}: {len(paths)} GFM tiles ({sum(p.stat().st_size for p in paths) / 1e6:.0f} MB cached)")
        results = [tile_polygons(p) for p in paths]
        polys = [g for flood, _ in results for g in flood]
        cover = [g for _, c in results for g in c]
        log(f"  {len(polys)} flood polygons, {len(cover)} coverage polygons -> union")
        write_layer(shapely.union_all(polys), out_dir / f"flood_{event}.geojson", {
            "event": event, "source": "CEMS GFM ensemble flood extent (max over event window)",
            "window": dt, "n_tiles": len(paths)})
        write_layer(shapely.union_all(cover), out_dir / f"coverage_{event}.geojson", {
            "event": event, "source": "CEMS GFM observed area (not nodata/excluded) over event window",
            "window": dt}, simplify=COVER_SIMPLIFY_DEG)


def build_emsr058(out_dir):
    """All 19,648 crisis_information polygons in AOI01 are interpret='Flooded Area'."""
    z = fetch(EMSR058_URL, ROOT / "emsr058" / EMSR058_URL.rsplit("/", 1)[1])
    layer = "EMSR058_01CENTRALPHILIPPINES_01DELINEATION_00OVERVIEW_v2_500000_crisis_information_poly"
    with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(z) as zf:
        for m in zf.namelist():
            if layer in m and m.rsplit(".", 1)[1] in {"shp", "shx", "dbf", "prj"}:
                zf.extract(m, td)
        shp = next(Path(td).rglob(f"{layer}.shp"))
        info = pyogrio.read_info(shp)
        meta, _, wkb, fields = pyogrio.raw.read(shp)
        interp = fields[list(meta["fields"]).index("interpret")]
        geoms = shapely.from_wkb(wkb[interp == "Flooded Area"])
        aoi = "EMSR058_01CENTRALPHILIPPINES_01DELINEATION_00OVERVIEW_v2_500000_area_of_interest"
        for m in zf.namelist():
            if aoi in m and m.rsplit(".", 1)[1] in {"shp", "shx", "dbf", "prj"}:
                zf.extract(m, td)
        _, _, aoi_wkb, _ = pyogrio.raw.read(next(Path(td).rglob(f"{aoi}.shp")))
    geoms = [g for g in geoms if g.area / 1e6 >= MIN_AREA_KM2]   # UTM 51N, metric
    polys = to_wgs84(geoms, info["crs"])
    write_layer(shapely.union_all(to_wgs84(shapely.from_wkb(aoi_wkb), info["crs"])),
                out_dir / "coverage_yolanda_2013.geojson",
                {"event": "yolanda_2013", "source": "Copernicus EMS EMSR058 AOI01 area of interest"},
                simplify=COVER_SIMPLIFY_DEG)
    log(f"EMSR058: {len(polys)} flooded-area polygons (>= {MIN_AREA_KM2} km2)")
    write_layer(shapely.union_all(polys), out_dir / "flood_yolanda_2013.geojson", {
        "event": "yolanda_2013",
        "source": "Copernicus EMS EMSR058 AOI01 delineation, flooded area (2013-11-09)",
        "coverage_note": "Panay, N. Negros, Cebu, W. Leyte only; not Tacloban or Samar"})


def build_provinces(out_dir):
    src = fetch(NE_URL, ROOT / "natural_earth" / "ne_10m_admin_1_states_provinces.geojson")
    fc = json.loads(src.read_text())
    feats = []
    for f in fc["features"]:
        if f["properties"].get("adm0_a3") != "PHL":
            continue
        g = shapely.set_precision(shape(f["geometry"]).simplify(0.005, preserve_topology=True), 1e-4)
        feats.append({"type": "Feature", "geometry": mapping(g),
                      "properties": {"name": f["properties"].get("name"),
                                     "region": f["properties"].get("region")}})
    path = out_dir / "provinces.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")))
    log(f"provinces: {len(feats)} features, {path.stat().st_size / 1e6:.2f} MB")


def main():
    out_dir = next_out_dir()
    out_dir.mkdir(parents=True)
    build_provinces(out_dir)
    build_gfm(out_dir)
    build_emsr058(out_dir)
    (out_dir / "layers_log.txt").write_text("\n".join(log_lines) + "\n")
    log(f"Wrote {out_dir}")


if __name__ == "__main__":
    main()
