"""
Filter the noisy gazetteer and re-scan threads.

Three filter layers attack the false-positive distribution observed in 14:

  1. STATIC STOPWORD FILTER (applied to the gazetteer before scan):
     - Drop entries whose lowercased name is a Tagalog function word
       (hindi, sila, talaga, siya, walang, parang, ano, pala, baka, iba, ...).
     - Drop entries matching sklearn's English stopword list
       (said, look, public, social, china, ...).
     - Drop single-token entries shorter than MIN_SINGLE_TOKEN_LEN chars
       (multi-word names are kept regardless of length since they're
       much less likely to collide with ordinary vocabulary).

  2. THREAD-LEVEL TIERED BARANGAY FILTER (applied after scan):
     A barangay match is only accepted if the same thread ALSO contains
     a hit on the barangay's parent region, province, municipality,
     or city. This enforces the "San Jose needs Camarines Sur context"
     rule — a lone 'San Jose' mention is dropped unless disambiguating
     admin context is present in the thread.

     Distinctive types (city, province, region, bridge, hospital, railway
     station, etc.) are always accepted — they don't need tier support.

Inputs:
  data/Gazetteer/gazetteer.parquet
  data/threads.parquet

Outputs:
  data/Gazetteer/gazetteer_filtered.parquet  — surviving gazetteer rows
  data/gazetteer_hits_filtered.parquet       — filtered per-thread hits
  data/gazetteer_filter_log.txt              — before/after report
"""

import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import ahocorasick
import pandas as pd
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

GAZETTEER_IN = "data/Gazetteer/gazetteer.parquet"
THREADS_PATH = "data/threads.parquet"
GAZETTEER_OUT = Path("data/Gazetteer/gazetteer_filtered.parquet")
HITS_OUT = Path("data/gazetteer_hits_filtered.parquet")
LOG_OUT = Path("data/gazetteer_filter_log.txt")

# ---------------------------------------------------------------------------
# Filter parameters
# ---------------------------------------------------------------------------

MIN_SINGLE_TOKEN_LEN = 5  # single-word names < 5 chars are dropped

# Tagalog function words, pronouns, particles, common verbs. Every entry
# here was confirmed to be colliding with Philippine place names.
TAGALOG_STOPWORDS = {
    # Pronouns
    "ako", "ikaw", "ka", "siya", "kami", "kayo", "sila", "tayo",
    "ko", "mo", "niya", "namin", "ninyo", "nila", "natin",
    "akin", "iyo", "kanya", "amin", "inyo", "kanila", "atin",
    # Articles, particles, conjunctions
    "ang", "ng", "nang", "sa", "mga", "ay", "nga", "pa", "na",
    "din", "rin", "lang", "daw", "raw", "po", "ho",
    "kasi", "kaya", "dahil", "pero", "at", "o", "pag",
    # Common verbs / existence
    "hindi", "oo", "wala", "walang", "may", "mayroon", "meron",
    "gusto", "ayaw", "alam", "kita",
    # Demonstratives / location
    "ito", "iyan", "iyon", "nito", "niyan", "niyon",
    "dito", "diyan", "doon", "dyan", "dun",
    # Question words
    "ano", "sino", "saan", "kailan", "bakit", "paano",
    "ilan", "alin", "kanino", "kumusta", "anong",
    # Time / quantity
    "ngayon", "kahapon", "bukas", "mamaya", "kanina",
    "lagi", "minsan", "laging", "palagi", "ilang",
    # Discourse particles / fillers
    "talaga", "parang", "baka", "pala", "iba", "ganun", "ganyan",
    "ganito", "sana", "siguro", "medyo", "masyado", "sobra",
    "nga", "naman", "rin", "din",
    # Common short words that are also barangays
    "bata", "buhay", "bahay", "anak", "puro", "lalo", "puso",
    "araw", "gabi", "umaga", "hapon", "gitna", "tapat",
    "puno", "baga", "bago", "luma", "malaki", "maliit",
    "mataas", "mababa", "malayo", "malapit",
    # Others observed in the histogram
    "pinas", "pang", "marcos", "kapehan", "dili",
}

