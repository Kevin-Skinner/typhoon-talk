"""
Reconstruct Reddit threads from the posts table.

Groups submissions with their comments via link_id to produce one row per
thread. This is the unit of analysis for downstream location matching and
flood-relevance classification, because the (submission + comments) context
is often needed to resolve whether a location mention relates to flooding.

Input:
  data/reddit.duckdb  — posts table (text, link_id, event_label, ...)

Outputs:
  data/threads.parquet   — one row per thread with concatenated text
  data/threads_log.txt   — reconstruction stats + spot check
"""

import time
from pathlib import Path

import duckdb
import pandas as pd

DB_PATH = "data/reddit.duckdb"
OUT_PARQUET = Path("data/threads.parquet")
OUT_LOG = Path("data/threads_log.txt")

TYPHOON_EVENTS = [
    "Typhoon Kristine (Trami)",
    "Typhoon Odette (Rai)",
    "Typhoon Rolly/Ulysses (Goni/Vamco)",
    "Typhoon Yolanda (Haiyan)",
]


def main():
    t0 = time.time()
    report = []

    def log(msg):
        print(msg)
        report.append(msg)

    log("=" * 60)
    log("THREAD RECONSTRUCTION")
    log("=" * 60)

    con = duckdb.connect(DB_PATH, read_only=True)

    # Build a typhoon-only working view. The link_id on comments is like
    # 't3_9szuq' — strip the prefix to match against submission.id.
    events_list = "(" + ", ".join(f"'{e}'" for e in TYPHOON_EVENTS) + ")"

    log("\n--- Building thread aggregation ---")

    # Single SQL pass:
    #  1. Derive submission_id per row:
    #       - submissions: their own id
    #       - comments: link_id with the 't3_' prefix stripped
    #  2. Group by (submission_id, event_label, subreddit)
    #  3. Aggregate text — submission title/selftext first, then comments
    #     ordered by created_utc so the thread reads chronologically.
    query = f"""
    WITH base AS (
      SELECT
        CASE
          WHEN post_type = 'submission' THEN id
          ELSE SUBSTR(link_id, 4)  -- strip 't3_'
        END AS thread_id,
        post_type,
        id                AS post_id,
        author,
        subreddit,
        event_label,
        created_utc,
        score,
        text
      FROM posts
      WHERE event_label IN {events_list}
        AND text IS NOT NULL
        AND LENGTH(TRIM(text)) > 0
    ),
    ordered AS (
      SELECT
        thread_id,
        post_type,
        post_id,
        author,
        subreddit,
        event_label,
        created_utc,
        score,
        text,
        -- Sort order: submission first, then comments by time
        CASE WHEN post_type = 'submission' THEN 0 ELSE 1 END AS sort_key
      FROM base
    )
    SELECT
      thread_id,
      -- The first subreddit/event_label encountered; submissions win the tie
      ANY_VALUE(subreddit) AS subreddit,
      ANY_VALUE(event_label) AS event_label,
      MIN(created_utc) AS first_created_utc,
      MAX(created_utc) AS last_created_utc,
      COUNT(*) AS post_count,
      SUM(CASE WHEN post_type = 'submission' THEN 1 ELSE 0 END) AS has_submission,
      SUM(CASE WHEN post_type = 'comment' THEN 1 ELSE 0 END) AS comment_count,
      -- Concatenate text in thread order: submission first, then comments by time.
      -- Separator '\\n\\n---\\n\\n' keeps post boundaries visible to the matcher/LLM.
      STRING_AGG(text, '\\n\\n---\\n\\n' ORDER BY sort_key, created_utc) AS thread_text,
      SUM(LENGTH(text)) AS total_chars
    FROM ordered
    GROUP BY thread_id
    """

    log("Running aggregation query...")
    df = con.execute(query).fetchdf()
    log(f"Threads built: {len(df):,}")

    # --- Orphan analysis ---
    log("\n--- Orphan analysis ---")
    orphan_comments = df[df["has_submission"] == 0]
    with_submission = df[df["has_submission"] > 0]
    log(f"Threads with submission in corpus:   {len(with_submission):,}")
    log(f"Orphan threads (comments only):      {len(orphan_comments):,}")
    log(f"  (submission was outside our filter window or subreddit)")

    submission_only = df[df["comment_count"] == 0]
    log(f"Submissions with no comments:        {len(submission_only):,}")

    # --- Per-event breakdown ---
    log("\n--- Per-event thread counts ---")
    per_event = df.groupby("event_label").agg(
        threads=("thread_id", "count"),
        posts=("post_count", "sum"),
        mean_posts_per_thread=("post_count", "mean"),
        median_posts_per_thread=("post_count", "median"),
    ).round(1)
    log(per_event.to_string())

    # --- Thread size distribution ---
    log("\n--- Thread size (post_count) distribution ---")
    buckets = pd.cut(
        df["post_count"],
        bins=[0, 1, 2, 5, 10, 25, 50, 100, 10_000],
        labels=["1", "2", "3-5", "6-10", "11-25", "26-50", "51-100", "100+"],
    )
    log(buckets.value_counts().sort_index().to_string())

    # --- Character length ---
    log("\n--- Thread text length (chars) ---")
    log(df["total_chars"].describe().round(0).to_string())

    # --- Save ---
    # Drop the sort helper, keep thread_text as the primary content column.
    out_df = df[[
        "thread_id", "subreddit", "event_label",
        "first_created_utc", "last_created_utc",
        "post_count", "comment_count", "has_submission",
        "total_chars", "thread_text",
    ]].copy()

    out_df.to_parquet(OUT_PARQUET, index=False)
    log(f"\nSaved to {OUT_PARQUET}")

    # --- Spot check ---
    log("\n--- Spot check: 3 random threads ---")
    sample = out_df.sample(3, random_state=42)
    for _, row in sample.iterrows():
        log(f"\n[thread {row['thread_id']}] "
            f"event={row['event_label']} "
            f"sub={row['subreddit']} "
            f"posts={row['post_count']} chars={row['total_chars']}")
        preview = row["thread_text"][:400].replace("\n", " ")
        log(f"  {preview}...")

    log(f"\nElapsed: {time.time() - t0:.1f}s")

    with open(OUT_LOG, "w") as f:
        f.write("\n".join(report))


if __name__ == "__main__":
    main()
