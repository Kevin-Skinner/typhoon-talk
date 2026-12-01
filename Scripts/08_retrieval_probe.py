#!/usr/bin/env python3
"""
08_retrieval_probe.py — Retrieval sanity check: embed natural-language queries
with "query: " prefix, retrieve top-K nearest posts from corpus embeddings
(stored with "passage: " prefix) via dot product similarity.

Goal: confirm whether infrastructure/accessibility signal exists in the
embeddings before reworking the topic pipeline with preprocessing.

Outputs: console + data/retrieval_probe_v2.txt
"""

import gc
import heapq
import time
from pathlib import Path

import duckdb
import numpy as np
from sentence_transformers import SentenceTransformer

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reddit.duckdb"
OUTPUT_PATH = Path(__file__).resolve().parent.parent / "data" / "retrieval_probe_v2.txt"
CHUNK_SIZE = 50_000
TOP_K = 25
TEXT_PREVIEW = 200

QUERIES = [
    "flooded roads impassable can't travel to town",
    "bridge collapsed damaged by typhoon",
    "no electricity no water after typhoon, where to get supplies",
    "stranded by flood waters waiting for rescue",
    "evacuation center full, no food no water",
    "typhoon damaged road to hospital clinic",
    "passable na ba ang daan after ng bagyo, kailangan pumunta sa bayan",
]

# Only scan typhoon events — skip baselines to remove everyday commuting noise
TYPHOON_EVENTS = {
    "Typhoon Kristine (Trami)",
    "Typhoon Odette (Rai)",
    "Typhoon Rolly/Ulysses (Goni/Vamco)",
    "Typhoon Yolanda (Haiyan)",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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

def tee_print(*args, file_handle=None, **kwargs):
    """Print to both stdout and an optional file handle."""
    print(*args, **kwargs)
    if file_handle is not None:
        print(*args, **{**kwargs, "file": file_handle, "flush": True})


def main():
    t_total = time.perf_counter()

    # ------------------------------------------------------------------
    # Load model and embed queries with "query: " prefix
    # ------------------------------------------------------------------
    print(">>> Loading model ...", flush=True)
    model = SentenceTransformer("intfloat/multilingual-e5-large")
    print_mem("model loaded")

    query_texts = [f"query: {q}" for q in QUERIES]
    query_embs = model.encode(query_texts, normalize_embeddings=True,
                              convert_to_numpy=True, show_progress_bar=False)
    query_embs = query_embs.astype(np.float32)
    print(f"    Embedded {len(QUERIES)} queries → {query_embs.shape}")

    # Free GPU memory — we only needed the model for a handful of queries
    del model
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass
    print_mem("model freed")

    # ------------------------------------------------------------------
    # Retrieve: chunk through typhoon-event posts only, track top-K
    # ------------------------------------------------------------------
    n_queries = len(QUERIES)
    heaps = [[] for _ in range(n_queries)]

    con = duckdb.connect(str(DB_PATH), read_only=True)

    # Build event filter for SQL
    event_list = list(TYPHOON_EVENTS)
    placeholders = ", ".join([f"${i+1}" for i in range(len(event_list))])

    total_rows = con.sql(
        f"SELECT COUNT(*) FROM posts WHERE event_label IN ({placeholders})",
        params=event_list
    ).fetchone()[0]
    print(f"\n>>> Scanning {total_rows:,} typhoon-event posts in chunks of "
          f"{CHUNK_SIZE:,} (baselines excluded) ...", flush=True)

    offset = 0
    chunk_idx = 0
    t_scan = time.perf_counter()

    while offset < total_rows:
        t_chunk = time.perf_counter()

        chunk = con.sql(f"""
            SELECT embedding, event_label, text
            FROM posts
            WHERE event_label IN ({placeholders})
            LIMIT ${len(event_list)+1} OFFSET ${len(event_list)+2}
        """, params=event_list + [CHUNK_SIZE, offset]).fetchdf()

        actual = len(chunk)
        if actual == 0:
            break

        emb = np.array(chunk["embedding"].tolist(), dtype=np.float32)
        events = chunk["event_label"].values
        texts = chunk["text"].values
        del chunk
        gc.collect()

        # dot product: (n_queries, 1024) @ (1024, chunk_size) → (n_queries, chunk_size)
        scores = query_embs @ emb.T

        for q in range(n_queries):
            q_scores = scores[q]
            for i in range(actual):
                s = float(q_scores[i])
                row_data = (s, offset + i, str(events[i]), str(texts[i])[:TEXT_PREVIEW])
                if len(heaps[q]) < TOP_K:
                    heapq.heappush(heaps[q], row_data)
                elif s > heaps[q][0][0]:
                    heapq.heapreplace(heaps[q], row_data)

        del emb, events, texts, scores
        gc.collect()

        chunk_time = time.perf_counter() - t_chunk
        print(f"    chunk {chunk_idx:>3d}  rows {offset:>9,}–{offset+actual-1:>9,}  "
              f"{chunk_time:.1f}s", flush=True)
        if chunk_idx % 5 == 0:
            print_mem(f"chunk {chunk_idx}")

        offset += actual
        chunk_idx += 1

    con.close()
    scan_time = time.perf_counter() - t_scan
    print(f"    Scan complete: {offset:,} rows in {scan_time:.0f}s")
    print_mem("scan done")

    # ------------------------------------------------------------------
    # Print results (tee to file + stdout)
    # ------------------------------------------------------------------
    fh = open(OUTPUT_PATH, "w", encoding="utf-8")

    tp = lambda *a, **kw: tee_print(*a, file_handle=fh, **kw)

    tp(f"\n{'=' * 100}")
    tp(f"RETRIEVAL PROBE v2 — Top {TOP_K} results per query")
    tp(f"Events: {', '.join(sorted(TYPHOON_EVENTS))}")
    tp(f"Posts scanned: {total_rows:,}")
    tp(f"{'=' * 100}")

    for q in range(n_queries):
        results = sorted(heaps[q], key=lambda x: -x[0])
        tp(f"\n{'─' * 100}")
        tp(f"QUERY: {QUERIES[q]}")
        tp(f"{'─' * 100}")
        for rank, (score, row_idx, event, text) in enumerate(results, 1):
            text_clean = text.replace("\n", " ").strip()
            tp(f"  {rank:>3d}. [{score:.4f}] [{event}]")
            tp(f"       {text_clean}")

    elapsed = time.perf_counter() - t_total
    tp(f"\n>>> Done. {elapsed:.0f}s total.")
    print_mem("final")

    fh.close()
    print(f"\n    Saved to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
