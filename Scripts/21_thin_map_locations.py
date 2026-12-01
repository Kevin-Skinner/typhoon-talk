"""
21_thin_map_locations.py — Thin within-thread map markers and apply
contextual snaps so each thread renders as a small set of distinct,
meaningful points rather than a redundant pile.

Why: the default join in `data/map_locations.parquet` produces one row per
LLM-extracted location with naive type-priority disambiguation. For threads
that mention nested places (barangay + parent municipality + parent
province), this stacks several near-coincident markers on top of each other
and clutters the map. Long linear features like the Maharlika Highway also
geocode to whatever segment the gazetteer happens to surface first, which
can land far from the thread's actual context.

Rules:
  A. Drop province-level rows in any thread that has a finer-grained row.
     A "Camarines Sur" centroid adds nothing when Sipocot/Ragay are present.
  B. Collapse near-coincident rows within a thread (within ~3 km), keeping
     the highest-priority row. POIs (bridge/hospital/school/station) > road
     > municipality/city > barangay/neighborhood > province > region.
     Municipality is preferred over barangay at the same point because
     the parent place is more recognizable for slide visualization.

Manual snaps:
  thread 102 'maharlika highway' → Bicol primary-road segment (13.14, 123.71)
    The default joiner picked an OSM bridge in Calabarzon (14.19, 121.14);
    the thread's evidence quote anchors the bottleneck explicitly to the
    "Sipocot area" in Camarines Sur.

Inputs (read-only):
  - data/map_locations.parquet : canonical geocoded location-thread pairs
  - data/phase1_results.jsonl  : Phase 1 LLM granularity per location

Outputs (versioned, never overwritten):
  - data/map_locations_<DATE>.parquet
"""

import json
import math
from pathlib import Path

import pandas as pd

VERSION = "2026-04-26"
LOCS_IN = Path("data/map_locations.parquet")
PHASE1_PATH = Path("data/phase1_results.jsonl")
LOCS_OUT = Path(f"data/map_locations_{VERSION}.parquet")

MANUAL_SNAPS: dict[tuple[int, str], tuple[float, float]] = {
    (102, "maharlika highway"): (13.141117, 123.712479),
}

PRIORITY = {
    "bridge": 0, "hospital": 0, "school": 0, "station": 0,
    "road": 1,
    "city": 2, "municipality": 2,
    "neighborhood": 3, "barangay": 3,
    "island": 4,
    "province": 5,
    "region": 6,
}
PROVINCE_PRI = PRIORITY["province"]
DEFAULT_PRI = PRIORITY["province"]
COLOCATION_KM = 5.0


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    R = 6371.0
    dLat = math.radians(lat2 - lat1)
    dLon = math.radians(lon2 - lon1)
    a = (math.sin(dLat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dLon / 2) ** 2)
    return 2 * R * math.asin(math.sqrt(a))


def load_granularity() -> dict[str, dict[str, str]]:
    """thread_id -> {location_name_lower: granularity}"""
    out: dict[str, dict[str, str]] = {}
    with open(PHASE1_PATH) as f:
        for line in f:
            rec = json.loads(line)
            tid = rec.get("thread_id")
            if not tid:
                continue
            res = rec.get("result") or {}
            for loc in res.get("locations", []):
                if loc.get("genuine"):
                    out.setdefault(tid, {})[loc["name"].lower()] = loc.get("granularity", "")
    return out


def thin_thread(group: pd.DataFrame) -> pd.DataFrame:
    g = group.sort_values("_priority").copy()

    # Rule A
    if (g["_priority"] < PROVINCE_PRI).any():
        g = g[g["_priority"] < PROVINCE_PRI]

    # Rule B
    kept_idx: list = []
    kept_pts: list[tuple[float, float]] = []
    for idx, row in g.iterrows():
        too_close = any(
            haversine_km(row["lat"], row["lon"], lat, lon) < COLOCATION_KM
            for lat, lon in kept_pts
        )
        if not too_close:
            kept_idx.append(idx)
            kept_pts.append((row["lat"], row["lon"]))

    return g.loc[kept_idx]


def main():
    if LOCS_OUT.exists():
        raise SystemExit(
            f"Refusing to overwrite {LOCS_OUT}. Bump VERSION at the top of this script."
        )

    locs = pd.read_parquet(LOCS_IN)
    n_threads_in = locs["thread_index"].nunique()
    print(f"Loaded {len(locs)} location-thread pairs across {n_threads_in} threads")

    # Manual snaps
    for (ti, name), (lat, lon) in MANUAL_SNAPS.items():
        mask = (locs["thread_index"] == ti) & (locs["location_name"].str.lower() == name)
        n = int(mask.sum())
        if n:
            locs.loc[mask, "lat"] = lat
            locs.loc[mask, "lon"] = lon
            print(f"  manual snap: thread {ti} '{name}' → ({lat:.4f}, {lon:.4f}) [{n} row(s)]")

    # Granularity → priority
    gran = load_granularity()
    def get_pri(row):
        g = gran.get(row["thread_id"], {}).get(row["location_name"].lower(), "")
        return PRIORITY.get(g, DEFAULT_PRI)
    locs["_priority"] = locs.apply(get_pri, axis=1)

    parts = [thin_thread(g) for _, g in locs.groupby("thread_index")]
    thinned = pd.concat(parts, ignore_index=True).drop(columns=["_priority"])

    n_threads_out = thinned["thread_index"].nunique()
    print(f"\nAfter thinning: {len(thinned)} pairs across {n_threads_out} threads")
    print("Per-thread marker count distribution:")
    counts = thinned.groupby("thread_index").size()
    print(counts.describe().round(2).to_string())

    thinned.to_parquet(LOCS_OUT, index=False)
    print(f"\nWrote {LOCS_OUT}")

    # Spot check
    t102 = thinned[thinned["thread_index"] == 102][["location_name", "lat", "lon"]]
    print(f"\nThread 102 markers after thinning ({len(t102)} rows):")
    print(t102.to_string(index=False))


if __name__ == "__main__":
    main()
