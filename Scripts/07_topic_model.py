#!/usr/bin/env python3
"""
07_topic_model.py — BERTopic topic modeling on Reddit flood-discourse corpus.

Strategy: sample-only fit with centroid assignment.

  1. Draw 150K stratified proportional sample, load embeddings (1024-d) + text
  2. Fit UMAP on sample → 5D
  3. Transform sample through UMAP
  4. HDBSCAN on sample 5D
  5. Compute topic centroids in original 1024-dim space (mean per topic)
  6. Free sample embeddings (1024-dim) + UMAP model
  7. BERTopic c-TF-IDF on sample text + 5D + pre-computed labels
  8. Assign all ~1.55M posts to nearest centroid (one event at a time)
  9. Print results: top topics, infra-flagged topics, prevalence table

Hard constraint: stay under 10 GB RSS at all times (UMAP fit may spike to ~12 GB
briefly — accepted, as it succeeded in prior runs at 12.4 GB).
"""

import gc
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

# Terms that flag a topic as potentially infrastructure/accessibility-related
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

TOP_N_PRINT = 30


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def timer(label: str):
    """Simple context-manager timer that prints elapsed time."""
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
    """Return current RSS in GB (Linux only)."""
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
    # Free everything we can before UMAP fit (peak ~12 GB)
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

    # Free UMAP model — no longer needed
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
        # Map topic labels to contiguous 0..n_topics-1 indices
        topic_to_idx = {t: i for i, t in enumerate(unique_topics)}

        centroids = np.zeros((n_topics, sample_embeddings.shape[1]), dtype=np.float32)
        for topic_id in unique_topics:
            mask = sample_labels == topic_id
            centroids[topic_to_idx[topic_id]] = sample_embeddings[mask].mean(axis=0)

        # L2-normalize centroids (source embeddings are unit-length but means aren't)
        norms = np.linalg.norm(centroids, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-10)  # avoid division by zero
        centroids /= norms

        print(f"    {n_topics} centroids, shape {centroids.shape}, "
              f"{centroids.nbytes / 1e6:.1f} MB")
        print_mem("after centroids")

    # Free sample 1024-dim embeddings — no longer needed
    del sample_embeddings
    gc.collect()
    print_mem("after freeing sample embeddings")

    # ------------------------------------------------------------------
    # Step 6 (really 7 in plan) — BERTopic c-TF-IDF on sample
    # ------------------------------------------------------------------
    with timer("Step 6: BERTopic c-TF-IDF on sample"):
        class _FixedClusters:
            """Wrapper that feeds pre-computed labels to BERTopic."""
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
        # BERTopic needs docs and embeddings; it skips dim-reduction and clustering
        # because we pass identity UMAP and fixed clusters
        sample_topics, _ = topic_model.fit_transform(
            sample_docs, embeddings=reduced_sample
        )
        print_mem("after BERTopic fit")

    # Free sample arrays we no longer need
    del reduced_sample, sample_labels, sample_docs
    gc.collect()
    print_mem("after freeing sample arrays")

    # ------------------------------------------------------------------
    # Step 7 (really 8) — Assign all posts via centroid cosine similarity
    # ------------------------------------------------------------------
    # We need: for each event, load all embeddings, compute cosine sim to
    # centroids, take argmax, map back to topic label.

    with timer("Step 7: Centroid assignment (all 1.55M posts, event-by-event)"):
        all_topics = []
        all_events = []
        all_texts = []

        for _, row in counts_df.iterrows():
            ev = row["event_label"]
            n_ev = int(row["n"])
            t0 = time.perf_counter()

            # Load embeddings + text for this event
            chunk_df = con.sql("""
                SELECT text, embedding
                FROM posts
                WHERE event_label = $1
            """, params=[ev]).fetchdf()

            emb = np.array(chunk_df["embedding"].tolist(), dtype=np.float32)
            texts = chunk_df["text"].tolist()
            del chunk_df
            load_time = time.perf_counter() - t0

            # Cosine similarity: emb is already L2-normalized, centroids too
            # sim = emb @ centroids.T  → (n_ev, n_topics)
            t1 = time.perf_counter()
            sim = emb @ centroids.T
            best_idx = sim.argmax(axis=1)
            # Map contiguous indices back to original topic labels
            assigned = np.array([unique_topics[i] for i in best_idx])
            assign_time = time.perf_counter() - t1

            all_topics.append(assigned)
            all_events.extend([ev] * len(assigned))
            all_texts.extend(texts)

            del emb, sim, best_idx, assigned, texts
            gc.collect()

            print(f"    {ev:45s}  n={n_ev:>8,}  "
                  f"load={load_time:.1f}s  assign={assign_time:.1f}s")
            print_mem()

    con.close()

    all_topics = np.concatenate(all_topics)
    print(f"\n    Assigned {len(all_topics):,} posts to {n_topics} topics")
    print_mem("after all assignments")

    # Free centroids
    del centroids
    gc.collect()

    # ------------------------------------------------------------------
    # Step 8 (really 9) — Results
    # ------------------------------------------------------------------
    topic_info = topic_model.get_topic_info()
    # topic_info has topics from the sample; exclude -1 (noise) for display
    n_display_topics = len(topic_info) - (1 if -1 in topic_info["Topic"].values else 0)

    print(f"\n{'=' * 80}")
    print(f"RESULTS: {n_display_topics} topics discovered via sample clustering")
    print(f"         All {len(all_topics):,} posts assigned via centroid similarity")
    print(f"{'=' * 80}")

    # --- Top N topics by volume (in the full corpus assignment) ---
    topic_counts = pd.Series(all_topics).value_counts().sort_values(ascending=False)
    top_topic_ids = topic_counts.head(TOP_N_PRINT).index.tolist()

    print(f"\n--- Top {min(TOP_N_PRINT, n_display_topics)} topics by volume ---\n")
    for tid in top_topic_ids:
        count = topic_counts[tid]
        terms = topic_model.get_topic(tid)
        if terms is False or terms is None:
            term_str = "(no terms — topic not in sample c-TF-IDF)"
        else:
            term_str = ", ".join([t[0] for t in terms[:10]])
        print(f"  Topic {tid:>4d}  (n={count:>7,})  {term_str}")

    # --- Infrastructure/accessibility topics ---
    infra_topics = []
    for _, row in topic_info[topic_info["Topic"] != -1].iterrows():
        tid = row["Topic"]
        terms = topic_model.get_topic(tid)
        if terms is False or terms is None:
            continue
        topic_terms = {t[0].lower() for t in terms[:15]}
        overlap = topic_terms & INFRA_KEYWORDS
        if overlap:
            infra_topics.append((tid, topic_counts.get(tid, 0), overlap))

    print(f"\n--- Infrastructure/accessibility-flagged topics ({len(infra_topics)}) ---\n")
    for tid, count, overlap in sorted(infra_topics, key=lambda x: -x[1]):
        terms = topic_model.get_topic(tid)
        term_str = ", ".join([t[0] for t in terms[:10]])
        print(f"  Topic {tid:>4d}  (n={count:>7,})  keywords={sorted(overlap)}")
        print(f"              terms: {term_str}")

    # --- Prevalence table ---
    results_df = pd.DataFrame({
        "event_label": all_events,
        "topic": all_topics,
    })

    prevalence = (
        results_df.groupby(["event_label", "topic"])
        .size()
        .unstack(fill_value=0)
    )
    # Normalise: each column (event) sums to 1 → proportion of that event in each topic
    prevalence_pct = prevalence.div(prevalence.sum(axis=0), axis=1) * 100

    # Select topics to show: top N by volume + all infra topics
    infra_topic_ids = {t[0] for t in infra_topics}
    show_ids = sorted(set(top_topic_ids) | infra_topic_ids)

    # Transpose: rows=topics, cols=events
    prev_table = prevalence_pct.loc[:, show_ids].T if show_ids else pd.DataFrame()

    # Add total volume column
    prev_table["_total_n"] = prev_table.index.map(lambda t: topic_counts.get(t, 0))
    prev_table = prev_table.sort_values("_total_n", ascending=False)

    # Mark infra topics
    prev_table["infra?"] = prev_table.index.map(
        lambda t: "***" if t in infra_topic_ids else ""
    )

    print(f"\n--- Topic prevalence (% of each event's posts) ---")
    print(f"    Showing top {TOP_N_PRINT} by volume + all infra-flagged topics\n")

    short_labels = {
        "Baseline — Nov 2015": "Base2015",
        "Baseline — Nov 2019": "Base2019",
        "Baseline — Nov 2022": "Base2022",
        "Typhoon Kristine (Trami)": "Kristine",
        "Typhoon Odette (Rai)": "Odette",
        "Typhoon Rolly/Ulysses (Goni/Vamco)": "Rolly/Uly",
        "Typhoon Yolanda (Haiyan)": "Yolanda",
    }
    prev_display = prev_table.rename(columns=short_labels)

    pd.set_option("display.max_columns", 20)
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", lambda x: f"{x:.2f}")

    cols_order = (
        ["_total_n", "infra?"]
        + [short_labels.get(e, e) for e in event_labels]
    )
    cols_order = [c for c in cols_order if c in prev_display.columns]
    print(prev_display[cols_order].to_string())

    elapsed_total = time.perf_counter() - t_total
    print(f"\n>>> Done. {n_display_topics} topics, {len(infra_topics)} infra-flagged. "
          f"Total time: {elapsed_total:.0f}s")
    print_mem("final")


if __name__ == "__main__":
    main()
