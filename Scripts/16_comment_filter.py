"""
Per-comment filter: shrink thread input for the downstream LLM pass.

Within each thread flagged by 15_filter_and_rescan.py (19,858 threads), split
back into individual posts and decide keep/drop per post:

  - SUBMISSION: always keep. It sets the thread's context.
  - COMMENT:    keep if it contains either
                  (a) a filtered-gazetteer name match, OR
                  (b) a flood-related keyword
                drop otherwise.

Dropped comments are NOT deleted from the raw corpus — their IDs are logged
per thread so that any thread the LLM later flags as relevant can be
re-expanded to full context by re-querying reddit.duckdb.

Inputs:
  data/reddit.duckdb                        — raw posts
  data/Gazetteer/gazetteer_filtered.parquet — 87K filtered gazetteer
  data/gazetteer_hits_filtered.parquet      — tells us which threads were flagged

Outputs:
  data/threads_filtered.parquet   — compacted threads for LLM pass
  data/comment_filter_log.txt     — char-reduction report
"""

import re
import time
from collections import Counter
from pathlib import Path

import ahocorasick
import duckdb
import pandas as pd

DB_PATH = "data/reddit.duckdb"
GAZETTEER_FILTERED = "data/Gazetteer/gazetteer_filtered.parquet"
HITS_FILTERED = "data/gazetteer_hits_filtered.parquet"
OUT_PARQUET = Path("data/threads_filtered.parquet")
OUT_LOG = Path("data/comment_filter_log.txt")

TYPHOON_EVENTS = [
    "Typhoon Kristine (Trami)",
    "Typhoon Odette (Rai)",
    "Typhoon Rolly/Ulysses (Goni/Vamco)",
    "Typhoon Yolanda (Haiyan)",
]

# Flood-related vocabulary. Conservative: targeted words that are
# distinctive to flood/typhoon discourse, avoiding very generic terms
# like "water" or "rain" on their own (we want precision here, not recall —
# a missed comment is recoverable from the raw corpus, but a kept one
# consumes LLM tokens).
FLOOD_KEYWORDS = {
    # English flood/impact
    "flood", "floods", "flooded", "flooding", "floodwater", "floodwaters",
    "typhoon", "typhoons", "storm", "storms", "stormy",
    "evacuate", "evacuated", "evacuating", "evacuation", "evacuee", "evacuees",
    "stranded", "rescue", "rescued", "rescuing",
    "landslide", "landslides", "mudslide",
    "submerged", "impassable", "washed",
    "disaster", "calamity",
    # Tagalog / Cebuano flood/impact
    "baha", "bumaha", "binaha", "pagbaha", "binabaha", "bumabaha",
    "lubog", "nalubog", "lumubog",
    "bagyo", "bagyong", "bagyos", "unos",
    "likas", "lumikas", "nilikas", "ilikas", "paglikas",
    "sagip", "sinagip", "sagipin",
    "nakulong", "naipit", "naiwan",
    "guho", "pagguho", "gumuho",
    "sira", "nasira", "wasak", "nawasak",
    "rumaragasa", "lumalakas",
    "pasensya", "tulong",  # common in help-requesting flood posts
}


# ---------------------------------------------------------------------------
# Signal detection
# ---------------------------------------------------------------------------

_word_char = re.compile(r"\w", re.UNICODE)


def is_word_boundary(text, start, end):
    before = start == 0 or not _word_char.match(text[start - 1])
    after = end == len(text) or not _word_char.match(text[end])
    return before and after


def build_automaton(patterns):
    A = ahocorasick.Automaton()
    for p in patterns:
        A.add_word(p, p)
    A.make_automaton()
    return A


