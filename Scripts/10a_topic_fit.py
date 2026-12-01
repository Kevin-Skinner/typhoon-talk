#!/usr/bin/env python3
"""
10a_topic_fit.py — Phase 1: Fit topic model on 150K stratified sample
                   from the cleaned corpus.

Re-run of 07a with four improvements:
  1. Mean-center embeddings before UMAP (reduces e5 anisotropy)
  2. UMAP n_components=15 (was 5) — more room for topical substructure
  3. HDBSCAN min_cluster_size=50, cluster_selection_method='leaf'
     ('leaf' prevents aggressive merging into mega-clusters)
  4. Tagalog + informal English stop words in c-TF-IDF CountVectorizer

Input:  data/corpus_clean.parquet  (885,587 rows × id, author, text,
        event_label, embedding)

Outputs saved to data/topic_model_phase2/:
  - centroids.npy              (n_topics, 1024) L2-normalized in centered space
  - centroids_15d.npy          (n_topics, 15)   centroids in UMAP-reduced space
  - mean_vector.npy            (1024,) corpus mean used for centering
  - umap_model.joblib          fitted UMAP model for projecting new data
  - topic_labels.json          ordered list of HDBSCAN topic IDs
  - topic_info.csv             BERTopic topic info table
  - topic_terms.json           {topic_id: [[term, score], ...]}
  - sample_assignments.parquet sample posts with topic + event labels

Memory strategy: load metadata first (cheap), draw stratified sample,
then load only sampled rows' embeddings. Never hold all 885K embeddings.
"""

import gc
import json
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from bertopic import BERTopic
from bertopic.dimensionality import BaseDimensionalityReduction
from hdbscan import HDBSCAN
from sklearn.feature_extraction.text import CountVectorizer, ENGLISH_STOP_WORDS
from umap import UMAP

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

PARQUET_PATH = Path(__file__).resolve().parent.parent / "data" / "corpus_clean.parquet"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "topic_model_phase2"

SAMPLE_SIZE = 150_000
RANDOM_SEED = 42

UMAP_PARAMS = dict(
    n_neighbors=15,
    n_components=15,
    min_dist=0.0,
    metric="cosine",
    random_state=RANDOM_SEED,
    low_memory=True,
)

HDBSCAN_PARAMS = dict(
    min_cluster_size=50,
    min_samples=15,
    cluster_selection_method="leaf",
    core_dist_n_jobs=-1,
)

# Tagalog function words that dominated topics in the first run.
# Combined with scikit-learn's English stop words for the CountVectorizer.
TAGALOG_STOP_WORDS = [
    # Markers / particles
    "sa", "na", "ng", "nang", "ang", "mga", "ni", "si", "ay", "at",
    # Pronouns
    "ko", "mo", "ka", "ako", "siya", "sila", "kami", "tayo", "niya",
    "nila", "natin", "namin", "ninyo", "nyo", "ikaw", "kayo",
    # Common adverbs / discourse particles
    "lang", "lamang", "ba", "po", "opo", "naman", "kasi", "din", "rin",
    "pa", "na", "daw", "raw", "pala", "talaga", "nga", "eh", "oh",
    # Demonstratives
    "ito", "iyon", "iyan", "yun", "yung", "yan", "yon", "dito", "doon",
    "diyan", "dyan", "nito", "niyan", "niyon", "nung",
    # Question words (function, not content)
    "ano", "bakit", "paano", "saan", "kailan", "sino", "magkano",
    # Negation / existence
    "hindi", "wala", "may", "mayroon", "huwag",
    # Conjunctions / linkers
    "kung", "pero", "kaya", "dahil", "para", "hanggang", "kapag",
    "pag", "pagka", "o", "kahit", "basta",
    # Very high-frequency verbs (light / auxiliary)
    "yung", "meron", "nung",
]

# Apostrophe-stripped contractions common in Reddit text that scikit-learn's
# English list misses (it has "don't" but not "dont").
INFORMAL_ENGLISH_STOP_WORDS = [
    "dont", "doesnt", "didnt", "cant", "couldnt", "wouldnt", "shouldnt",
    "im", "ive", "id", "ill", "youre", "youve", "youll",
    "hes", "shes", "thats", "theres", "whos", "whats",
    "isnt", "arent", "wasnt", "werent", "havent", "hasnt", "wont",
]

