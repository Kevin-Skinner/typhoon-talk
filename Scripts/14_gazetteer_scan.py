"""
Naive gazetteer scan: find every mention of a Philippine place/infrastructure
name in each Reddit thread.

Uses Aho-Corasick for O(text) multi-pattern matching. Case-insensitive,
with word-boundary post-filtering to avoid substring matches inside larger
words (e.g., "Bani" shouldn't match inside "banished").

This is the HIGH-RECALL pre-filter. Downstream work will decide what to do
with the results — the point of this step is to measure the hit volume and
false positive distribution before committing to an LLM pass.

Inputs:
  data/threads.parquet        — one row per thread
  data/Gazetteer/gazetteer.parquet — 135K-entry gazetteer

Outputs:
  data/gazetteer_hits.parquet       — one row per (thread, matched_name)
  data/gazetteer_hit_histogram.csv  — per-entry hit counts (which names
                                      are most/least productive)
  data/gazetteer_scan_log.txt       — summary stats + spot check
"""

import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import ahocorasick
import pandas as pd

THREADS_PATH = "data/threads.parquet"
GAZETTEER_PATH = "data/Gazetteer/gazetteer.parquet"
OUT_HITS = Path("data/gazetteer_hits.parquet")
OUT_HIST = Path("data/gazetteer_hit_histogram.csv")
OUT_LOG = Path("data/gazetteer_scan_log.txt")

# Minimum pattern length — drop 1-2 char names outright (pure noise).
MIN_NAME_LEN = 3

# Word-boundary characters. A match is accepted only if the character
# immediately before/after the match span is NOT alphanumeric.
# This is a lightweight Unicode-aware boundary check (Python's \b with
# re.UNICODE is good enough here).
_word_char = re.compile(r"\w", re.UNICODE)


def is_word_boundary(text: str, start: int, end: int) -> bool:
    """True if the match at text[start:end] is bounded by non-word chars."""
    before_ok = start == 0 or not _word_char.match(text[start - 1])
    after_ok = end == len(text) or not _word_char.match(text[end])
    return before_ok and after_ok


def build_automaton(gazetteer: pd.DataFrame):
    """
    Build an Aho-Corasick automaton over lowercased gazetteer names.

    Returns (automaton, entry_map) where entry_map is a dict:
        lowercased_name -> list of gazetteer row indices
    (multiple entries can share the same name — e.g. all the "San Jose"s)
    """
    entry_map = defaultdict(list)
    for idx, row in gazetteer.iterrows():
        name = row["name"]
        if not isinstance(name, str):
            continue
        name_lc = name.strip().lower()
        if len(name_lc) < MIN_NAME_LEN:
            continue
        entry_map[name_lc].append(idx)

    A = ahocorasick.Automaton()
    for name_lc in entry_map:
        # payload is the name itself — resolve back to entries via entry_map
        A.add_word(name_lc, name_lc)
    A.make_automaton()
    return A, entry_map


def scan_thread(text: str, automaton, entry_map):
    """
    Scan one thread text and return a list of unique matched gazetteer
    name strings (lowercased) along with their occurrence counts.

    Returns a Counter: {name_lc: count_in_thread}
    """
    if not isinstance(text, str) or not text:
        return Counter()
    text_lc = text.lower()
    counts = Counter()
    for end_idx, name_lc in automaton.iter(text_lc):
        start_idx = end_idx - len(name_lc) + 1
        if is_word_boundary(text_lc, start_idx, end_idx + 1):
            counts[name_lc] += 1
    return counts