def has_any_match(text, automaton):
    """True if any pattern in automaton matches as a whole word in text."""
    if not isinstance(text, str) or not text:
        return False
    text_lc = text.lower()
    for end_idx, pat in automaton.iter(text_lc):
        start_idx = end_idx - len(pat) + 1
        if is_word_boundary(text_lc, start_idx, end_idx + 1):
            return True
    return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    t0 = time.time()
    report = []

    def log(msg):
        print(msg)
        report.append(msg)

    log("=" * 60)
    log("COMMENT FILTER (per-post signal pruning)")
    log("=" * 60)

    # --- Load flagged thread IDs ---
    log("\n--- Loading flagged threads ---")
    hits = pd.read_parquet(HITS_FILTERED)
    flagged_thread_ids = set(hits["thread_id"].unique())
    log(f"Flagged threads: {len(flagged_thread_ids):,}")

    # --- Load filtered gazetteer names ---
    log("\n--- Building gazetteer automaton ---")
    gz = pd.read_parquet(GAZETTEER_FILTERED)
    gz_names = set(gz["_name_lc"].dropna().unique()) if "_name_lc" in gz.columns else set(
        gz["name"].astype(str).str.strip().str.lower().unique()
    )
    # Drop any that fell below the minimum length boundary
    gz_names = {n for n in gz_names if isinstance(n, str) and len(n) >= 3}
    gz_auto = build_automaton(gz_names)
    log(f"Gazetteer patterns: {len(gz_names):,}")

    # --- Build flood keyword automaton ---
    flood_auto = build_automaton(FLOOD_KEYWORDS)
    log(f"Flood keyword patterns: {len(FLOOD_KEYWORDS):,}")

    # --- Query raw posts for flagged threads ---
    log("\n--- Querying raw posts ---")
    con = duckdb.connect(DB_PATH, read_only=True)
    events_list = "(" + ", ".join(f"'{e}'" for e in TYPHOON_EVENTS) + ")"

    # Build a DuckDB temp table of flagged thread ids
    con.execute("CREATE TEMP TABLE flagged_ids (thread_id VARCHAR)")
    con.executemany("INSERT INTO flagged_ids VALUES (?)", [(tid,) for tid in flagged_thread_ids])

    query = f"""
    WITH base AS (
      SELECT
        CASE
          WHEN post_type = 'submission' THEN id
          ELSE SUBSTR(link_id, 4)
        END AS thread_id,
        post_type,
        id            AS post_id,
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
    )
    SELECT b.*
    FROM base b
    JOIN flagged_ids f USING (thread_id)
    ORDER BY thread_id,
             CASE WHEN post_type = 'submission' THEN 0 ELSE 1 END,
             created_utc
    """
    posts = con.execute(query).fetchdf()
    log(f"Posts retrieved: {len(posts):,}")
    log(f"  Submissions: {(posts['post_type'] == 'submission').sum():,}")
    log(f"  Comments:    {(posts['post_type'] == 'comment').sum():,}")

    # --- Apply per-post filter ---
    log("\n--- Scanning posts for signal ---")
    t_scan = time.time()

    keep = []
    drop_reasons = Counter()
    total = len(posts)
    for i, row in enumerate(posts.itertuples(index=False)):
        if i and i % 50000 == 0:
            log(f"  {i:,} / {total:,} ({(time.time()-t_scan):.0f}s)")

        if row.post_type == "submission":
            keep.append(True)
            drop_reasons["kept_submission"] += 1
            continue

        text = row.text
        has_gaz = has_any_match(text, gz_auto)
        has_flood = has_any_match(text, flood_auto)
        if has_gaz or has_flood:
            keep.append(True)
            if has_gaz and has_flood:
                drop_reasons["kept_comment_both"] += 1
            elif has_gaz:
                drop_reasons["kept_comment_gaz"] += 1
            else:
                drop_reasons["kept_comment_flood"] += 1
        else:
            keep.append(False)
            drop_reasons["dropped_comment"] += 1

    log(f"Scan time: {time.time() - t_scan:.1f}s")
    posts["keep"] = keep

    log("\n--- Filter outcomes ---")
    for k, v in drop_reasons.most_common():
        log(f"  {k:30s} {v:>10,}")

    # --- Rebuild thread text from kept posts ---
    log("\n--- Reassembling compacted threads ---")

    kept_posts = posts[posts["keep"]]
    dropped_posts = posts[~posts["keep"]]

    # Group by thread_id and build the compacted text
    def build_thread_text(group):
        return "\n\n---\n\n".join(group["text"].tolist())

    grouped_kept = kept_posts.groupby("thread_id", sort=False)
    grouped_all = posts.groupby("thread_id", sort=False)

    rows = []
    for thread_id, g in grouped_kept:
        all_g = grouped_all.get_group(thread_id)
        dropped_ids = all_g.loc[~all_g["keep"], "post_id"].tolist()
        rows.append({
            "thread_id": thread_id,
            "subreddit": g["subreddit"].iloc[0],
            "event_label": g["event_label"].iloc[0],
            "first_created_utc": int(all_g["created_utc"].min()),
            "last_created_utc": int(all_g["created_utc"].max()),
            "original_post_count": len(all_g),
            "kept_post_count": len(g),
            "dropped_post_count": len(all_g) - len(g),
            "has_submission": int((g["post_type"] == "submission").any()),
            "thread_text": build_thread_text(g),
            "dropped_post_ids": dropped_ids,
        })

    out = pd.DataFrame(rows)
    out["total_chars"] = out["thread_text"].str.len()

    # Handle the edge case: threads where submission wasn't in corpus AND
    # all comments got dropped. Those end up with 0 kept posts — they're
    # gone from grouped_kept entirely, so we need to recover any
    # thread_id that was in flagged_thread_ids but not in `out`.
    surviving = set(out["thread_id"])
    emptied = flagged_thread_ids - surviving
    log(f"Threads with all posts dropped (filtered out): {len(emptied):,}")

    # --- Stats ---
    log("\n--- Size reduction ---")
    orig_chars = posts["text"].str.len().sum()
    kept_chars = int(out["total_chars"].sum())
    log(f"Original char total (across flagged threads):   {orig_chars:,}")
    log(f"Kept char total (after per-comment filter):     {kept_chars:,}")
    log(f"Reduction:                                       {100*(1 - kept_chars/orig_chars):.1f}%")

    log(f"\nOriginal post count:   {len(posts):,}")
    log(f"Kept post count:       {int(posts['keep'].sum()):,}")
    log(f"Dropped post count:    {int((~posts['keep']).sum()):,}")

    log("\n--- Per-thread kept/dropped distribution ---")
    log(out[["original_post_count", "kept_post_count", "dropped_post_count", "total_chars"]].describe().round(1).to_string())

    log("\n--- Per-event summary ---")
    per_event = out.groupby("event_label").agg(
        threads=("thread_id", "count"),
        kept_posts=("kept_post_count", "sum"),
        dropped_posts=("dropped_post_count", "sum"),
        kept_chars=("total_chars", "sum"),
    )
    per_event["drop_rate_pct"] = (
        100 * per_event["dropped_posts"]
        / (per_event["kept_posts"] + per_event["dropped_posts"])
    ).round(1)
    log(per_event.to_string())

    log("\n--- Final LLM input volume estimate ---")
    log(f"Threads for LLM:  {len(out):,}")
    log(f"Total chars:      {kept_chars:,}")
    log(f"Mean chars:       {out['total_chars'].mean():,.0f}")
    log(f"Median chars:     {out['total_chars'].median():,.0f}")
    log(f"Max chars:        {int(out['total_chars'].max()):,}")
    log(f"Rough input tokens: ~{kept_chars // 4:,}")

    # --- Save ---
    out.to_parquet(OUT_PARQUET, index=False)
    log(f"\nSaved -> {OUT_PARQUET}")

    # --- Spot check ---
    log("\n--- Spot check: 3 random threads (before/after) ---")
    sample = out.sample(min(3, len(out)), random_state=42)
    for _, row in sample.iterrows():
        log(f"\n[thread {row['thread_id']}] "
            f"event={row['event_label']} "
            f"kept={row['kept_post_count']}/{row['original_post_count']} posts "
            f"chars={row['total_chars']}")
        preview = row["thread_text"][:350].replace("\n", " ")
        log(f"  kept preview: {preview}...")

    log(f"\nElapsed: {time.time() - t0:.1f}s")

    with open(OUT_LOG, "w") as f:
        f.write("\n".join(report))


if __name__ == "__main__":
    main()
