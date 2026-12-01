#!/usr/bin/env python3
"""
07b_topic_assign.py — Phase 2: Assign all ~1.55M posts to nearest topic centroid.

Reads Phase 1 outputs from data/topic_model_phase1/.
Processes one event at a time to stay under 10 GB RSS.
Every post gets assigned (no noise class — nearest centroid wins).

Outputs:
  - Console: top 30 topics, infra-flagged topics, prevalence table
  - data/topic_model_phase1/full_assignments.parquet  (event_label, topic columns)
"""

import gc
import json
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reddit.duckdb"
PHASE1_DIR = Path(__file__).resolve().parent.parent / "data" / "topic_model_phase1"
EXCLUDE_EVENT = "ondoy_2009"

TOP_N_PRINT = 30

INFRA_KEYWORDS = {
    "road", "roads", "bridge", "bridges", "highway", "freeway",
    "flood", "flooded", "flooding", "floodwater",
    "power", "electricity", "blackout", "outage", "brownout",
    "water", "supply", "drinking",
    "hospital", "clinic", "medical", "health",
    "school", "building", "shelter", "evacuation", "evacuate",
    "rescue", "relief", "aid", "donate", "donation",
    "transport", "transportation", "bus", "train", "mrt", "lrt",
    "airport", "flight", "flights", "canceled", "cancelled", "stranded",
    "signal", "internet", "wifi", "cell", "network", "telco",
    "sewage", "drainage", "dam", "dike", "levee",
    "infrastructure", "accessible", "accessibility", "disabled",
    "wheelchair", "pwd", "mobility",
    "kalsada", "tulay", "baha", "kuryente", "likas", "ospital",
    "kalye", "sasakyan",
}