# sklearn's English stopwords are frozen set of ~318 words.
ENGLISH_STOPWORDS_LOWER = {w.lower() for w in ENGLISH_STOP_WORDS}
# Add common English nouns/adjectives observed in the histogram as
# OSM generic-name false positives. The rule of thumb: if the name is
# a common English dictionary word that someone could plausibly use in
# everyday conversation, it's not a useful gazetteer entry on its own.
ENGLISH_STOPWORDS_LOWER |= {
    # Observed noisy generic OSM names
    "college", "information", "hospital", "security", "justice", "emergency",
    "sports", "stage", "terminal", "barangay", "tambay", "harris",
    "silang",  # also "silang" = "bright" / "ray" in Tagalog
    # Other common nouns that might be hiding in OSM entries
    "school", "clinic", "church", "plaza", "park", "market", "station",
    "bridge", "building", "center", "centre", "hall", "office", "store",
    "shop", "restaurant", "hotel", "bank", "court", "farm", "field",
    "garden", "house", "home", "road", "street", "avenue", "highway",
    "river", "lake", "mountain", "valley", "island", "beach", "coast",
    "port", "harbor", "harbour", "airport", "town", "city", "village",
    "main", "new", "old", "north", "south", "east", "west", "central",
    "upper", "lower", "big", "small", "high", "low", "front", "back",
    "side", "top", "bottom", "left", "right", "middle", "first", "second",
    "third", "fourth", "fifth", "last", "next", "private", "public",
    "national", "international", "regional", "local", "general", "special",
    # Observed from task #2 baseline
    "said", "look", "china", "social", "one", "two", "three",
    "come", "came", "coming", "use", "used", "using",
}

# Types that are always accepted even without tier support.
DISTINCTIVE_TYPES = {
    "psgc_reg", "psgc_prov", "psgc_city", "psgc_mun", "psgc_dist", "psgc_submun",
    "osm_place_city", "osm_place_state", "osm_place_town", "osm_place_island",
    "osm_bridge", "osm_hospital", "osm_hospital_way",
    "osm_university", "osm_university_way", "osm_college", "osm_college_way",
    "osm_railway_station",
    "osm_fire_station", "osm_fire_station_way",
    "osm_shelter", "osm_shelter_way",
    "osm_townhall", "osm_townhall_way",
}

# Types that need parent-admin tier support before being accepted.
TIERED_TYPES = {
    "psgc_bgy",
    "osm_place_village", "osm_place_hamlet",
    "osm_place_neighbourhood", "osm_place_quarter", "osm_place_suburb",
}

# Types we drop entirely at the filter stage — too noisy or too generic
# to be useful even with context. Road names in this category are almost
# always common words ("Sales Road", "Makati Avenue") that appear in
# everyday discussion.
DROPPED_TYPES = {
    "osm_road_motorway", "osm_road_trunk", "osm_road_primary",
    "osm_road_secondary",
    # Schools and clinics produced noise too; re-enable later if needed
    "osm_school", "osm_school_way",
    "osm_clinic", "osm_clinic_way",
    "osm_community_centre", "osm_community_centre_way",
    "osm_police", "osm_police_way",
}

# ---------------------------------------------------------------------------
# Static gazetteer filter
# ---------------------------------------------------------------------------

def filter_gazetteer(gz: pd.DataFrame, log):
    n0 = len(gz)

    # Drop rows in dropped types.
    mask_type = ~gz["type"].isin(DROPPED_TYPES)
    n_type = (~mask_type).sum()
    gz = gz[mask_type].copy()

    name_lc = gz["name"].astype(str).str.strip().str.lower()
    gz["_name_lc"] = name_lc

    # Drop Tagalog stopwords.
    mask_tl = ~name_lc.isin(TAGALOG_STOPWORDS)
    n_tl = (~mask_tl).sum()
    gz = gz[mask_tl]

    # Drop English stopwords.
    mask_en = ~gz["_name_lc"].isin(ENGLISH_STOPWORDS_LOWER)
    n_en = (~mask_en).sum()
    gz = gz[mask_en]

    # Drop single-word entries shorter than MIN_SINGLE_TOKEN_LEN.
    is_single = ~gz["_name_lc"].str.contains(r"\s", regex=True)
    too_short = is_single & (gz["_name_lc"].str.len() < MIN_SINGLE_TOKEN_LEN)
    n_short = too_short.sum()
    gz = gz[~too_short]

    log(f"Gazetteer filter results:")
    log(f"  Starting rows:                 {n0:,}")
    log(f"  Dropped by type (roads etc.):  {n_type:,}")
    log(f"  Dropped by Tagalog stopword:   {n_tl:,}")
    log(f"  Dropped by English stopword:   {n_en:,}")
    log(f"  Dropped by single-token < {MIN_SINGLE_TOKEN_LEN}:  {n_short:,}")
    log(f"  Surviving:                     {len(gz):,} "
        f"({100*len(gz)/n0:.1f}% of original)")

    return gz.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Scan (same as 14, but factored to reuse)