def main():
    t0 = time.time()
    report = []

    def log(msg):
        print(msg)
        report.append(msg)

    log("=" * 60)
    log("GAZETTEER SCAN (naive, high-recall)")
    log("=" * 60)

    # --- Load inputs ---
    log("\n--- Loading inputs ---")
    gazetteer = pd.read_parquet(GAZETTEER_PATH)
    threads = pd.read_parquet(THREADS_PATH)
    log(f"Gazetteer entries: {len(gazetteer):,}")
    log(f"Threads:           {len(threads):,}")

    # --- Build automaton ---
    log("\n--- Building Aho-Corasick automaton ---")
    t_build = time.time()
    automaton, entry_map = build_automaton(gazetteer)
    log(f"Unique lowercased names (MIN_LEN={MIN_NAME_LEN}): {len(entry_map):,}")
    log(f"Build time: {time.time() - t_build:.1f}s")

    dropped = len(gazetteer) - sum(len(v) for v in entry_map.values())
    log(f"Gazetteer rows dropped by length filter: {dropped:,}")

    # --- Scan threads ---
    log("\n--- Scanning threads ---")
    t_scan = time.time()

    hit_rows = []          # one row per (thread, matched name) — the main output
    entry_hit_counter = Counter()  # global histogram: name_lc -> total hits across all threads
    entry_thread_counter = Counter()  # name_lc -> number of threads containing it
    threads_with_any_hit = 0
    per_thread_unique_hits = []   # number of distinct gazetteer names per thread
    per_thread_total_hits = []    # total occurrences per thread

    for i, (_, row) in enumerate(threads.iterrows()):
        if i and i % 5000 == 0:
            elapsed = time.time() - t_scan
            rate = i / elapsed
            eta = (len(threads) - i) / rate
            log(f"  {i:,} / {len(threads):,} threads "
                f"({rate:.0f}/s, ETA {eta:.0f}s)")

        counts = scan_thread(row["thread_text"], automaton, entry_map)
        if not counts:
            per_thread_unique_hits.append(0)
            per_thread_total_hits.append(0)
            continue

        threads_with_any_hit += 1
        per_thread_unique_hits.append(len(counts))
        per_thread_total_hits.append(sum(counts.values()))

        for name_lc, count in counts.items():
            entry_hit_counter[name_lc] += count
            entry_thread_counter[name_lc] += 1
            hit_rows.append({
                "thread_id": row["thread_id"],
                "event_label": row["event_label"],
                "subreddit": row["subreddit"],
                "matched_name": name_lc,
                "count_in_thread": count,
            })

    log(f"Scan time: {time.time() - t_scan:.1f}s")

    # --- Summary stats ---
    log("\n--- Summary ---")
    log(f"Threads with any hit:        {threads_with_any_hit:,} / {len(threads):,} "
        f"({100 * threads_with_any_hit / len(threads):.1f}%)")
    log(f"Total match rows:            {len(hit_rows):,}")
    log(f"Distinct gazetteer entries hit: {len(entry_hit_counter):,} / {len(entry_map):,} "
        f"({100 * len(entry_hit_counter) / len(entry_map):.1f}%)")

    hits_df = pd.DataFrame(hit_rows)

    # --- Per-thread hit distribution ---
    log("\n--- Per-thread unique-name hits (distribution) ---")
    uh = pd.Series(per_thread_unique_hits)
    log(uh.describe().round(1).to_string())
    buckets = pd.cut(
        uh,
        bins=[-1, 0, 1, 2, 5, 10, 25, 10_000],
        labels=["0", "1", "2", "3-5", "6-10", "11-25", "26+"],
    )
    log("\nBucketed:")
    log(buckets.value_counts().sort_index().to_string())

    # --- Per-event hit rate ---
    log("\n--- Per-event thread hit rate ---")
    # Merge per-thread unique hit counts back with events
    threads_with_hit_flags = threads[["thread_id", "event_label"]].copy()
    threads_with_hit_flags["unique_hits"] = uh.values
    per_event = threads_with_hit_flags.groupby("event_label").agg(
        threads=("thread_id", "count"),
        threads_with_hit=("unique_hits", lambda s: (s > 0).sum()),
    )
    per_event["hit_rate_pct"] = (
        100 * per_event["threads_with_hit"] / per_event["threads"]
    ).round(1)
    log(per_event.to_string())

    # --- Per-entry histogram ---
    log("\n--- Histogram: most productive gazetteer entries ---")
    log("(top 30 by total hits — these dominate the result set)")

    # Join back to gazetteer to get type info. A name_lc may correspond to
    # multiple gazetteer rows; collapse to most common type across those.
    hist_rows = []
    for name_lc, total_hits in entry_hit_counter.most_common():
        gz_indices = entry_map[name_lc]
        types = [gazetteer.loc[idx, "type"] for idx in gz_indices]
        # Representative type — whichever appears most, break ties with first
        type_counter = Counter(types)
        rep_type = type_counter.most_common(1)[0][0]
        hist_rows.append({
            "matched_name": name_lc,
            "total_hits": total_hits,
            "thread_hits": entry_thread_counter[name_lc],
            "gazetteer_rows": len(gz_indices),
            "representative_type": rep_type,
            "all_types": ",".join(sorted(set(types))),
        })

    hist_df = pd.DataFrame(hist_rows)
    top30 = hist_df.head(30)
    log(top30[["matched_name", "total_hits", "thread_hits", "gazetteer_rows", "representative_type"]].to_string(index=False))

    # --- Type breakdown of hits ---
    log("\n--- Hit volume by representative gazetteer type ---")
    type_volume = hist_df.groupby("representative_type").agg(
        entries_hit=("matched_name", "count"),
        total_hits=("total_hits", "sum"),
        total_thread_hits=("thread_hits", "sum"),
    ).sort_values("total_hits", ascending=False)
    log(type_volume.to_string())

    # --- Save outputs ---
    log("\n--- Saving outputs ---")
    hits_df.to_parquet(OUT_HITS, index=False)
    log(f"Wrote {OUT_HITS} ({len(hits_df):,} rows)")
    hist_df.to_csv(OUT_HIST, index=False)
    log(f"Wrote {OUT_HIST} ({len(hist_df):,} rows)")

    log(f"\nTotal elapsed: {time.time() - t0:.1f}s")

    with open(OUT_LOG, "w") as f:
        f.write("\n".join(report))


if __name__ == "__main__":
    main()
