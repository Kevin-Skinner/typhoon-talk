#!/usr/bin/env python3
"""
10b_topic_assign.py — Phase 2: Assign all 885K cleaned posts to nearest
                      topic centroid from Phase 1.

Reads Phase 1 outputs from data/topic_model_phase2/.
Processes the parquet in chunks to stay under ~10 GB RSS.
Applies mean-centering (same vector as Phase 1) before cosine similarity.
Every post gets assigned — no noise class.

Outputs:
  - data/topic_model_phase2/full_assignments.parquet  (id, event_label, topic)
  - Console: top 30 topics, infra-flagged topics, prevalence table
"""

import gc
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

PARQUET_PATH = Path(__file__).resolve().parent.parent / "data" / "corpus_clean.parquet"
PHASE1_DIR = Path(__file__).resolve().parent.parent / "data" / "topic_model_phase2"

CHUNK_SIZE = 50_000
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

    if not PARQUET_PATH.exists():
        print(f"ERROR: {PARQUET_PATH} not found", file=sys.stderr)
        sys.exit(1)

    # ------------------------------------------------------------------
    # Load Phase 1 artifacts
    # ------------------------------------------------------------------
    with timer("Loading Phase 1 outputs"):
        centroids = np.load(PHASE1_DIR / "centroids.npy")
        print(f"    Centroids: {centroids.shape}")

        mean_vector = np.load(PHASE1_DIR / "mean_vector.npy")
        print(f"    Mean vector: {mean_vector.shape}, norm={np.linalg.norm(mean_vector):.6f}")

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
    # Prepare centroid matrix for cosine similarity
    # ------------------------------------------------------------------
    # Centroids are already in centered space and L2-normalized (from 10a).
    # Transpose for efficient matmul: (1024, n_topics).
    centroids_T = centroids.T.copy()
    del centroids
    gc.collect()

    unique_topics_arr = np.array(unique_topics, dtype=np.int32)

    # ------------------------------------------------------------------
    # Load metadata (no embeddings) for event counts
    # ------------------------------------------------------------------
    with timer("Loading metadata"):
        meta = pd.read_parquet(PARQUET_PATH, columns=["id", "event_label"])
        total_n = len(meta)

        counts = meta["event_label"].value_counts()
        print(f"    Total rows: {total_n:,}")
        for ev, n in counts.items():
            print(f"      {ev:45s}  {n:>8,}")
        print_mem("after metadata load")

    # ------------------------------------------------------------------
    # Chunked centroid assignment (pyarrow batched reads)
    # ------------------------------------------------------------------
    with timer("Centroid assignment (chunked, all posts)"):
        all_topics = np.empty(total_n, dtype=np.int32)
        pf = pq.ParquetFile(PARQUET_PATH)

        row_offset = 0
        chunk_idx = 0
        # iter_batches streams row groups in batch_size increments,
        # never loading the full column into memory at once.
        for batch in pf.iter_batches(batch_size=CHUNK_SIZE, columns=["embedding"]):
            t_chunk = time.perf_counter()
            actual = len(batch)

            emb = np.array(batch.column("embedding").to_pylist(), dtype=np.float32)
            del batch
            gc.collect()

            # Mean-center and L2-normalize
            emb -= mean_vector
            row_norms = np.linalg.norm(emb, axis=1, keepdims=True)
            row_norms = np.maximum(row_norms, 1e-10)
            emb /= row_norms

            # Cosine similarity → nearest centroid
            sim = emb @ centroids_T
            best_idx = sim.argmax(axis=1)
            all_topics[row_offset:row_offset + actual] = unique_topics_arr[best_idx]

            del emb, sim, best_idx, row_norms
            gc.collect()

            chunk_time = time.perf_counter() - t_chunk
            print(f"    chunk {chunk_idx:>3d}  "
                  f"rows {row_offset:>8,}–{row_offset + actual - 1:>8,}  "
                  f"({actual:,} rows)  {chunk_time:.1f}s")
            print_mem(f"chunk {chunk_idx}")

            row_offset += actual
            chunk_idx += 1

    # ------------------------------------------------------------------
    # Build and save results
    # ------------------------------------------------------------------
    with timer("Building results DataFrame"):
        results_df = pd.DataFrame({
            "id": meta["id"].values,
            "event_label": meta["event_label"].values,
            "topic": all_topics,
        })
        del meta, all_topics
        gc.collect()
        print(f"    {len(results_df):,} rows assigned to {len(unique_topics)} topics")
        print_mem("after building df")

    with timer("Saving full_assignments.parquet"):
        results_df.to_parquet(PHASE1_DIR / "full_assignments.parquet", index=False)
        print(f"    Saved: {len(results_df):,} rows")
        print_mem("after saving")

    # ------------------------------------------------------------------
    # Results summary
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
    event_labels = counts.index.tolist()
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