# ---------------------------------------------------------------------------

_word_char = re.compile(r"\w", re.UNICODE)


def is_word_boundary(text, start, end):
    before = start == 0 or not _word_char.match(text[start - 1])
    after = end == len(text) or not _word_char.match(text[end])
    return before and after


def build_automaton(gz):
    """Return (automaton, name_lc -> list of row indices)."""
    entry_map = defaultdict(list)
    for idx, row in gz.iterrows():
        name_lc = row["_name_lc"]
        if not name_lc:
            continue
        entry_map[name_lc].append(idx)
    A = ahocorasick.Automaton()
    for name_lc in entry_map:
        A.add_word(name_lc, name_lc)
    A.make_automaton()
    return A, entry_map


def scan_thread(text, automaton):
    if not isinstance(text, str) or not text:
        return Counter()
    text_lc = text.lower()
    counts = Counter()
    for end_idx, name_lc in automaton.iter(text_lc):
        start_idx = end_idx - len(name_lc) + 1
        if is_word_boundary(text_lc, start_idx, end_idx + 1):
            counts[name_lc] += 1
    return counts


# ---------------------------------------------------------------------------
# Tiered barangay filter
# ---------------------------------------------------------------------------

def build_parent_context_map(gz):
    """
    For each lowercased name in the gazetteer, compute:
      - the set of types it appears under (multi-type names exist)
      - for tiered-type entries, the set of parent admin names (lowercased)
        that would license the match

    Returns:
      name_types: name_lc -> set of types
      name_parents: name_lc -> set of parent admin name_lc strings
    """
    name_types = defaultdict(set)
    name_parents = defaultdict(set)

    for _, row in gz.iterrows():
        name_lc = row["_name_lc"]
        typ = row["type"]
        name_types[name_lc].add(typ)
        if typ in TIERED_TYPES:
            for col in ("municipality", "province", "region"):
                val = row.get(col)
                if isinstance(val, str) and val.strip():
                    # Strip parentheticals, lowercase
                    p = re.sub(r"\s*\(.*?\)\s*", " ", val.lower()).strip()
                    p = re.sub(r"\s+", " ", p)
                    if p:
                        name_parents[name_lc].add(p)
    return name_types, name_parents