STOP_WORDS = list(ENGLISH_STOP_WORDS) + TAGALOG_STOP_WORDS + INFORMAL_ENGLISH_STOP_WORDS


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

    if not PARQUET_PATH.exists():
        print(f"ERROR: {PARQUET_PATH} not found", file=sys.stderr)
        sys.exit(1)

    # ------------------------------------------------------------------
    # Step 1 — Load metadata (no embeddings), draw stratified sample
    # ------------------------------------------------------------------
    with timer("Step 1: Loading metadata & drawing stratified sample"):
        meta = pd.read_parquet(PARQUET_PATH, columns=["event_label"])
        total_n = len(meta)

        counts = meta["event_label"].value_counts()
        print(f"    Total rows: {total_n:,}")
        for ev, n in counts.items():
            print(f"      {ev:45s}  {n:>8,}")

        # Proportional allocation
        sample_alloc = (counts / total_n * SAMPLE_SIZE).round().astype(int)
        diff = SAMPLE_SIZE - sample_alloc.sum()
        if diff != 0:
            sample_alloc.iloc[0] += diff

        # Draw row indices per event
        sample_indices = []
        for ev, sn in sample_alloc.items():
            ev_idx = meta.index[meta["event_label"] == ev].to_numpy()
            chosen = np.random.choice(ev_idx, size=sn, replace=False)
            sample_indices.append(chosen)
            print(f"      sample {ev:45s}  {sn:>6,} / {len(ev_idx):>8,}")

        sample_indices = np.concatenate(sample_indices)
        np.random.shuffle(sample_indices)

        del meta
        gc.collect()
        print(f"    Sample size: {len(sample_indices):,}")
        print_mem("after sampling indices")

    # ------------------------------------------------------------------
    # Step 2 — Load sampled rows (text + embedding + event_label)
    # ------------------------------------------------------------------
    with timer("Step 2: Loading sampled rows' embeddings & text"):
        # Read the full parquet but only for sampled rows.
        # pandas doesn't support row-index filtering on parquet natively,
        # so we load text + event cheaply, then load embeddings in one shot
        # for only the sample.
        df_light = pd.read_parquet(PARQUET_PATH, columns=["text", "event_label"])
        sample_text = df_light.iloc[sample_indices]
        sample_docs = sample_text["text"].tolist()
        sample_events = sample_text["event_label"].to_numpy()
        del df_light, sample_text
        gc.collect()
        print_mem("after loading text")

        # Now load embeddings only for sample rows.  Read all embeddings
        # column, index into it.  This is the expensive part but we only
        # keep the sample slice.
        df_emb = pd.read_parquet(PARQUET_PATH, columns=["embedding"])
        sample_emb_lists = df_emb.iloc[sample_indices]["embedding"]
        sample_embeddings = np.array(sample_emb_lists.tolist(), dtype=np.float32)
        del df_emb, sample_emb_lists
        gc.collect()

        print(f"    Sample matrix: {sample_embeddings.shape}, "
              f"{sample_embeddings.nbytes / 1e9:.2f} GB")
        print_mem("after loading embeddings")

    # ------------------------------------------------------------------
    # Step 3 — Mean-center embeddings
    # ------------------------------------------------------------------
    with timer("Step 3: Mean-centering embeddings"):
        mean_vector = sample_embeddings.mean(axis=0)
        sample_embeddings -= mean_vector
        print(f"    Mean vector norm: {np.linalg.norm(mean_vector):.6f}")
        print(f"    Centered embedding norm (mean): {np.linalg.norm(sample_embeddings, axis=1).mean():.6f}")
        print_mem("after centering")

    # ------------------------------------------------------------------
    # Step 4 — Fit UMAP on centered sample
    # ------------------------------------------------------------------
    gc.collect()

    with timer("Step 4: Fitting UMAP on centered sample"):
        umap_model = UMAP(**UMAP_PARAMS)
        umap_model.fit(sample_embeddings)
        print_mem("after UMAP fit")

    # ------------------------------------------------------------------
    # Step 5 — Transform sample through UMAP
    # ------------------------------------------------------------------
    with timer("Step 5: UMAP transform sample"):
        reduced_sample = umap_model.transform(sample_embeddings)
        print(f"    Reduced: {reduced_sample.shape}, "
              f"{reduced_sample.nbytes / 1e6:.1f} MB")
        print_mem("after UMAP transform")

    with timer("Step 5b: Saving UMAP model"):
        joblib.dump(umap_model, OUT_DIR / "umap_model.joblib")
        print(f"    Saved umap_model.joblib")

    del umap_model
    gc.collect()
    print_mem("after freeing UMAP model")

    # ------------------------------------------------------------------
    # Step 6 — HDBSCAN on 15D reduced sample
    # ------------------------------------------------------------------
    with timer("Step 6: HDBSCAN on sample (150K x 15)"):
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
    # Step 7 — Compute topic centroids in CENTERED 1024-dim space
    #          10b applies the same mean-centering, then cosine-compares
    #          directly against these centroids.
    # ------------------------------------------------------------------
    with timer("Step 7: Computing topic centroids (1024D centered + 15D reduced)"):
        unique_topics = sorted(set(sample_labels) - {-1})
        n_topics = len(unique_topics)
        topic_to_idx = {t: i for i, t in enumerate(unique_topics)}

        # 1024D centroids (centered space)
        centroids = np.zeros((n_topics, sample_embeddings.shape[1]), dtype=np.float32)
        for topic_id in unique_topics:
            mask = sample_labels == topic_id
            centroids[topic_to_idx[topic_id]] = sample_embeddings[mask].mean(axis=0)

        norms = np.linalg.norm(centroids, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-10)
        centroids /= norms

        # 15D centroids (UMAP-reduced space) — for baseline assignment
        centroids_15d = np.zeros((n_topics, reduced_sample.shape[1]), dtype=np.float32)
        for topic_id in unique_topics:
            mask = sample_labels == topic_id
            centroids_15d[topic_to_idx[topic_id]] = reduced_sample[mask].mean(axis=0)

        print(f"    {n_topics} centroids: {centroids.shape} (1024D), "
              f"{centroids_15d.shape} (15D)")
        print_mem("after centroids")

    # ------------------------------------------------------------------
    # Step 8 — BERTopic c-TF-IDF with bilingual stop words
    # ------------------------------------------------------------------
    with timer("Step 8: BERTopic c-TF-IDF on sample"):
        class _FixedClusters:
            def __init__(self, labels):
                self.labels_ = labels
            def fit(self, X, y=None):
                return self
            def predict(self, X):
                return self.labels_

        vectorizer = CountVectorizer(stop_words=STOP_WORDS)

        topic_model = BERTopic(
            umap_model=BaseDimensionalityReduction(),
            hdbscan_model=_FixedClusters(sample_labels),
            vectorizer_model=vectorizer,
            nr_topics=None,
            calculate_probabilities=False,
            verbose=True,
        )
        sample_topics, _ = topic_model.fit_transform(
            sample_docs, embeddings=reduced_sample
        )
        print_mem("after BERTopic fit")

    # ------------------------------------------------------------------
    # Step 9 — Save outputs
    # ------------------------------------------------------------------
    with timer("Step 9: Saving outputs"):
        # Centroids (1024D centered space, L2-normalized)
        np.save(OUT_DIR / "centroids.npy", centroids)
        print(f"    Saved centroids.npy: {centroids.shape}")

        # Centroids (15D UMAP-reduced space, for baseline assignment)
        np.save(OUT_DIR / "centroids_15d.npy", centroids_15d)
        print(f"    Saved centroids_15d.npy: {centroids_15d.shape}")

        # Mean vector for centering
        np.save(OUT_DIR / "mean_vector.npy", mean_vector)
        print(f"    Saved mean_vector.npy: {mean_vector.shape}")

        # Topic labels
        with open(OUT_DIR / "topic_labels.json", "w") as f:
            json.dump([int(t) for t in unique_topics], f)
        print(f"    Saved topic_labels.json: {len(unique_topics)} topics")

        # BERTopic topic info
        topic_info = topic_model.get_topic_info()
        topic_info.to_csv(OUT_DIR / "topic_info.csv", index=False)
        print(f"    Saved topic_info.csv: {len(topic_info)} rows")

        # Topic terms
        topic_terms = {}
        for tid in unique_topics:
            terms = topic_model.get_topic(tid)
            if terms and terms is not False:
                topic_terms[str(tid)] = [[t[0], float(t[1])] for t in terms]
        with open(OUT_DIR / "topic_terms.json", "w") as f:
            json.dump(topic_terms, f)
        print(f"    Saved topic_terms.json: {len(topic_terms)} topics with terms")

        # Sample assignments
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


if __name__ == "__main__":
    main()
