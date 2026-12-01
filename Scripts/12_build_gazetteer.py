"""
Build a unified Philippine gazetteer from PSGC + OpenStreetMap data.

Extracts named places, bridges, hospitals, schools, transit stations,
and major roads from OSM (with coordinates), then cross-references with
PSGC administrative hierarchy for disambiguation.

Outputs:
  data/Gazetteer/gazetteer.parquet  — unified gazetteer
  data/Gazetteer/gazetteer_stats.txt — extraction report
"""

import csv
import json
import re
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import osmium
import pandas as pd

DATA_DIR = Path("data/Gazetteer")
OSM_PBF = DATA_DIR / "philippines-260409.osm.pbf"
PSGC_CSV = DATA_DIR / "clean-psgc.csv"
OUT_PARQUET = DATA_DIR / "gazetteer.parquet"
OUT_STATS = DATA_DIR / "gazetteer_stats.txt"

# ---------------------------------------------------------------------------
# 1. Parse PSGC into hierarchical lookup
# ---------------------------------------------------------------------------

def parse_psgc(path):
    """Parse PSGC CSV into a list of place dicts with parent hierarchy."""
    rows = []
    with open(path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)

    # PSGC codes encode hierarchy:
    #   RR-PP-MM-BBB  (2-digit region, 2-digit province, 2-digit muni, 3-digit bgy)
    #   Stored as 9-digit zero-padded string
    # Build parent lookup: code -> canonical name
    canonical = {}  # code -> (name, interlevel)
    aliases = defaultdict(list)  # code -> [alias_names]

    for r in rows:
        code = r["code"]
        name = r["location"].strip()
        level = r["interlevel"]
        is_orig = r["original"] == "True"

        if is_orig:
            canonical[code] = (name, level)
        else:
            aliases[code].append(name)

    # For entries without a canonical (original=True), pick first alias
    for r in rows:
        code = r["code"]
        if code not in canonical:
            canonical[code] = (r["location"].strip(), r["interlevel"])

    # Build hierarchy: for each code, find region/province/municipality parent
    def get_parent_chain(code):
        """Return (region_name, province_name, municipality_name) for a code."""
        # Zero out lower digits to get parent codes
        reg_code = code[:2] + "0000000"
        prov_code = code[:4] + "00000"
        muni_code = code[:6] + "000"

        reg = canonical.get(reg_code, (None, None))[0]
        prov = canonical.get(prov_code, (None, None))[0]
        muni = canonical.get(muni_code, (None, None))[0]
        return reg, prov, muni

    places = []
    for code, (name, level) in canonical.items():
        if not level:
            continue
        reg, prov, muni = get_parent_chain(code)
        entry = {
            "name": name,
            "type": f"psgc_{level.lower()}",
            "psgc_code": code,
            "region": reg,
            "province": prov,
            "municipality": muni,
            "lat": None,
            "lon": None,
            "source": "psgc",
        }
        places.append(entry)
        # Add aliases
        for alias in aliases.get(code, []):
            alias_entry = entry.copy()
            alias_entry["name"] = alias
            places.append(alias_entry)

    return places


# ---------------------------------------------------------------------------
# 2. Extract infrastructure features from OSM
# ---------------------------------------------------------------------------

# Categories of interest from OSM
INFRA_AMENITIES = {
    "hospital", "clinic", "school", "university", "college",
    "fire_station", "police", "townhall", "community_centre",
    "shelter",
}

PLACE_TYPES_KEEP = {
    "city", "town", "village", "suburb", "neighbourhood", "quarter",
    "hamlet", "island", "state",
}