def apply_tiered_filter(hits_by_thread, name_types, name_parents, log):
    """
    Given {thread_id: Counter({name_lc: count})}, apply the tiered rule:
      - A name is accepted if any of its types is in DISTINCTIVE_TYPES.
      - Otherwise (only tiered types), accepted iff any of its parent
        admin names appears as a distinctive match in the same thread.

    Returns: list of kept hit rows, plus counters for the report.
    """
    kept = []
    kept_distinctive = 0
    kept_tiered = 0
    dropped_tiered = 0

    for thread_id, counts in hits_by_thread.items():
        # 1) Identify all distinctive matches in this thread (they ground context)
        distinctive_names = set()
        for name_lc in counts:
            types = name_types.get(name_lc, set())
            if types & DISTINCTIVE_TYPES:
                distinctive_names.add(name_lc)

        # 2) Accept or reject each hit
        for name_lc, c in counts.items():
            types = name_types.get(name_lc, set())
            is_distinctive = bool(types & DISTINCTIVE_TYPES)
            if is_distinctive:
                kept.append((thread_id, name_lc, c, "distinctive"))
                kept_distinctive += 1
                continue
            # tiered: need a parent in distinctive_names
            parents = name_parents.get(name_lc, set())
            if parents & distinctive_names:
                kept.append((thread_id, name_lc, c, "tiered_ok"))
                kept_tiered += 1
            else:
                dropped_tiered += 1

    log(f"  Kept (distinctive):            {kept_distinctive:,}")
    log(f"  Kept (tiered w/ parent):       {kept_tiered:,}")
    log(f"  Dropped (tiered w/o parent):   {dropped_tiered:,}")
    log(f"  Total kept rows:               {len(kept):,}")
    return kept


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    t0 = time.time()
    report = []

    def log(msg):
        print(msg)
        report.append(msg)

    log("=" * 60)
    log("GAZETTEER FILTER + RESCAN")
    log("=" * 60)

    log("\n--- Loading ---")
    gz = pd.read_parquet(GAZETTEER_IN)
    threads = pd.read_parquet(THREADS_PATH)
    log(f"Gazetteer rows in: {len(gz):,}")
    log(f"Threads:           {len(threads):,}")

    log("\n--- Static filters on gazetteer ---")
    gz_f = filter_gazetteer(gz, log)

    gz_f.to_parquet(GAZETTEER_OUT, index=False)
    log(f"Saved filtered gazetteer -> {GAZETTEER_OUT}")

    log("\n--- Building automaton ---")
    automaton, entry_map = build_automaton(gz_f)
    log(f"Distinct lowercased names in automaton: {len(entry_map):,}")

    log("\n--- Building parent-context lookup ---")
    name_types, name_parents = build_parent_context_map(gz_f)
    tiered_names_with_parents = sum(1 for v in name_parents.values() if v)
    log(f"Tiered names with parent admin context: {tiered_names_with_parents:,}")

    log("\n--- Scanning threads ---")
    t_scan = time.time()
    hits_by_thread = {}
    per_thread_unique = []
    threads_with_any = 0
    for i, (_, row) in enumerate(threads.iterrows()):
        if i and i % 10000 == 0:
            log(f"  {i:,} / {len(threads):,}")
        counts = scan_thread(row["thread_text"], automaton)
        if counts:
            hits_by_thread[row["thread_id"]] = counts
            per_thread_unique.append(len(counts))
            threads_with_any += 1
        else:
            per_thread_unique.append(0)
    log(f"Scan time: {time.time() - t_scan:.1f}s")
    log(f"Pre-tier: threads with any hit: {threads_with_any:,}")

    log("\n--- Applying tiered barangay filter ---")
    kept = apply_tiered_filter(hits_by_thread, name_types, name_parents, log)

    # Materialize as a DataFrame with event metadata
    kept_df = pd.DataFrame(kept, columns=["thread_id", "matched_name", "count_in_thread", "tier"])
    meta = threads[["thread_id", "event_label", "subreddit"]]
    kept_df = kept_df.merge(meta, on="thread_id", how="left")

    # Attach representative type + parent info for readability
    rep_type = {n: sorted(t)[0] for n, t in name_types.items()}  # arbitrary but stable
    kept_df["representative_type"] = kept_df["matched_name"].map(rep_type)

    log("\n--- Final stats ---")
    final_threads = kept_df["thread_id"].nunique()
    log(f"Threads with >=1 surviving hit: {final_threads:,} / {len(threads):,} "
        f"({100*final_threads/len(threads):.1f}%)")
    log(f"Total surviving hit rows:       {len(kept_df):,}")

    log("\n--- Per-event thread hit rate (after filter) ---")
    tids = set(kept_df["thread_id"].unique())
    threads["has_hit"] = threads["thread_id"].isin(tids)
    per_event = threads.groupby("event_label").agg(
        threads=("thread_id", "count"),
        hits=("has_hit", "sum"),
    )
    per_event["hit_rate_pct"] = (100 * per_event["hits"] / per_event["threads"]).round(1)
    log(per_event.to_string())

    log("\n--- Top 30 surviving gazetteer entries (by total hit count) ---")
    top = (kept_df.groupby("matched_name")
           .agg(total_hits=("count_in_thread", "sum"),
                thread_hits=("thread_id", "nunique"),
                rep_type=("representative_type", "first"))
           .sort_values("total_hits", ascending=False)
           .head(30))
    log(top.to_string())

    log("\n--- Hits by representative type ---")
    bytype = (kept_df.groupby("representative_type")
              .agg(entries=("matched_name", "nunique"),
                   total_hits=("count_in_thread", "sum"),
                   threads=("thread_id", "nunique"))
              .sort_values("total_hits", ascending=False))
    log(bytype.to_string())

    # --- Save ---
    kept_df.to_parquet(HITS_OUT, index=False)
    log(f"\nSaved -> {HITS_OUT}  ({len(kept_df):,} rows)")

    # Char-volume estimate for the LLM pass: total chars of all threads
    # that still have at least one hit.
    target_threads = threads[threads["has_hit"]]
    total_chars = int(target_threads["total_chars"].sum())
    mean_chars = target_threads["total_chars"].mean()
    log(f"\n--- LLM input volume estimate (pre comment-filter) ---")
    log(f"Threads flagged: {len(target_threads):,}")
    log(f"Total chars:     {total_chars:,}")
    log(f"Mean chars:      {mean_chars:,.0f}")
    log(f"Rough tokens:    ~{total_chars // 4:,}")

    log(f"\nElapsed: {time.time() - t0:.1f}s")

    with open(LOG_OUT, "w") as f:
        f.write("\n".join(report))


if __name__ == "__main__":
    main()
