#!/usr/bin/env python3
"""
03_preprocess.py — Load filtered JSONL into a single DuckDB database.

Reads all {RC,RS}_YYYY-MM.jsonl files from data/filtered/, loads them into
a unified 'posts' table preserving all original JSON fields as a raw JSON
column, plus structured columns for the fields we need for analysis, and
derived columns: post_type, created_at, event_label, text.

Strategy: load comments and submissions separately via read_json_auto,
extract the columns we need with explicit types, then UNION ALL into
a single posts table.

Output: data/reddit.duckdb
"""

import json
import logging
import re
import sys
import time
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import OUTPUT_DIR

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
# Paths
# ---------------------------------------------------------------------------

FILTERED_DIR = Path(OUTPUT_DIR)
MANIFEST_PATH = Path("data/manifest.json")
DB_PATH = Path("data/reddit.duckdb")

# Columns shared by comments and submissions that we extract as typed columns.
# Everything else is preserved in a 'raw' JSON column.
SHARED_COLS = """
    CAST(id AS VARCHAR) AS id,
    CAST(author AS VARCHAR) AS author,
    CAST(subreddit AS VARCHAR) AS subreddit,
    CAST(created_utc AS BIGINT) AS created_utc,
    CAST(score AS BIGINT) AS score,
    CAST(permalink AS VARCHAR) AS permalink,
"""

# ---------------------------------------------------------------------------
# Manifest lookup
# ---------------------------------------------------------------------------


def build_event_lookup(manifest_path: Path) -> dict[str, str]:
    """Build {YYYY-MM: event_label} from manifest.json."""
    with open(manifest_path) as f:
        manifest = json.load(f)

    lookup = {}
    for entry in manifest["entries"]:
        for month in entry["months"]:
            lookup[month] = entry["event"]
    return lookup


# ---------------------------------------------------------------------------
# Core loader
# ---------------------------------------------------------------------------


