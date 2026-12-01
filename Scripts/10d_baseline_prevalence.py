#!/usr/bin/env python3
"""
10d_baseline_prevalence.py — Compare infrastructure topic prevalence between
                             typhoon and baseline periods.

Answers: does infrastructure discourse spike during floods, or is ~6–7% the
normal background rate on Philippine Reddit?

Both typhoon and baseline samples are assigned using the SAME method:
mean-center → UMAP transform → nearest 15D centroid. This ensures an
apples-to-apples comparison (earlier version mixed HDBSCAN labels for
typhoon with centroid assignment for baseline, producing misleading results).

Approach:
  1. Reload typhoon sample embeddings (same indices as 10a via seed=42),
     mean-center → UMAP → 15D centroid assignment.
  2. Load baseline posts from reddit.duckdb (event_label LIKE 'Baseline%'),
     applying the same structural filters as 09_corpus_clean.py inline.
  3. Draw a stratified ~50K baseline sample, load embeddings.
  4. Mean-center → UMAP → 15D centroid assignment (same pipeline).
  5. Compare topic prevalence side-by-side.

Input artifacts (from 10a):
  - data/topic_model_phase2/mean_vector.npy
  - data/topic_model_phase2/umap_model.joblib
  - data/topic_model_phase2/centroids_15d.npy
  - data/topic_model_phase2/topic_labels.json
  - data/topic_model_phase2/topic_terms.json
  - data/corpus_clean.parquet (typhoon sample source)

Output:
  - stdout + data/topic_model_phase2/baseline_comparison_report.txt
"""

import gc
import io
import json
import sys
import time
from pathlib import Path

import duckdb
import joblib
import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reddit.duckdb"
PARQUET_PATH = Path(__file__).resolve().parent.parent / "data" / "corpus_clean.parquet"
PHASE_DIR = Path(__file__).resolve().parent.parent / "data" / "topic_model_phase2"
REPORT_PATH = PHASE_DIR / "baseline_comparison_report.txt"

TYPHOON_SAMPLE_SIZE = 150_000  # must match 10a
BASELINE_SAMPLE_SIZE = 50_000
RANDOM_SEED = 42

# Bot authors to exclude (same as 09_corpus_clean.py)
BOT_AUTHORS = ("AutoModerator", "the_yaya", "Philippines-ModTeam")

# Infrastructure topics (confirmed in 10c spot-check, excluding false positives
# 77=subreddit moderation and 79=food/nutrition)
INFRA_TIDS = {26, 38, 174, 74, 92, 23, 143, 66, 57, 59, 96, 177, 186, 191, 163}

INFRA_LABELS = {
    23: "cars/roads/vehicles",
    26: "typhoon/flood (bagyo/baha)",
    38: "transport/traffic policy",
    57: "schools/engineering",
    59: "teachers/education",
    66: "PWD/disability",
    69: "drivers/jeep/pedestrian",
    74: "healthcare/hospital",
    92: "jeepney/bus routes",
    96: "commute/travel",
    143: "LRT/MRT/rail",
    163: "clinics/doctors",
    174: "power/electricity",
    177: "storm meteorology/damage",
    186: "public schools/students",
    191: "clinic recommendations",
}

