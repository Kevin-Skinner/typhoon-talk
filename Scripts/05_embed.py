#!/usr/bin/env python3
"""
05_embed.py — Embed all posts using multilingual-e5-large and store in DuckDB.

Reads the text column from data/reddit.duckdb, embeds with
intfloat/multilingual-e5-large via sentence-transformers on CUDA,
and writes a FLOAT[1024] embedding column back to the posts table.

Checkpoint every 50k rows — safe to interrupt and resume.
"""

import logging
import subprocess
import sys
import time
from pathlib import Path

import duckdb
import torch
from sentence_transformers import SentenceTransformer

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
    level=logging.INFO,
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reddit.duckdb"
MODEL_NAME = "intfloat/multilingual-e5-large"
BATCH_SIZE = 64
CHECKPOINT_EVERY = 50_000  # rows between checkpoints

# ---------------------------------------------------------------------------
# GPU gate
# ---------------------------------------------------------------------------


def check_gpu():
    """Abort if CUDA is not available."""
    log.info("Checking GPU availability...")

    # nvidia-smi check
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            log.info("  nvidia-smi: %s", result.stdout.strip())
        else:
            log.error("  nvidia-smi failed: %s", result.stderr.strip())
            sys.exit(1)
    except FileNotFoundError:
        log.error("  nvidia-smi not found — no NVIDIA driver in this environment")
        sys.exit(1)

    # torch CUDA check
    if not torch.cuda.is_available():
        log.error("  torch.cuda.is_available() = False — aborting")
        sys.exit(1)

    log.info("  torch CUDA: %s (%s)", torch.cuda.get_device_name(0),
             f"{torch.cuda.get_device_properties(0).total_memory / 1e9:.1f} GB")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    check_gpu()

    # --- Connect and prepare schema ---
    con = duckdb.connect(str(DB_PATH))

    # Add embedding column if it doesn't exist yet
    cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='posts'"
    ).fetchall()]
    if "embedding" not in cols:
        log.info("Adding embedding column to posts table...")
        con.execute("ALTER TABLE posts ADD COLUMN embedding FLOAT[1024]")

    # --- Determine which rows still need embedding ---
    total_rows = con.execute("SELECT count(*) FROM posts").fetchone()[0]
    done_rows = con.execute(
        "SELECT count(*) FROM posts WHERE embedding IS NOT NULL"
    ).fetchone()[0]
    remaining = total_rows - done_rows
    log.info("Total: %d | Already embedded: %d | Remaining: %d", total_rows, done_rows, remaining)

    if remaining == 0:
        log.info("All rows already embedded — nothing to do.")
        con.close()
        return

    # --- Load model ---
    log.info("Loading model %s...", MODEL_NAME)
    t0 = time.time()
    model = SentenceTransformer(MODEL_NAME, device="cuda")
    log.info("Model loaded in %.1fs", time.time() - t0)

    # --- Embed in batches ---
    embed_start = time.time()
    processed = 0
    checkpoint_counter = 0

    while True:
        # Fetch a chunk of un-embedded rows
        batch = con.execute(
            """
            SELECT id, text
            FROM posts
            WHERE embedding IS NULL
            LIMIT ?
            """,
            [BATCH_SIZE],
        ).fetchall()

        if not batch:
            break

        ids = [row[0] for row in batch]
        # e5 models expect "query: " or "passage: " prefix for best results;
        # for storage/clustering use "passage: "
        texts = ["passage: " + (row[1] if row[1] else "") for row in batch]

        # Encode
        embeddings = model.encode(texts, batch_size=BATCH_SIZE, show_progress_bar=False,
                                  normalize_embeddings=True)

        # Write back — use executemany with UPDATE
        update_data = [(emb.tolist(), row_id) for emb, row_id in zip(embeddings, ids)]
        con.executemany(
            "UPDATE posts SET embedding = ? WHERE id = ?",
            update_data,
        )

        processed += len(batch)
        checkpoint_counter += len(batch)

        # Progress
        elapsed = time.time() - embed_start
        rate = processed / elapsed if elapsed > 0 else 0
        eta = (remaining - processed) / rate if rate > 0 else 0
        log.info(
            "  %d / %d (%.1f%%) | %.0f rows/s | ETA %dm%02ds",
            done_rows + processed, total_rows,
            100 * (done_rows + processed) / total_rows,
            rate,
            int(eta) // 60, int(eta) % 60,
        )

        # Checkpoint — force WAL flush so progress survives interruption
        if checkpoint_counter >= CHECKPOINT_EVERY:
            log.info("  CHECKPOINT at %d rows", done_rows + processed)
            con.execute("CHECKPOINT")
            checkpoint_counter = 0

    # Final checkpoint
    con.execute("CHECKPOINT")
    total_elapsed = time.time() - embed_start
    log.info("=" * 60)
    log.info("DONE — embedded %d rows in %.1fm (%.0f rows/s)",
             processed, total_elapsed / 60, processed / total_elapsed if total_elapsed > 0 else 0)
    log.info("=" * 60)

    con.close()


if __name__ == "__main__":
    main()
