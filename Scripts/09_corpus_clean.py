#!/usr/bin/env python3
"""
09_corpus_clean.py — Filter structural noise from the Reddit corpus.

The first BERTopic run (07a/07b) produced 11 topics dominated entirely by
Reddit platform artifacts: AutoModerator, deleted/removed content, daily
discussion boilerplate, and mod bot messages.  This script produces a cleaned
subset for re-running topic modeling.

Filters applied (in order):
  1. Drop baseline event windows (keep only typhoon events)
  2. Drop bot / mod authors (AutoModerator, the_yaya, Philippines-ModTeam)
  3. Drop deleted/removed text ('[deleted]', '[removed]')
  4. Drop very short posts (< 15 chars after stripping whitespace)

Does NOT modify reddit.duckdb — writes outputs to separate files.

Outputs:
  - data/corpus_clean.parquet   (text, embedding, event_label, id, author)
  - data/corpus_clean_log.txt   (filtering report + spot-check sample)
"""

import gc
import io
import random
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
OUT_PARQUET = Path(__file__).resolve().parent.parent / "data" / "corpus_clean.parquet"
OUT_LOG = Path(__file__).resolve().parent.parent / "data" / "corpus_clean_log.txt"

CHUNK_SIZE = 50_000  # rows per DuckDB read to control memory

# Events to keep (typhoon periods only)
TYPHOON_EVENTS = {
    "Typhoon Kristine (Trami)",
    "Typhoon Odette (Rai)",
    "Typhoon Rolly/Ulysses (Goni/Vamco)",
    "Typhoon Yolanda (Haiyan)",
    "Typhoon Ondoy (Ketsana)",
}

# Bot / mod authors whose posts are structural noise
BOT_AUTHORS = {
    "AutoModerator",
    "the_yaya",
    "Philippines-ModTeam",
}

# Exact text values that are content-free
DELETED_TEXTS = {"[deleted]", "[removed]"}

# Minimum text length after stripping whitespace
MIN_TEXT_LEN = 15

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class TeeWriter:
    """Write to both a StringIO buffer and stdout simultaneously."""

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


def fmt_count(n):
    return f"{n:>10,}"