def load_jsonl_files():
    event_lookup = build_event_lookup(MANIFEST_PATH)

    # Remove existing DB for a clean build
    if DB_PATH.exists():
        DB_PATH.unlink()
        log.info("Removed existing %s", DB_PATH)
    wal = DB_PATH.with_suffix(".duckdb.wal")
    if wal.exists():
        wal.unlink()

    con = duckdb.connect(str(DB_PATH))

    # Collect files by type, skipping empty
    rc_files = []
    rs_files = []
    for fpath in sorted(FILTERED_DIR.glob("*.jsonl")):
        if fpath.stat().st_size == 0:
            log.info("SKIP %s — empty file", fpath.name)
            continue
        if fpath.name.startswith("RC"):
            rc_files.append(str(fpath))
        elif fpath.name.startswith("RS"):
            rs_files.append(str(fpath))

    log.info("Files: %d comment, %d submission", len(rc_files), len(rs_files))

    t0 = time.time()

    # --- Build event lookup table ---
    con.execute("CREATE TABLE _events (month_tag VARCHAR, event_label VARCHAR)")
    for month_tag, label in event_lookup.items():
        con.execute("INSERT INTO _events VALUES (?, ?)", [month_tag, label])

    # --- Load comments ---
    parts = []
    if rc_files:
        log.info("Loading %d comment files...", len(rc_files))
        file_t0 = time.time()
        con.execute(
            """
            CREATE TEMP TABLE _rc_raw AS
            SELECT * FROM read_json_auto(?,
                format='newline_delimited',
                union_by_name=true,
                convert_strings_to_integers=false,
                maximum_object_size=10485760,
                ignore_errors=true,
                filename=true)
            """,
            [rc_files],
        )
        rc_count = con.execute("SELECT count(*) FROM _rc_raw").fetchone()[0]
        log.info("  Comments raw: %d rows (%.1fs)", rc_count, time.time() - file_t0)

        # Per-file counts
        per_file = con.execute(
            "SELECT filename, count(*) FROM _rc_raw GROUP BY filename ORDER BY filename"
        ).fetchall()
        for fname, n in per_file:
            log.info("    %s: %d", Path(fname).name, n)

        parts.append(
            f"""
            SELECT
                {SHARED_COLS}
                CAST(body AS VARCHAR) AS body,
                CAST(parent_id AS VARCHAR) AS parent_id,
                CAST(link_id AS VARCHAR) AS link_id,
                NULL AS title,
                NULL AS selftext,
                NULL AS domain,
                NULL AS url,
                CAST(NULL AS BIGINT) AS num_comments,
                'comment' AS post_type,
                epoch_ms(CAST(created_utc AS BIGINT) * 1000) AS created_at,
                e.event_label,
                CAST(body AS VARCHAR) AS text,
                filename
            FROM _rc_raw c
            LEFT JOIN _events e
                ON e.month_tag = regexp_extract(c.filename, '(\\d{{4}}-\\d{{2}})', 1)
            """
        )

    # --- Load submissions ---
    if rs_files:
        log.info("Loading %d submission files...", len(rs_files))
        file_t0 = time.time()
        con.execute(
            """
            CREATE TEMP TABLE _rs_raw AS
            SELECT * FROM read_json_auto(?,
                format='newline_delimited',
                union_by_name=true,
                convert_strings_to_integers=false,
                maximum_object_size=10485760,
                ignore_errors=true,
                filename=true)
            """,
            [rs_files],
        )
        rs_count = con.execute("SELECT count(*) FROM _rs_raw").fetchone()[0]
        log.info("  Submissions raw: %d rows (%.1fs)", rs_count, time.time() - file_t0)

        per_file = con.execute(
            "SELECT filename, count(*) FROM _rs_raw GROUP BY filename ORDER BY filename"
        ).fetchall()
        for fname, n in per_file:
            log.info("    %s: %d", Path(fname).name, n)

        parts.append(
            f"""
            SELECT
                {SHARED_COLS}
                NULL AS body,
                NULL AS parent_id,
                NULL AS link_id,
                CAST(title AS VARCHAR) AS title,
                CAST(selftext AS VARCHAR) AS selftext,
                CAST(domain AS VARCHAR) AS domain,
                CAST(url AS VARCHAR) AS url,
                CAST(num_comments AS BIGINT) AS num_comments,
                'submission' AS post_type,
                epoch_ms(CAST(created_utc AS BIGINT) * 1000) AS created_at,
                e.event_label,
                COALESCE(CAST(title AS VARCHAR), '') || ' ' || COALESCE(CAST(selftext AS VARCHAR), '') AS text,
                filename
            FROM _rs_raw s
            LEFT JOIN _events e
                ON e.month_tag = regexp_extract(s.filename, '(\\d{{4}}-\\d{{2}})', 1)
            """
        )

    # --- Create unified posts table ---
    log.info("Building unified posts table...")
    union_sql = " UNION ALL ".join(parts)
    con.execute(f"CREATE TABLE posts AS {union_sql}")

    # Clean up
    if rc_files:
        con.execute("DROP TABLE _rc_raw")
    if rs_files:
        con.execute("DROP TABLE _rs_raw")
    con.execute("DROP TABLE _events")

    # Drop the filename column (only needed for event join)
    con.execute("ALTER TABLE posts DROP COLUMN filename")

    total_rows = con.execute("SELECT count(*) FROM posts").fetchone()[0]
    total_elapsed = time.time() - t0

    log.info("=" * 60)
    log.info("DONE — %d total rows in posts table, %.1fs", total_rows, total_elapsed)

    # Summary
    summary = con.execute(
        """
        SELECT event_label, post_type, count(*) AS n
        FROM posts
        GROUP BY event_label, post_type
        ORDER BY event_label, post_type
        """
    ).fetchall()
    log.info("Summary by event and type:")
    for event, post_type, n in summary:
        log.info("  %-45s %-12s %8d", event, post_type, n)

    total_by_type = con.execute(
        "SELECT post_type, count(*) FROM posts GROUP BY post_type"
    ).fetchall()
    for pt, n in total_by_type:
        log.info("  TOTAL %-12s %8d", pt, n)

    db_size = DB_PATH.stat().st_size / (1024 * 1024)
    log.info("Database: %s (%.1f MB)", DB_PATH, db_size)
    log.info("=" * 60)

    con.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    load_jsonl_files()