SHORT_LABELS = {
    "Typhoon Kristine (Trami)": "Kristine",
    "Typhoon Odette (Rai)": "Odette",
    "Typhoon Rolly/Ulysses (Goni/Vamco)": "Rolly/Uly",
    "Typhoon Yolanda (Haiyan)": "Yolanda",
    "Baseline — Nov 2015": "Base2015",
    "Baseline — Nov 2019": "Base2019",
    "Baseline — Nov 2022": "Base2022",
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


def short(ev):
    return SHORT_LABELS.get(ev, ev)


def topic_label(tid, topic_terms, n=3):
    t = topic_terms.get(str(tid))
    if t:
        return ", ".join([x[0] for x in t[:n]])
    return INFRA_LABELS.get(tid, "(no terms)")


class TeeWriter:
    def __init__(self):
        self.buf = io.StringIO()

    def print(self, *args, **kwargs):
        line = io.StringIO()
        print(*args, file=line, **kwargs)
        text = line.getvalue()
        sys.stdout.write(text)
        self.buf.write(text)

    def getvalue(self):
        return self.buf.getvalue()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    t_total = time.perf_counter()
    np.random.seed(RANDOM_SEED)
    out = TeeWriter()
    p = out.print

    # ------------------------------------------------------------------
    # Load phase 1 artifacts
    # ------------------------------------------------------------------
    with timer("Loading Phase 1 artifacts"):
        mean_vector = np.load(PHASE_DIR / "mean_vector.npy")
        print(f"    Mean vector: norm={np.linalg.norm(mean_vector):.6f}")

        umap_model = joblib.load(PHASE_DIR / "umap_model.joblib")
        print(f"    UMAP model loaded")

        centroids_15d = np.load(PHASE_DIR / "centroids_15d.npy")
        print(f"    Centroids 15D: {centroids_15d.shape}")

        with open(PHASE_DIR / "topic_labels.json") as f:
            unique_topics = json.load(f)
        print(f"    Topic labels: {len(unique_topics)}")

        with open(PHASE_DIR / "topic_terms.json") as f:
            topic_terms = json.load(f)

        topic_to_idx = {t: i for i, t in enumerate(unique_topics)}
        unique_topics_arr = np.array(unique_topics, dtype=np.int32)
        print_mem("after loading artifacts")

    # ------------------------------------------------------------------
    # Helper: assign via nearest 15D centroid (euclidean distance)
    # ------------------------------------------------------------------
    c_sq = (centroids_15d ** 2).sum(axis=1)  # (n_topics,) — precompute once

    def assign_15d(reduced):
        """Assign rows to nearest centroid in 15D. Returns topic ID array."""
        b_sq = (reduced ** 2).sum(axis=1)
        dot = reduced @ centroids_15d.T
        dist_sq = b_sq[:, None] + c_sq[None, :] - 2 * dot
        best_idx = dist_sq.argmin(axis=1)
        return unique_topics_arr[best_idx]

    # ------------------------------------------------------------------
    # Reload typhoon sample embeddings (same seed/indices as 10a)
    # ------------------------------------------------------------------
    with timer("Reloading typhoon sample (same indices as 10a, seed=42)"):
        # Reproduce 10a's sampling exactly
        meta = pd.read_parquet(PARQUET_PATH, columns=["event_label"])
        total_n = len(meta)
        counts_typhoon = meta["event_label"].value_counts()

        sample_alloc_t = (counts_typhoon / total_n * TYPHOON_SAMPLE_SIZE).round().astype(int)
        diff = TYPHOON_SAMPLE_SIZE - sample_alloc_t.sum()
        if diff != 0:
            sample_alloc_t.iloc[0] += diff

        sample_indices = []
        for ev, sn in sample_alloc_t.items():
            ev_idx = meta.index[meta["event_label"] == ev].to_numpy()
            chosen = np.random.choice(ev_idx, size=sn, replace=False)
            sample_indices.append(chosen)
        sample_indices = np.concatenate(sample_indices)
        np.random.shuffle(sample_indices)

        # Load event labels for sample
        typhoon_events = meta.iloc[sample_indices]["event_label"].to_numpy()
        del meta
        gc.collect()

        # Load embeddings for sample
        df_emb = pd.read_parquet(PARQUET_PATH, columns=["embedding"])
        sample_emb = np.array(
            df_emb.iloc[sample_indices]["embedding"].tolist(), dtype=np.float32
        )
        del df_emb
        gc.collect()

        print(f"    Typhoon sample: {sample_emb.shape}")
        print_mem("after loading typhoon embeddings")

    with timer("Typhoon: mean-center → UMAP → 15D centroid assignment"):
        sample_emb -= mean_vector
        typhoon_reduced = umap_model.transform(sample_emb)
        del sample_emb
        gc.collect()

        typhoon_topics = assign_15d(typhoon_reduced)
        del typhoon_reduced
        gc.collect()

        typhoon_df = pd.DataFrame({
            "event_label": typhoon_events,
            "topic": typhoon_topics,
        })
        del typhoon_events, typhoon_topics
        gc.collect()

        print(f"    Assigned {len(typhoon_df):,} typhoon posts via 15D centroids")
        print_mem("after typhoon assignment")

    # ------------------------------------------------------------------
    # Query baseline posts from DuckDB (with structural filters)
    # ------------------------------------------------------------------
    con = duckdb.connect(str(DB_PATH), read_only=True)

    with timer("Querying baseline post counts"):
        bot_list = ", ".join(f"'{a}'" for a in BOT_AUTHORS)
        base_filter = f"""
            WHERE event_label LIKE 'Baseline%'
              AND author NOT IN ({bot_list})
              AND text NOT IN ('[deleted]', '[removed]')
              AND LENGTH(TRIM(text)) >= 15
        """

        counts_df = con.sql(f"""
            SELECT event_label, COUNT(*) AS n
            FROM posts
            {base_filter}
            GROUP BY event_label
            ORDER BY n DESC
        """).fetchdf()

        total_baseline = counts_df["n"].sum()
        print(f"    Baseline posts (after cleaning): {total_baseline:,}")
        for _, row in counts_df.iterrows():
            print(f"      {row['event_label']:30s}  {row['n']:>8,}")

    # ------------------------------------------------------------------
    # Draw stratified sample
    # ------------------------------------------------------------------
    with timer("Drawing stratified baseline sample"):
        sample_alloc = (
            counts_df["n"] / total_baseline * BASELINE_SAMPLE_SIZE
        ).round().astype(int)
        diff = BASELINE_SAMPLE_SIZE - sample_alloc.sum()
        if diff != 0:
            sample_alloc.iloc[0] += diff
        counts_df["sample_n"] = sample_alloc

        for _, row in counts_df.iterrows():
            print(f"      {row['event_label']:30s}  sample {row['sample_n']:>6,} / {row['n']:>8,}")

    # ------------------------------------------------------------------
    # Load sample embeddings in chunks per event
    # ------------------------------------------------------------------
    with timer("Loading baseline sample embeddings"):
        all_emb_parts = []
        all_events = []

        for _, row in counts_df.iterrows():
            ev = row["event_label"]
            sn = int(row["sample_n"])

            chunk_df = con.sql(f"""
                SELECT text, embedding, event_label
                FROM posts
                {base_filter}
                  AND event_label = $1
                ORDER BY RANDOM()
                LIMIT {sn}
            """, params=[ev]).fetchdf()

            emb = np.array(chunk_df["embedding"].tolist(), dtype=np.float32)
            all_emb_parts.append(emb)
            all_events.extend(chunk_df["event_label"].tolist())
            print(f"      {ev}: {emb.shape[0]:,} rows loaded")
            del chunk_df
            gc.collect()

        baseline_embeddings = np.vstack(all_emb_parts)
        baseline_events = np.array(all_events)
        del all_emb_parts, all_events
        gc.collect()

        print(f"    Baseline sample: {baseline_embeddings.shape}")
        print_mem("after loading embeddings")

    con.close()

    with timer("Baseline: mean-center → UMAP → 15D centroid assignment"):
        baseline_embeddings -= mean_vector

        baseline_reduced = umap_model.transform(baseline_embeddings)
        print(f"    Reduced: {baseline_reduced.shape}")
        del baseline_embeddings
        gc.collect()

        # Free UMAP model now — both sides are transformed
        del umap_model
        gc.collect()

        baseline_topics = assign_15d(baseline_reduced)
        del baseline_reduced
        gc.collect()

        baseline_df = pd.DataFrame({
            "event_label": baseline_events,
            "topic": baseline_topics,
        })
        del baseline_events, baseline_topics
        gc.collect()

        print(f"    Assigned {len(baseline_df):,} baseline posts via 15D centroids")
        print_mem("after baseline assignment")

    # ==================================================================
    # REPORT
    # ==================================================================
    p("=" * 80)
    p("BASELINE vs TYPHOON — Infrastructure Discourse Comparison")
    p("=" * 80)
    p()
    p("Assignment method: mean-center → UMAP → nearest 15D centroid (both sides)")
    p(f"Typhoon sample:  {len(typhoon_df):>6,} posts ({TYPHOON_SAMPLE_SIZE:,} sampled from corpus_clean)")
    p(f"Baseline sample: {len(baseline_df):>6,} posts ({BASELINE_SAMPLE_SIZE:,} sampled from DuckDB)")
    p()

    # ------------------------------------------------------------------
    # Headline comparison
    # ------------------------------------------------------------------
    p("-" * 80)
    p("HEADLINE: Infrastructure discourse share")
    p("-" * 80)
    p()

    typhoon_infra_n = typhoon_df["topic"].isin(INFRA_TIDS).sum()
    typhoon_total = len(typhoon_df)
    typhoon_pct = typhoon_infra_n / typhoon_total * 100

    baseline_infra_n = baseline_df["topic"].isin(INFRA_TIDS).sum()
    baseline_total = len(baseline_df)
    baseline_pct = baseline_infra_n / baseline_total * 100

    delta = typhoon_pct - baseline_pct

    p(f"                    {'Baseline':>10s}    {'Typhoon':>10s}    {'Delta':>10s}")
    p(f"  Infra share:      {baseline_pct:>9.1f}%    {typhoon_pct:>9.1f}%    {delta:>+9.1f} pp")
    p(f"  Infra posts:      {baseline_infra_n:>10,}    {typhoon_infra_n:>10,}")
    p(f"  Total assigned:   {baseline_total:>10,}    {typhoon_total:>10,}")
    p()

    if delta > 0:
        ratio = typhoon_pct / baseline_pct if baseline_pct > 0 else float("inf")
        p(f"  Infrastructure discourse is {ratio:.1f}x higher during typhoons "
          f"({delta:+.1f} percentage points).")
    elif delta < 0:
        p(f"  Infrastructure discourse is LOWER during typhoons by {abs(delta):.1f} pp.")
        p(f"  This may indicate the baseline already captures standing infrastructure concerns.")
    else:
        p(f"  No difference detected.")
    p()

    # ------------------------------------------------------------------
    # Per-event breakdown
    # ------------------------------------------------------------------
    p("-" * 80)
    p("Per-event infrastructure share")
    p("-" * 80)
    p()

    p(f"  {'Period':<16s}  {'Infra':>6s} / {'Total':>6s}  = {'Rate':>6s}")
    p(f"  {'-'*16}  {'-'*6}   {'-'*6}    {'-'*6}")

    # Baseline per period
    for ev in counts_df["event_label"]:
        ev_mask = baseline_df["event_label"] == ev
        ev_infra = (ev_mask & baseline_df["topic"].isin(INFRA_TIDS)).sum()
        ev_total = ev_mask.sum()
        ev_pct = ev_infra / ev_total * 100 if ev_total > 0 else 0
        p(f"  {short(ev):<16s}  {ev_infra:>6,} / {ev_total:>6,}  = {ev_pct:>5.1f}%")

    p()

    # Typhoon per event
    typhoon_events = typhoon_df["event_label"].value_counts().index.tolist()
    for ev in typhoon_events:
        ev_mask = typhoon_df["event_label"] == ev
        ev_infra = (ev_mask & typhoon_df["topic"].isin(INFRA_TIDS)).sum()
        ev_total = ev_mask.sum()
        ev_pct = ev_infra / ev_total * 100 if ev_total > 0 else 0
        p(f"  {short(ev):<16s}  {ev_infra:>6,} / {ev_total:>6,}  = {ev_pct:>5.1f}%")

    p()

    # ------------------------------------------------------------------
    # Per-topic comparison
    # ------------------------------------------------------------------
    p("-" * 80)
    p("Per infrastructure topic: baseline vs typhoon rate")
    p("-" * 80)
    p()

    typhoon_tc = typhoon_df["topic"].value_counts()
    baseline_tc = baseline_df["topic"].value_counts()

    p(f"  {'Topic':>5s}  {'Label':<30s}  {'Base %':>7s}  {'Typh %':>7s}  "
      f"{'Delta':>7s}  {'Ratio':>6s}  {'Base n':>7s}  {'Typh n':>7s}")
    p(f"  {'-'*5}  {'-'*30}  {'-'*7}  {'-'*7}  {'-'*7}  {'-'*6}  {'-'*7}  {'-'*7}")

    infra_sorted = sorted(INFRA_TIDS, key=lambda t: -typhoon_tc.get(t, 0))
    for tid in infra_sorted:
        label = INFRA_LABELS.get(tid, topic_label(tid, topic_terms, 3))[:30]
        b_n = baseline_tc.get(tid, 0)
        t_n = typhoon_tc.get(tid, 0)
        b_pct = b_n / baseline_total * 100
        t_pct = t_n / typhoon_total * 100
        d = t_pct - b_pct
        ratio = t_pct / b_pct if b_pct > 0.001 else float("inf")
        ratio_str = f"{ratio:.1f}x" if ratio < 100 else ">>1"
        p(f"  {tid:>5d}  {label:<30s}  {b_pct:>6.2f}%  {t_pct:>6.2f}%  "
          f"{d:>+6.2f}%  {ratio_str:>6s}  {b_n:>7,}  {t_n:>7,}")

    p()

    # ------------------------------------------------------------------
    # Topic distribution sanity check — top 10 baseline topics
    # ------------------------------------------------------------------
    p("-" * 80)
    p("Sanity check: top 10 topics in baseline sample")
    p("-" * 80)
    p()

    for rank, (tid, n) in enumerate(baseline_tc.head(10).items(), 1):
        pct = n / baseline_total * 100
        terms_str = topic_label(tid, topic_terms, 5)
        infra_flag = " [INFRA]" if tid in INFRA_TIDS else ""
        p(f"  {rank:>2d}. Topic {tid:>3d}  (n={n:>5,}, {pct:.1f}%)  "
          f"{terms_str}{infra_flag}")

    p()

    # ------------------------------------------------------------------
    # Save report
    # ------------------------------------------------------------------
    REPORT_PATH.write_text(out.getvalue(), encoding="utf-8")
    print(f"\nReport saved to {REPORT_PATH}", flush=True)

    elapsed_total = time.perf_counter() - t_total
    print(f"\n>>> Baseline comparison complete. Total time: {elapsed_total:.0f}s")
    print_mem("final")


if __name__ == "__main__":
    main()