def fmt_pct(n, total):
    return f"{n / total * 100:5.1f}%" if total else "  N/A"

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    t0 = time.time()
    log = TeeWriter()

    con = duckdb.connect(str(DB_PATH), read_only=True)

    # ------------------------------------------------------------------
    # Total corpus size
    # ------------------------------------------------------------------
    total_rows = con.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    log.print(f"Total posts in corpus: {fmt_count(total_rows)}")
    log.print()

    # ------------------------------------------------------------------
    # Filter 1: Temporal scope — keep typhoon events only
    # ------------------------------------------------------------------
    event_placeholders = ", ".join(f"'{e}'" for e in sorted(TYPHOON_EVENTS))
    baseline_count = con.execute(
        f"SELECT COUNT(*) FROM posts WHERE event_label NOT IN ({event_placeholders})"
    ).fetchone()[0]
    typhoon_count = total_rows - baseline_count
    log.print("Filter 1 — Drop baseline events")
    log.print(f"  Baselines removed:  {fmt_count(baseline_count)} ({fmt_pct(baseline_count, total_rows)})")
    log.print(f"  Typhoon posts kept: {fmt_count(typhoon_count)}")
    log.print()

    # ------------------------------------------------------------------
    # Filter 2: Bot / mod authors
    # ------------------------------------------------------------------
    bot_placeholders = ", ".join(f"'{a}'" for a in sorted(BOT_AUTHORS))
    bot_in_typhoon = con.execute(
        f"SELECT COUNT(*) FROM posts "
        f"WHERE event_label IN ({event_placeholders}) "
        f"  AND author IN ({bot_placeholders})"
    ).fetchone()[0]
    after_bots = typhoon_count - bot_in_typhoon
    log.print("Filter 2 — Drop bot / mod authors")
    for author in sorted(BOT_AUTHORS):
        n = con.execute(
            f"SELECT COUNT(*) FROM posts "
            f"WHERE event_label IN ({event_placeholders}) AND author = ?",
            [author],
        ).fetchone()[0]
        log.print(f"  {author:<25s}: {fmt_count(n)}")
    log.print(f"  Total bots removed:       {fmt_count(bot_in_typhoon)} ({fmt_pct(bot_in_typhoon, typhoon_count)})")
    log.print(f"  Posts remaining:           {fmt_count(after_bots)}")
    log.print()

    # ------------------------------------------------------------------
    # Filter 3: Deleted / removed text
    # ------------------------------------------------------------------
    del_in_scope = con.execute(
        f"SELECT COUNT(*) FROM posts "
        f"WHERE event_label IN ({event_placeholders}) "
        f"  AND author NOT IN ({bot_placeholders}) "
        f"  AND TRIM(text) IN ('[deleted]', '[removed]')"
    ).fetchone()[0]
    after_del = after_bots - del_in_scope
    log.print("Filter 3 — Drop [deleted] / [removed] text")
    log.print(f"  Removed: {fmt_count(del_in_scope)} ({fmt_pct(del_in_scope, after_bots)})")
    log.print(f"  Posts remaining: {fmt_count(after_del)}")
    log.print()

    # ------------------------------------------------------------------
    # Filter 4: Very short posts
    # ------------------------------------------------------------------
    short_in_scope = con.execute(
        f"SELECT COUNT(*) FROM posts "
        f"WHERE event_label IN ({event_placeholders}) "
        f"  AND author NOT IN ({bot_placeholders}) "
        f"  AND TRIM(text) NOT IN ('[deleted]', '[removed]') "
        f"  AND LENGTH(TRIM(text)) < {MIN_TEXT_LEN}"
    ).fetchone()[0]
    after_short = after_del - short_in_scope
    log.print(f"Filter 4 — Drop posts with < {MIN_TEXT_LEN} chars (after strip)")
    log.print(f"  Removed: {fmt_count(short_in_scope)} ({fmt_pct(short_in_scope, after_del)})")
    log.print(f"  Posts remaining: {fmt_count(after_short)}")
    log.print()

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    total_removed = total_rows - after_short
    log.print("=" * 60)
    log.print("Filtering summary")
    log.print(f"  Input:            {fmt_count(total_rows)}")
    log.print(f"  Baselines:       -{fmt_count(baseline_count)}")
    log.print(f"  Bots/mods:       -{fmt_count(bot_in_typhoon)}")
    log.print(f"  Deleted/removed: -{fmt_count(del_in_scope)}")
    log.print(f"  Short text:      -{fmt_count(short_in_scope)}")
    log.print(f"  Total removed:   -{fmt_count(total_removed)} ({fmt_pct(total_removed, total_rows)})")
    log.print(f"  Final clean set:  {fmt_count(after_short)} ({fmt_pct(after_short, total_rows)})")
    log.print("=" * 60)
    log.print()

    # ------------------------------------------------------------------
    # Export cleaned subset via chunked reads
    # ------------------------------------------------------------------
    log.print("Exporting cleaned corpus to parquet ...")

    where_clause = (
        f"WHERE event_label IN ({event_placeholders}) "
        f"  AND author NOT IN ({bot_placeholders}) "
        f"  AND TRIM(text) NOT IN ('[deleted]', '[removed]') "
        f"  AND LENGTH(TRIM(text)) >= {MIN_TEXT_LEN}"
    )

    # Count to verify
    verify_count = con.execute(f"SELECT COUNT(*) FROM posts {where_clause}").fetchone()[0]
    assert verify_count == after_short, (
        f"Count mismatch: expected {after_short}, got {verify_count}"
    )

    # Write parquet incrementally using pyarrow to avoid holding all
    # embeddings in memory as Python lists (which OOM-killed the previous
    # approach: 885K × 1024 Python floats ≈ 30+ GB).
    import pyarrow as pa
    import pyarrow.parquet as pq

    select_cols = "id, author, text, event_label, embedding"
    total_in_db = con.execute(
        f"SELECT COUNT(*) FROM posts {where_clause}"
    ).fetchone()[0]

    schema = pa.schema([
        ("id", pa.string()),
        ("author", pa.string()),
        ("text", pa.string()),
        ("event_label", pa.string()),
        ("embedding", pa.list_(pa.float32())),
    ])

    writer = pq.ParquetWriter(str(OUT_PARQUET), schema)
    rows_written = 0
    # For event distribution and spot-check, collect lightweight columns only
    event_labels_all = []
    spot_check_rows = []  # up to 10 random rows for spot-check

    offset = 0
    while offset < total_in_db:
        rows = con.execute(
            f"SELECT {select_cols} FROM posts {where_clause} "
            f"LIMIT {CHUNK_SIZE} OFFSET {offset}"
        ).fetchall()
        if not rows:
            break

        ids = [r[0] for r in rows]
        authors = [r[1] for r in rows]
        texts = [r[2] for r in rows]
        events = [r[3] for r in rows]
        embs = [list(r[4]) for r in rows]

        batch = pa.RecordBatch.from_arrays(
            [
                pa.array(ids, type=pa.string()),
                pa.array(authors, type=pa.string()),
                pa.array(texts, type=pa.string()),
                pa.array(events, type=pa.string()),
                pa.array(embs, type=pa.list_(pa.float32())),
            ],
            schema=schema,
        )
        writer.write_batch(batch)

        event_labels_all.extend(events)

        # Reservoir sample for spot-check (collect up to 10 rows)
        for j in range(len(ids)):
            candidate = {"event_label": events[j], "author": authors[j], "text": texts[j]}
            if len(spot_check_rows) < 10:
                spot_check_rows.append(candidate)
            else:
                k = random.randint(0, rows_written + j)
                if k < 10:
                    spot_check_rows[k] = candidate

        rows_written += len(rows)
        offset += len(rows)
        elapsed = time.time() - t0
        log.print(f"  {offset:>10,} / {total_in_db:,} rows written  ({elapsed:.0f}s)")

        del rows, ids, authors, texts, events, embs, batch
        gc.collect()

    writer.close()
    parquet_mb = OUT_PARQUET.stat().st_size / (1024 * 1024)
    log.print(f"  Wrote {OUT_PARQUET.name}: {rows_written:,} rows, {parquet_mb:.1f} MB")
    log.print()

    # ------------------------------------------------------------------
    # Event-label distribution of cleaned corpus
    # ------------------------------------------------------------------
    log.print("Event-label distribution (cleaned corpus):")
    dist = pd.Series(event_labels_all).value_counts().sort_values(ascending=False)
    for event, count in dist.items():
        log.print(f"  {event:<45s} {fmt_count(count)} ({fmt_pct(count, rows_written)})")
    log.print()

    # ------------------------------------------------------------------
    # Spot-check: 10 random surviving posts
    # ------------------------------------------------------------------
    log.print("Spot-check — 10 random surviving posts:")
    log.print("-" * 70)
    for i, row in enumerate(spot_check_rows, 1):
        preview = row["text"][:200].replace("\n", " ")
        log.print(f"  [{i:2d}] event={row['event_label']}")
        log.print(f"       author={row['author']}")
        log.print(f"       text: {preview}")
        log.print()

    # ------------------------------------------------------------------
    # Save log
    # ------------------------------------------------------------------
    elapsed = time.time() - t0
    log.print(f"Done in {elapsed:.1f}s")

    OUT_LOG.write_text(log.getvalue(), encoding="utf-8")
    print(f"Report saved to {OUT_LOG.name}")

    con.close()


if __name__ == "__main__":
    main()
