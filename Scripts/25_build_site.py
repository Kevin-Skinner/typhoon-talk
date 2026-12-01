"""
25_build_site.py — Assemble the static showcase site's data folder (space/data/).

Copies the latest privacy-filtered bundle (22) and map layers (23) into
space/data/. It also tags every map marker with how it relates to that event's
flood layer:

  - "flood"     : mapped flooding within the marker's radius
  - "dry"       : the source observed the area but mapped no flooding
                  (weak evidence: SAR misses urban and short-lived floods)
  - "unobserved": outside the source's observed coverage, so no conclusion is possible

The radius depends on location granularity because geocodes are centroids. A
province-level mention can't be compared at the 5 km scale. These radii are a
judgment call; they are listed in manifest.json and on the Method page.

space/data/ is git-ignored on GitHub. It is published only with the HF Space,
so the repo holds code while the Space holds the filtered display data.

Inputs:
  - data/site_export/<latest>/   (threads.json, posts.json, locations.geojson, funnel.json)
  - data/flood_layers/<latest>/  (flood_*, coverage_*, provinces.geojson)
Outputs:
  - space/data/*                 (replaced on each build; the sources stay versioned)

Usage:
  python Scripts/25_build_site.py
  python Scripts/25_build_site.py --bundle data/site_export/2026-12-01_v3 --layers data/flood_layers/2026-12-01_v2
"""

import argparse
import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path

import shapely
from shapely.geometry import Point, shape

SITE_DATA = Path("space/data")

EVENTS = {   # bundle event_label -> layer key, display name, color
    "Typhoon Yolanda (Haiyan)": ("yolanda_2013", "Yolanda (Haiyan) · Nov 2013", "#c0392b"),
    "Typhoon Rolly/Ulysses (Goni/Vamco)": ("rolly_ulysses_2020", "Rolly & Ulysses (Goni, Vamco) · Nov 2020", "#d68910"),
    "Typhoon Odette (Rai)": ("odette_2021", "Odette (Rai) · Dec 2021", "#2e6fb7"),
    "Typhoon Kristine (Trami)": ("kristine_2024", "Kristine (Trami) · Oct 2024", "#1e8449"),
}
LAYER_SOURCES = {
    "yolanda_2013": "Copernicus EMS EMSR058 flooded-area delineation (9 Nov 2013). Covers Panay, "
                    "N. Negros, Cebu and W. Leyte only; Tacloban and Samar were not mapped for flooding.",
    "rolly_ulysses_2020": "Copernicus EMS Global Flood Monitoring (Sentinel-1), max extent 30 Oct – 20 Nov 2020.",
    "odette_2021": "Copernicus EMS Global Flood Monitoring (Sentinel-1), max extent 15–24 Dec 2021.",
    "kristine_2024": "Copernicus EMS Global Flood Monitoring (Sentinel-1), max extent 21–30 Oct 2024.",
}
RADIUS_KM = {"poi": 3, "road": 3, "bridge": 3, "barangay": 3, "neighborhood": 3,
             "city": 8, "municipality": 8, "island": 25, "province": 25, "region": 40}
DEFAULT_RADIUS_KM = 8

# Extra translation targets (24_translate_posts.py --target <code>); English is inline in posts.json
LANGUAGES = {"tl": "Tagalog", "ceb": "Cebuano", "hil": "Hiligaynon", "war": "Waray", "bik": "Bikol",
             "ilo": "Ilocano", "pag": "Pangasinan", "pam": "Kapampangan"}
TRANSLATIONS = Path("data/translations")


def latest(root):
    return sorted((p for p in Path(root).iterdir() if p.is_dir() and p.name[:4].isdigit()),
                  key=lambda p: p.stat().st_mtime)[-1]


def load_geom(path):
    g = shape(json.loads(path.read_text())["features"][0]["geometry"])
    shapely.prepare(g)
    return g


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", type=Path)
    ap.add_argument("--layers", type=Path)
    args = ap.parse_args()
    bundle = args.bundle or latest("data/site_export")
    layers = args.layers or latest("data/flood_layers")
    print(f"bundle: {bundle}\nlayers: {layers}")

    if SITE_DATA.exists():
        shutil.rmtree(SITE_DATA)       # derived copy; sources stay versioned under data/
    SITE_DATA.mkdir(parents=True)

    for f in ["threads.json", "posts.json", "funnel.json"]:
        # Re-serialize strictly: browsers reject NaN, which older bundles (2026-12-01_v2) contain
        obj = json.loads((bundle / f).read_text(), parse_constant=lambda c: None)
        (SITE_DATA / f).write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False))
    for f in layers.glob("*.geojson"):
        shutil.copy(f, SITE_DATA / f.name)

    # Extra-language translations: copy only entries whose source hash matches the published text
    posts = json.loads((SITE_DATA / "posts.json").read_text())
    hashes = {p["id"]: hashlib.sha1(p["text"].encode()).hexdigest() for p in posts}
    languages = []
    (SITE_DATA / "translations").mkdir()
    for code, name in LANGUAGES.items():
        src = TRANSLATIONS / f"posts_{code}.json"
        if not src.exists():
            continue
        cache = json.loads(src.read_text())
        out = {pid: (None if e.get("same") else e["text"]) for pid, e in cache.items()
               if pid in hashes and e["src_hash"] == hashes[pid]}
        if len(out) < len(posts):
            print(f"translations {code}: only {len(out)}/{len(posts)} posts — skipped until complete")
            continue
        (SITE_DATA / "translations" / f"{code}.json").write_text(json.dumps(out, ensure_ascii=False))
        languages.append({"code": code, "name": name})
    print(f"extra translation languages: {[l['code'] for l in languages] or 'none'}")

    # Tag markers against flood / coverage layers
    geoms = {key: (load_geom(layers / f"flood_{key}.geojson"), load_geom(layers / f"coverage_{key}.geojson"))
             for key, _, _ in EVENTS.values()}
    loc = json.loads((bundle / "locations.geojson").read_text())
    cases = Counter()
    for f in loc["features"]:
        p = f["properties"]
        key = EVENTS[p["event_label"]][0]
        flood, cover = geoms[key]
        r_km = RADIUS_KM.get(p.get("granularity"), DEFAULT_RADIUS_KM)
        area = Point(f["geometry"]["coordinates"]).buffer(r_km / 111.0)
        p["layer_case"] = ("flood" if flood.intersects(area)
                           else "dry" if cover.intersects(area) else "unobserved")
        p["radius_km"] = r_km
        cases[(key, p["layer_case"])] += 1
    (SITE_DATA / "locations.geojson").write_text(json.dumps(loc, ensure_ascii=False))

    manifest = {
        "bundle": bundle.name,
        "layers": layers.name,
        "events": [{"label": lbl, "key": k, "name": n, "color": c, "layer_source": LAYER_SOURCES[k]}
                   for lbl, (k, n, c) in EVENTS.items()],
        "radius_km": RADIUS_KM,
        "languages": languages,   # null value in <code>.json = post already in that language
        "case_counts": {f"{k}:{c}": n for (k, c), n in sorted(cases.items())},
    }
    (SITE_DATA / "manifest.json").write_text(json.dumps(manifest, indent=1))
    size = sum(p.stat().st_size for p in SITE_DATA.rglob('*') if p.is_file()) / 1e6
    print(f"cases: {dict(cases)}")
    print(f"wrote {SITE_DATA} ({size:.1f} MB)")


if __name__ == "__main__":
    main()
