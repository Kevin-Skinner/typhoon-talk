"""
04_sanity_check.py — Keyword frequency sanity check for flood signal in the corpus.

Queries data/reddit.duckdb and counts posts containing flood-related keywords
(English + Tagalog), grouped by event_label and post_type. Outputs two views:

1. Per-event summary: keyword hit count, total posts, hit rate (%)
2. Per-keyword pivot table: hit count per event_label (wide format)

Results printed to terminal and saved to data/sanity_check.csv.
"""

import duckdb
import csv
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reddit.duckdb"
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "sanity_check.csv"

KEYWORDS_EN = ["flood", "typhoon", "storm", "rain", "evacuate",
               "evacuation", "stranded", "landslide"]
KEYWORDS_TL = ["baha", "bagyo", "ulan", "likas", "nakulong",
               "bagyos", "pagbaha"]
ALL_KEYWORDS = KEYWORDS_EN + KEYWORDS_TL


def build_keyword_pattern(keywords: list[str]) -> str:
    """Build a single regex alternation pattern for case-insensitive matching."""
    escaped = [kw.replace("(", r"\(").replace(")", r"\)") for kw in keywords]
    return "(?i)(?:" + "|".join(escaped) + ")"


def main():
    con = duckdb.connect(str(DB_PATH), read_only=True)

    pattern = build_keyword_pattern(ALL_KEYWORDS)

    # ── View 1: Per event_label + post_type summary ──────────────────────
    view1_sql = f"""
    SELECT
        event_label,
        post_type,
        COUNT(*) FILTER (WHERE regexp_matches(text, '{pattern}'))  AS keyword_hits,
        COUNT(*)                                                   AS total_posts,
        ROUND(100.0 * keyword_hits / total_posts, 2)              AS hit_rate_pct
    FROM posts
    GROUP BY event_label, post_type
    ORDER BY event_label, post_type
    """
    view1 = con.sql(view1_sql).fetchall()
    v1_cols = ["event_label", "post_type", "keyword_hits", "total_posts", "hit_rate_pct"]

    print("=" * 90)
    print("VIEW 1 — Keyword hit rate by event & post type")
    print("=" * 90)
    # Column widths
    w = [38, 12, 13, 13, 12]
    header = "".join(c.ljust(w[i]) for i, c in enumerate(v1_cols))
    print(header)
    print("-" * 90)
    for row in view1:
        line = "".join(str(v).ljust(w[i]) for i, v in enumerate(row))
        print(line)
    print()

    # ── View 2: Per-keyword pivot (wide) ─────────────────────────────────
    # Get distinct event labels in order
    events = [r[0] for r in con.sql(
        "SELECT DISTINCT event_label FROM posts ORDER BY event_label"
    ).fetchall()]

    # Build per-keyword, per-event counts via SQL CASE expressions
    case_parts = []
    for ev in events:
        safe_ev = ev.replace("'", "''")
        case_parts.append(
            f"SUM(CASE WHEN event_label = '{safe_ev}' THEN 1 ELSE 0 END) AS \"{ev}\""
        )

    pivot_rows = []
    for kw in ALL_KEYWORDS:
        kw_pattern = build_keyword_pattern([kw])
        cols = ", ".join(case_parts)
        sql = f"""
        SELECT {cols}
        FROM posts
        WHERE regexp_matches(text, '{kw_pattern}')
        """
        row = con.sql(sql).fetchone()
        pivot_rows.append((kw, *row))

    pivot_cols = ["keyword"] + events

    print("=" * 130)
    print("VIEW 2 — Per-keyword hits by event (pivot)")
    print("=" * 130)
    # Determine column widths: keyword col 16, event cols based on header length
    kw_w = 16
    ev_ws = [max(len(e), 8) + 2 for e in events]
    header = "keyword".ljust(kw_w) + "".join(e.ljust(ev_ws[i]) for i, e in enumerate(events))
    print(header)
    print("-" * 130)
    for row in pivot_rows:
        line = str(row[0]).ljust(kw_w) + "".join(str(row[i + 1]).ljust(ev_ws[i]) for i in range(len(events)))
        print(line)
    print()

    # ── Save both views to CSV ───────────────────────────────────────────
    with open(OUT_PATH, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["# View 1: Per event_label + post_type"])
        writer.writerow(v1_cols)
        writer.writerows(view1)
        writer.writerow([])
        writer.writerow(["# View 2: Per-keyword pivot"])
        writer.writerow(pivot_cols)
        writer.writerows(pivot_rows)

    print(f"Results saved to {OUT_PATH}")
    con.close()


if __name__ == "__main__":
    main()