SHORT_LABELS = {
    "Baseline — Nov 2015": "Base2015",
    "Baseline — Nov 2019": "Base2019",
    "Baseline — Nov 2022": "Base2022",
    "Typhoon Kristine (Trami)": "Kristine",
    "Typhoon Odette (Rai)": "Odette",
    "Typhoon Rolly/Ulysses (Goni/Vamco)": "Rolly/Uly",
    "Typhoon Yolanda (Haiyan)": "Yolanda",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def timer(label: str):
    class _Timer:
        def __enter__(self):
            self.t0 = time.perf_counter()
            print(f"\n>>> {label} ...", flush=True)
            return self
        def __exit__(self, *_):
            elapsed = time.perf_counter() - self.t0
            print(f"    done in {elapsed:.1f}s", flush=True)
    return _Timer()


def mem_gb():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1_048_576
    except Exception:
        return float("nan")


def print_mem(tag: str = ""):
    print(f"    [RSS {mem_gb():.2f} GB] {tag}", flush=True)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    t_total = time.perf_counter()

    # ------------------------------------------------------------------
    # Load Phase 1 outputs (tiny — centroids + metadata)
    # ------------------------------------------------------------------
    with timer("Loading Phase 1 outputs"):
        centroids = np.load(PHASE1_DIR / "centroids.npy")
        print(f"    Centroids: {centroids.shape}")

        with open(PHASE1_DIR / "topic_labels.json") as f:
            unique_topics = json.load(f)
        print(f"    Topic labels: {len(unique_topics)}")

        topic_info = pd.read_csv(PHASE1_DIR / "topic_info.csv")
        print(f"    Topic info: {len(topic_info)} rows")

        with open(PHASE1_DIR / "topic_terms.json") as f:
            topic_terms = json.load(f)
        print(f"    Topic terms: {len(topic_terms)} topics")

        print_mem("after loading phase 1")

    # ------------------------------------------------------------------
    # Get event labels from DB
    # ------------------------------------------------------------------
    con = duckdb.connect(str(DB_PATH), read_only=True)

    counts_df = con.sql("""
        SELECT event_label, COUNT(*) AS n
        FROM posts
        WHERE event_label NOT ILIKE '%ondoy%'
        GROUP BY event_label
        ORDER BY n DESC
    """).fetchdf()
    event_labels = counts_df["event_label"].tolist()
    total_n = counts_df["n"].sum()

    print(f"\nEvents ({len(event_labels)}), total posts: {total_n:,}")
    for _, row in counts_df.iterrows():
        print(f"  {row['event_label']:45s}  {row['n']:>8,}")

    # ------------------------------------------------------------------
    # Centroid assignment — one event at a time
    # ------------------------------------------------------------------
    # Pre-transpose centroids for efficient matmul: (1024, n_topics)
    centroids_T = centroids.T.copy()
    del centroids
    gc.collect()

    # unique_topics[i] is the original topic ID for centroid row i
    unique_topics_arr = np.array(unique_topics, dtype=np.int32)

    CHUNK_SIZE = 50_000  # rows per sub-batch — keeps peak RSS ~200 MB/chunk

    with timer("Centroid assignment (all posts, event-by-event, chunked)"):
        assignment_parts = []

        for _, row in counts_df.iterrows():
            ev = row["event_label"]
            n_ev = int(row["n"])
            t0 = time.perf_counter()

            ev_topics = []
            offset = 0
            chunk_idx = 0

            while offset < n_ev:
                t_chunk = time.perf_counter()

                # Load a sub-batch of embeddings via LIMIT/OFFSET
                chunk_df = con.sql("""
                    SELECT embedding
                    FROM posts
                    WHERE event_label = $1
                    LIMIT $2 OFFSET $3
                """, params=[ev, CHUNK_SIZE, offset]).fetchdf()

                actual = len(chunk_df)
                if actual == 0:
                    break

                # Convert list-of-tuples → numpy in one shot, then free the df
                emb = np.array(chunk_df["embedding"].tolist(), dtype=np.float32)
                del chunk_df
                gc.collect()

                # Cosine similarity: emb (n, 1024) @ centroids_T (1024, k) → (n, k)
                sim = emb @ centroids_T
                best_idx = sim.argmax(axis=1)
                ev_topics.append(unique_topics_arr[best_idx])

                del emb, sim, best_idx
                gc.collect()

                chunk_time = time.perf_counter() - t_chunk
                print(f"      chunk {chunk_idx:>3d}  rows {offset:>8,}–{offset+actual-1:>8,}  "
                      f"({actual:,} rows)  {chunk_time:.1f}s")
                print_mem(f"chunk {chunk_idx}")

                offset += actual
                chunk_idx += 1

            assigned = np.concatenate(ev_topics) if ev_topics else np.array([], dtype=np.int32)
            del ev_topics
            gc.collect()

            assignment_parts.append(pd.DataFrame({
                "event_label": ev,
                "topic": assigned,
            }))

            del assigned
            gc.collect()

            ev_time = time.perf_counter() - t0
            print(f"    {ev:45s}  n={n_ev:>8,}  total={ev_time:.1f}s")
            print_mem(f"after {ev}")

    con.close()

    results_df = pd.concat(assignment_parts, ignore_index=True)
    del assignment_parts
    gc.collect()

    print(f"\n    Assigned {len(results_df):,} posts to {len(unique_topics)} topics")
    print_mem("after all assignments")

    # ------------------------------------------------------------------
    # Save full assignments
    # ------------------------------------------------------------------
    with timer("Saving full assignments"):
        results_df.to_parquet(PHASE1_DIR / "full_assignments.parquet", index=False)
        print(f"    Saved full_assignments.parquet: {len(results_df):,} rows")
        print_mem("after saving")

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------
    n_topics = len(unique_topics)
    topic_counts = results_df["topic"].value_counts().sort_values(ascending=False)
    top_topic_ids = topic_counts.head(TOP_N_PRINT).index.tolist()

    print(f"\n{'=' * 80}")
    print(f"RESULTS: {n_topics} topics discovered via sample clustering")
    print(f"         All {len(results_df):,} posts assigned via centroid similarity")
    print(f"{'=' * 80}")

    # --- Top N topics by volume ---
    print(f"\n--- Top {min(TOP_N_PRINT, n_topics)} topics by volume ---\n")
    for tid in top_topic_ids:
        count = topic_counts[tid]
        terms = topic_terms.get(str(tid))
        if terms:
            term_str = ", ".join([t[0] for t in terms[:10]])
        else:
            term_str = "(no terms)"
        print(f"  Topic {tid:>4d}  (n={count:>7,})  {term_str}")

    # --- Infrastructure/accessibility topics ---
    infra_topics = []
    for tid_str, terms in topic_terms.items():
        tid = int(tid_str)
        term_set = {t[0].lower() for t in terms[:15]}
        overlap = term_set & INFRA_KEYWORDS
        if overlap:
            infra_topics.append((tid, topic_counts.get(tid, 0), overlap))

    print(f"\n--- Infrastructure/accessibility-flagged topics ({len(infra_topics)}) ---\n")
    for tid, count, overlap in sorted(infra_topics, key=lambda x: -x[1]):
        terms = topic_terms.get(str(tid))
        term_str = ", ".join([t[0] for t in terms[:10]]) if terms else "(no terms)"
        print(f"  Topic {tid:>4d}  (n={count:>7,})  keywords={sorted(overlap)}")
        print(f"              terms: {term_str}")

    # --- Prevalence table ---
    prevalence = (
        results_df.groupby(["event_label", "topic"])
        .size()
        .unstack(fill_value=0)
    )
    prevalence_pct = prevalence.div(prevalence.sum(axis=0), axis=1) * 100

    infra_topic_ids = {t[0] for t in infra_topics}
    show_ids = sorted(set(top_topic_ids) | infra_topic_ids)

    prev_table = prevalence_pct.loc[:, show_ids].T if show_ids else pd.DataFrame()
    prev_table["_total_n"] = prev_table.index.map(lambda t: topic_counts.get(t, 0))
    prev_table = prev_table.sort_values("_total_n", ascending=False)
    prev_table["infra?"] = prev_table.index.map(
        lambda t: "***" if t in infra_topic_ids else ""
    )

    print(f"\n--- Topic prevalence (% of each event's posts) ---")
    print(f"    Showing top {TOP_N_PRINT} by volume + all infra-flagged topics\n")

    prev_display = prev_table.rename(columns=SHORT_LABELS)

    pd.set_option("display.max_columns", 20)
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", lambda x: f"{x:.2f}")

    cols_order = (
        ["_total_n", "infra?"]
        + [SHORT_LABELS.get(e, e) for e in event_labels]
    )
    cols_order = [c for c in cols_order if c in prev_display.columns]
    print(prev_display[cols_order].to_string())

    elapsed_total = time.perf_counter() - t_total
    print(f"\n>>> Phase 2 complete. {n_topics} topics, {len(infra_topics)} infra-flagged. "
          f"Total time: {elapsed_total:.0f}s")
    print_mem("final")


if __name__ == "__main__":
    main()
