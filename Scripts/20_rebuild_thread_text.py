"""
20_rebuild_thread_text.py — Build versioned thread_text + translations with
prominent per-post date-time delimiters.

Why: 13_reconstruct_threads.py concatenated posts with a plain '---' separator
and dropped per-post timestamps during STRING_AGG. The interactive map and
review surfaces benefit from clearer post boundaries with explicit times.

Format per delimiter (3 lines):
    ================================================================
                      SUBMISSION · 2024-10-02 22:30 PHT
    ================================================================

The first post in each thread is labeled SUBMISSION; subsequent posts are
COMMENT. Times are Asia/Manila (PHT, UTC+8) — local time of the events and
discourse.

Scope: the 35 rows in infra_flood_threads (the threads on the map). The bulk
threads.parquet, the DuckDB infra_flood_threads.thread_text column, and the
canonical data/thread_translations.json are NOT modified — outputs go to new
versioned files alongside the originals.

Inputs:
  - data/reddit.duckdb : posts table + infra_flood_threads (read-only)
  - data/thread_translations.json : canonical translations (read-only)

Outputs (versioned, never overwritten):
  - data/infra_flood_threads_text_<DATE>.parquet
      columns: thread_index, thread_text
  - data/thread_translations_<DATE>.json
      same shape as the canonical file

Translation alignment: the translator's chunk count rarely matches the post
count (it merges short adjacent posts), so we get full per-post delimiters
only on threads where chunk count == post count. Otherwise we prepend a
single thread-level SUBMISSION delimiter and leave the body alone.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pandas as pd

DB_PATH = "data/reddit.duckdb"
TRANS_IN = Path("data/thread_translations.json")

VERSION = "2026-04-26"
TEXT_OUT = Path(f"data/infra_flood_threads_text_{VERSION}.parquet")
TRANS_OUT = Path(f"data/thread_translations_{VERSION}.json")

PHT = timezone(timedelta(hours=8))
DELIM_WIDTH = 64
OLD_SEP = "\n\n---\n\n"


def fmt_dt(utc_seconds: int) -> str:
    return datetime.fromtimestamp(utc_seconds, tz=PHT).strftime("%Y-%m-%d %H:%M PHT")


def make_delim(label: str, dt_str: str, width: int = DELIM_WIDTH) -> str:
    bar = "=" * width
    inner = f"{label} · {dt_str}"
    pad = max(0, (width - len(inner)) // 2)
    centered = " " * pad + inner
    return f"{bar}\n{centered}\n{bar}"


def build_thread_text(posts: list[tuple[str, int, str]]) -> str:
    """posts is a list of (role, created_utc, text), already in display order."""
    parts = []
    for i, (_role, c_utc, text) in enumerate(posts):
        label = "SUBMISSION" if i == 0 else "COMMENT"
        parts.append(make_delim(label, fmt_dt(c_utc)))
        parts.append(text)
    return "\n\n".join(parts)


def reformat_translation(old_translation: str, posts: list[tuple[str, int, str]]) -> tuple[str, bool]:
    """Returns (new_text, fully_aligned).
    - fully_aligned=True : per-post delimiters applied (chunk count == post count)
    - fully_aligned=False : single thread-level SUBMISSION header prepended,
                            body left as-is (translator merged some posts)."""
    chunks = old_translation.split(OLD_SEP)
    if len(chunks) == len(posts):
        parts = []
        for i, (chunk, (_role, c_utc, _t)) in enumerate(zip(chunks, posts)):
            label = "SUBMISSION" if i == 0 else "COMMENT"
            parts.append(make_delim(label, fmt_dt(c_utc)))
            parts.append(chunk)
        return "\n\n".join(parts), True
    sub_utc = posts[0][1]
    header = make_delim("SUBMISSION", fmt_dt(sub_utc))
    return f"{header}\n\n{old_translation}", False


def main():
    if TEXT_OUT.exists() or TRANS_OUT.exists():
        raise SystemExit(
            f"Refusing to overwrite existing versioned outputs.\n"
            f"  {TEXT_OUT} exists: {TEXT_OUT.exists()}\n"
            f"  {TRANS_OUT} exists: {TRANS_OUT.exists()}\n"
            f"Bump VERSION at the top of this script."
        )

    con = duckdb.connect(DB_PATH, read_only=True)
    rows = con.execute("""
        SELECT thread_index, thread_id, event_label
        FROM infra_flood_threads
        ORDER BY thread_index
    """).fetchall()
    print(f"Building versioned thread_text for {len(rows)} threads — version {VERSION}")

    translations = json.loads(TRANS_IN.read_text()) if TRANS_IN.exists() else {}

    text_records: list[dict] = []
    new_translations: dict[str, str] = {}
    trans_full = 0
    trans_partial = 0
    trans_missing = 0

    for idx, (thread_index, thread_id, event_label) in enumerate(rows):
        posts_df = con.execute("""
            SELECT post_type, created_utc, text,
                   CASE WHEN post_type='submission' THEN 0 ELSE 1 END AS sort_key
            FROM posts
            WHERE event_label = ?
              AND text IS NOT NULL AND LENGTH(TRIM(text)) > 0
              AND (
                    (post_type='submission' AND id = ?)
                 OR (post_type='comment'    AND SUBSTR(link_id, 4) = ?)
              )
            ORDER BY sort_key, created_utc
        """, [event_label, thread_id, thread_id]).fetchall()

        if not posts_df:
            print(f"  [thread {thread_index}/{thread_id}] no posts found — skipping")
            continue

        posts = [(pt, cu, tx) for (pt, cu, tx, _sk) in posts_df]
        new_text = build_thread_text(posts)
        text_records.append({"thread_index": thread_index, "thread_text": new_text})

        old_trans = translations.get(str(thread_index))
        if old_trans:
            new_trans, fully = reformat_translation(old_trans, posts)
            new_translations[str(thread_index)] = new_trans
            if fully:
                trans_full += 1
            else:
                trans_partial += 1
        else:
            trans_missing += 1

        if idx == 0:
            print("\n--- preview (thread {}) ---".format(thread_index))
            print(new_text[:1200])
            print("--- end preview ---\n")

    con.close()

    # Carry forward any translations not in infra_flood_threads (safety)
    for k, v in translations.items():
        if k not in new_translations:
            new_translations[k] = v

    pd.DataFrame(text_records).to_parquet(TEXT_OUT, index=False)
    TRANS_OUT.write_text(json.dumps(new_translations, ensure_ascii=False, indent=2))

    print(f"Wrote {TEXT_OUT}  ({len(text_records)} rows)")
    print(f"Wrote {TRANS_OUT}")
    print(f"Translations: full={trans_full}, header-only={trans_partial}, missing={trans_missing}")


if __name__ == "__main__":
    main()