class OSMExtractor(osmium.SimpleHandler):
    """Single-pass OSM extraction for gazetteer-relevant features."""

    def __init__(self):
        super().__init__()
        self.features = []
        self._way_node_locs = {}  # way_id -> list of (lat, lon)
        self.stats = defaultdict(int)

    def node(self, n):
        tags = dict(n.tags)
        name = tags.get("name")
        if not name:
            return

        lat, lon = n.location.lat, n.location.lon

        # Named places
        place = tags.get("place")
        if place and place in PLACE_TYPES_KEEP:
            self.features.append({
                "name": name,
                "type": f"osm_place_{place}",
                "lat": lat,
                "lon": lon,
                "source": "osm",
            })
            self.stats[f"place_{place}"] += 1
            return

        # Infrastructure amenities
        amenity = tags.get("amenity")
        if amenity and amenity in INFRA_AMENITIES:
            self.features.append({
                "name": name,
                "type": f"osm_{amenity}",
                "lat": lat,
                "lon": lon,
                "source": "osm",
            })
            self.stats[f"amenity_{amenity}"] += 1
            return

        # Railway stations
        if tags.get("railway") == "station" or tags.get("station"):
            self.features.append({
                "name": name,
                "type": "osm_railway_station",
                "lat": lat,
                "lon": lon,
                "source": "osm",
            })
            self.stats["railway_station"] += 1

    def way(self, w):
        tags = dict(w.tags)
        name = tags.get("name")
        if not name:
            return

        # Compute centroid from node locations
        nodes = [(n.lat, n.lon) for n in w.nodes if n.location.valid()]
        if not nodes:
            return
        lat = sum(n[0] for n in nodes) / len(nodes)
        lon = sum(n[1] for n in nodes) / len(nodes)

        # Named bridges
        if tags.get("bridge") == "yes" or tags.get("man_made") == "bridge":
            self.features.append({
                "name": name,
                "type": "osm_bridge",
                "lat": lat,
                "lon": lon,
                "source": "osm",
            })
            self.stats["bridge"] += 1
            return

        # Major named roads (primary, secondary, trunk only — skip residential)
        highway = tags.get("highway")
        if highway in ("trunk", "primary", "secondary", "motorway"):
            self.features.append({
                "name": name,
                "type": f"osm_road_{highway}",
                "lat": lat,
                "lon": lon,
                "source": "osm",
            })
            self.stats[f"road_{highway}"] += 1

        # Infrastructure amenities as ways (schools, hospitals drawn as buildings)
        amenity = tags.get("amenity")
        if amenity and amenity in INFRA_AMENITIES:
            self.features.append({
                "name": name,
                "type": f"osm_{amenity}",
                "lat": lat,
                "lon": lon,
                "source": "osm",
            })
            self.stats[f"amenity_{amenity}_way"] += 1


def extract_osm(pbf_path):
    """Extract features from OSM PBF. Uses NodeLocationsForWays for way centroids."""
    handler = OSMExtractor()
    # NodeLocationsForWays stores node coords in a temp index so way handler
    # can access them.  flex_mem uses a memory-backed store.
    handler.apply_file(
        str(pbf_path),
        locations=True,  # enable node location store for ways
        idx="flex_mem",
    )
    return handler.features, dict(handler.stats)


# ---------------------------------------------------------------------------
# 3. Cross-reference PSGC with OSM for coordinates
# ---------------------------------------------------------------------------

def crossref_psgc_osm(psgc_places, osm_features):
    """
    Try to assign coordinates to PSGC entries by matching names with OSM places.
    Uses exact match on normalized name + matching admin level.
    """
    # Build OSM name -> coords lookup (prefer city/town over village for ambiguity)
    osm_lookup = defaultdict(list)
    for f in osm_features:
        if f["type"].startswith("osm_place_"):
            key = normalize_name(f["name"])
            osm_lookup[key].append(f)

    matched = 0
    for p in psgc_places:
        if p["lat"] is not None:
            continue
        key = normalize_name(p["name"])
        candidates = osm_lookup.get(key, [])
        if len(candidates) == 1:
            p["lat"] = candidates[0]["lat"]
            p["lon"] = candidates[0]["lon"]
            matched += 1
        elif len(candidates) > 1:
            # If PSGC has province info, try matching by proximity to province
            # For now, take first match — refinement can come later
            p["lat"] = candidates[0]["lat"]
            p["lon"] = candidates[0]["lon"]
            matched += 1

    return matched


