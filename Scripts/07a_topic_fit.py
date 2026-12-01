#!/usr/bin/env python3
"""
07a_topic_fit.py — Phase 1: Fit topic model on 150K stratified sample.

Outputs saved to data/topic_model_phase1/:
  - centroids.npy          (n_topics, 1024) L2-normalized topic centroids
  - topic_labels.json      ordered list of original HDBSCAN topic IDs
  - topic_info.csv         BERTopic topic info table
  - topic_terms.json       {topic_id: [[term, score], ...]} for all topics
  - sample_assignments.parquet  sample posts with topic assignments + event

This process exits after saving, freeing all memory for Phase 2.
"""

import gc
import json
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from bertopic import BERTopic
from bertopic.dimensionality import BaseDimensionalityReduction
from hdbscan import HDBSCAN
from umap import UMAP

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reddit.duckdb"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "topic_model_phase1"
EXCLUDE_EVENT = "ondoy_2009"

SAMPLE_SIZE = 150_000
RANDOM_SEED = 42

UMAP_PARAMS = dict(
    n_neighbors=15,
    n_components=5,
    min_dist=0.0,
    metric="cosine",
    random_state=RANDOM_SEED,
    low_memory=True,
)

HDBSCAN_PARAMS = dict(
    min_cluster_size=150,
    min_samples=50,
    core_dist_n_jobs=-1,
)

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
    np.random.seed(RANDOM_SEED)

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(DB_PATH), read_only=True)

    # ------------------------------------------------------------------
    # Event labels & sample allocation
    # ------------------------------------------------------------------
    counts_df = con.sql("""
        SELECT event_label, COUNT(*) AS n
        FROM posts
        WHERE event_label NOT ILIKE '%ondoy%'
        GROUP BY event_label
        ORDER BY n DESC
    """).fetchdf()
    event_labels = counts_df["event_label"].tolist()
    total_n = counts_df["n"].sum()

    print(f"Event labels ({len(event_labels)}), total posts: {total_n:,}")
    for _, row in counts_df.iterrows():
        print(f"  {row['event_label']:45s}  {row['n']:>8,}")

    counts_df["sample_n"] = (
        (counts_df["n"] / total_n * SAMPLE_SIZE).round().astype(int)
    )
    diff = SAMPLE_SIZE - counts_df["sample_n"].sum()
    if diff != 0:
        counts_df.loc[counts_df["n"].idxmax(), "sample_n"] += diff

    print(f"\nStratified sample: {SAMPLE_SIZE:,}")
    for _, row in counts_df.iterrows():
        pct = row["sample_n"] / row["n"] * 100
        print(f"  {row['event_label']:45s}  {row['sample_n']:>6,} / {row['n']:>8,} ({pct:.1f}%)")

    print_mem("before sample load")

    # ------------------------------------------------------------------
    # Step 1 — Load sample embeddings + text
    # ------------------------------------------------------------------
    with timer("Step 1: Loading stratified sample (embeddings + text)"):
        sample_emb_parts = []
        sample_text_parts = []
        sample_event_parts = []

        for _, row in counts_df.iterrows():
            ev = row["event_label"]
            sn = int(row["sample_n"])
            chunk = con.sql(f"""
                SELECT text, embedding
                FROM posts
                WHERE event_label = $1
                ORDER BY RANDOM()
                LIMIT {sn}
            """, params=[ev]).fetchdf()

            arr = np.array(chunk["embedding"].tolist(), dtype=np.float32)
            sample_emb_parts.append(arr)
            sample_text_parts.extend(chunk["text"].tolist())
            sample_event_parts.extend([ev] * len(chunk))
            print(f"    {ev}: {arr.shape[0]:,} rows")
            del chunk

        sample_embeddings = np.vstack(sample_emb_parts)
        sample_events = np.array(sample_event_parts)
        sample_docs = sample_text_parts

        del sample_emb_parts, sample_text_parts, sample_event_parts
        gc.collect()

        print(f"    Sample matrix: {sample_embeddings.shape}, "
              f"{sample_embeddings.nbytes / 1e9:.2f} GB")
        print_mem("after sample load")

    # ------------------------------------------------------------------
    # Step 2 — Fit UMAP on sample
    # ------------------------------------------------------------------
    gc.collect()

    with timer("Step 2: Fitting UMAP on sample"):
        umap_model = UMAP(**UMAP_PARAMS)
        umap_model.fit(sample_embeddings)
        print_mem("after UMAP fit")

    # ------------------------------------------------------------------
    # Step 3 — Transform sample through UMAP
    # ------------------------------------------------------------------
    with timer("Step 3: UMAP transform sample"):
        reduced_sample = umap_model.transform(sample_embeddings)
        print(f"    Reduced: {reduced_sample.shape}, "
              f"{reduced_sample.nbytes / 1e6:.1f} MB")
        print_mem("after UMAP transform")

    del umap_model
    gc.collect()
    print_mem("after freeing UMAP model")

    # ------------------------------------------------------------------
    # Step 4 — HDBSCAN on sample 5D
    # ------------------------------------------------------------------
    with timer("Step 4: HDBSCAN on sample (150K x 5)"):
        hdbscan_model = HDBSCAN(**HDBSCAN_PARAMS)
        sample_labels = hdbscan_model.fit_predict(reduced_sample)

        n_clusters = len(set(sample_labels)) - (1 if -1 in sample_labels else 0)
        n_noise = (sample_labels == -1).sum()
        print(f"    {n_clusters} clusters, {n_noise:,} noise points "
              f"({n_noise / len(sample_labels) * 100:.1f}%)")
        print_mem("after HDBSCAN")

        del hdbscan_model
        gc.collect()

    # ------------------------------------------------------------------
    # Step 5 — Compute topic centroids in 1024-dim space
    # ------------------------------------------------------------------
    with timer("Step 5: Computing topic centroids (1024-dim)"):
        unique_topics = sorted(set(sample_labels) - {-1})
        n_topics = len(unique_topics)
        topic_to_idx = {t: i for i, t in enumerate(unique_topics)}

        centroids = np.zeros((n_topics, sample_embeddings.shape[1]), dtype=np.float32)
        for topic_id in unique_topics:
            mask = sample_labels == topic_id
            centroids[topic_to_idx[topic_id]] = sample_embeddings[mask].mean(axis=0)

        norms = np.linalg.norm(centroids, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-10)
        centroids /= norms

        print(f"    {n_topics} centroids, shape {centroids.shape}, "
              f"{centroids.nbytes / 1e6:.1f} MB")
        print_mem("after centroids")

    # ------------------------------------------------------------------
    # Step 6 — BERTopic c-TF-IDF on sample
    # ------------------------------------------------------------------
    with timer("Step 6: BERTopic c-TF-IDF on sample"):
        class _FixedClusters:
            def __init__(self, labels):
                self.labels_ = labels
            def fit(self, X, y=None):
                return self
            def predict(self, X):
                return self.labels_

        topic_model = BERTopic(
            umap_model=BaseDimensionalityReduction(),
            hdbscan_model=_FixedClusters(sample_labels),
            nr_topics=None,
            calculate_probabilities=False,
            verbose=True,
        )
        sample_topics, _ = topic_model.fit_transform(
            sample_docs, embeddings=reduced_sample
        )
        print_mem("after BERTopic fit")

    # ------------------------------------------------------------------
    # Step 7 — Save outputs
    # ------------------------------------------------------------------
    with timer("Step 7: Saving outputs"):
        # Centroids
        np.save(OUT_DIR / "centroids.npy", centroids)
        print(f"    Saved centroids.npy: {centroids.shape}")

        # Ordered topic label list (index i → original HDBSCAN topic ID)
        with open(OUT_DIR / "topic_labels.json", "w") as f:
            json.dump([int(t) for t in unique_topics], f)
        print(f"    Saved topic_labels.json: {len(unique_topics)} topics")

        # BERTopic topic info
        topic_info = topic_model.get_topic_info()
        topic_info.to_csv(OUT_DIR / "topic_info.csv", index=False)
        print(f"    Saved topic_info.csv: {len(topic_info)} rows")

        # Topic terms (for printing in phase 2)
        topic_terms = {}
        for tid in unique_topics:
            terms = topic_model.get_topic(tid)
            if terms and terms is not False:
                topic_terms[str(tid)] = [[t[0], float(t[1])] for t in terms]
        with open(OUT_DIR / "topic_terms.json", "w") as f:
            json.dump(topic_terms, f)
        print(f"    Saved topic_terms.json: {len(topic_terms)} topics with terms")

        # Sample assignments (for auditing / downstream analysis)
        sample_assign_df = pd.DataFrame({
            "text": sample_docs,
            "event_label": sample_events,
            "topic": sample_topics,
        })
        sample_assign_df.to_parquet(OUT_DIR / "sample_assignments.parquet", index=False)
        print(f"    Saved sample_assignments.parquet: {len(sample_assign_df):,} rows")

        print_mem("after saving")

    elapsed_total = time.perf_counter() - t_total
    print(f"\n>>> Phase 1 complete. {n_topics} topics. Total time: {elapsed_total:.0f}s")
    print_mem("final")

    con.close()


if __name__ == "__main__":
    main()