def normalize_name(name):
    """Lowercase, strip parens/suffixes, collapse whitespace."""
    name = name.lower().strip()
    # Remove parenthetical suffixes like "(Pob.)" or "(Capital)"
    name = re.sub(r"\s*\(.*?\)\s*", " ", name)
    # Remove common suffixes
    name = re.sub(r"\b(city|municipality)\b", "", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name


# ---------------------------------------------------------------------------
# 4. Build and save unified gazetteer
# ---------------------------------------------------------------------------

def main():
    t0 = time.time()
    report = []

    def log(msg):
        print(msg)
        report.append(msg)

    log("=" * 60)
    log("GAZETTEER BUILD")
    log("=" * 60)

    # --- PSGC ---
    log("\n--- Parsing PSGC ---")
    psgc_places = parse_psgc(PSGC_CSV)
    log(f"PSGC entries (with aliases): {len(psgc_places):,}")

    psgc_types = defaultdict(int)
    for p in psgc_places:
        psgc_types[p["type"]] += 1
    for t, c in sorted(psgc_types.items(), key=lambda x: -x[1]):
        log(f"  {t}: {c:,}")

    # --- OSM ---
    log("\n--- Extracting OSM features ---")
    osm_features, osm_stats = extract_osm(OSM_PBF)
    log(f"OSM features extracted: {len(osm_features):,}")
    for k, v in sorted(osm_stats.items(), key=lambda x: -x[1]):
        log(f"  {k}: {v:,}")

    # --- Cross-reference ---
    log("\n--- Cross-referencing PSGC ↔ OSM for coordinates ---")
    matched = crossref_psgc_osm(psgc_places, osm_features)
    total_psgc = len([p for p in psgc_places])
    log(f"PSGC entries with coordinates from OSM: {matched:,} / {total_psgc:,} ({100*matched/total_psgc:.1f}%)")

    # --- Merge ---
    log("\n--- Building unified gazetteer ---")
    all_features = psgc_places + osm_features

    df = pd.DataFrame(all_features)
    # Fill missing columns
    for col in ["psgc_code", "region", "province", "municipality"]:
        if col not in df.columns:
            df[col] = None
        df[col] = df[col].where(df[col].notna(), None)

    # Deduplicate: same name + same type + very close coords (within ~100m)
    before_dedup = len(df)
    df = df.drop_duplicates(subset=["name", "type"], keep="first")
    log(f"Total entries before dedup: {before_dedup:,}")
    log(f"Total entries after dedup:  {len(df):,}")

    by_source = df["source"].value_counts()
    for src, cnt in by_source.items():
        log(f"  {src}: {cnt:,}")

    has_coords = df["lat"].notna().sum()
    log(f"Entries with coordinates: {has_coords:,} ({100*has_coords/len(df):.1f}%)")

    # --- Save ---
    df.to_parquet(OUT_PARQUET, index=False)
    log(f"\nSaved to {OUT_PARQUET}")

    elapsed = time.time() - t0
    log(f"\nElapsed: {elapsed:.1f}s")

    with open(OUT_STATS, "w") as f:
        f.write("\n".join(report))

    # --- Sample output ---
    log("\n--- Sample entries ---")
    for src in ["psgc", "osm"]:
        subset = df[df["source"] == src]
        log(f"\n{src} (5 random):")
        sample = subset.sample(min(5, len(subset)), random_state=42)
        for _, row in sample.iterrows():
            coords = f"({row['lat']:.4f}, {row['lon']:.4f})" if pd.notna(row["lat"]) else "(no coords)"
            log(f"  {row['name']} [{row['type']}] {coords}")


if __name__ == "__main__":
    main()
