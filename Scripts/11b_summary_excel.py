#!/usr/bin/env python3
"""
11b_summary_excel.py — Export summary statistics to a report-ready Excel file.

Reads from reddit.duckdb and corpus_clean.parquet, produces a single .xlsx
with three sheets:
  1. Overview     — high-level corpus numbers
  2. By Event     — per-event breakdown
  3. By Subreddit — per-subreddit breakdown

Output: data/summary_stats.xlsx
"""

from pathlib import Path

import duckdb
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reddit.duckdb"
CLEAN_PARQUET = Path(__file__).resolve().parent.parent / "data" / "corpus_clean.parquet"
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "summary_stats.xlsx"

# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

HEADER_FONT = Font(bold=True, size=11)
HEADER_FILL = PatternFill(start_color="D9E2F3", end_color="D9E2F3", fill_type="solid")
TITLE_FONT = Font(bold=True, size=13)
THIN_BORDER = Border(
    bottom=Side(style="thin", color="999999"),
)
PCT_FMT = "0.0%"
NUM_FMT = "#,##0"
DEC_FMT = "#,##0.0"
ALIGN_CENTER = Alignment(horizontal="center", vertical="center")
ALIGN_RIGHT = Alignment(horizontal="right", vertical="center")
ALIGN_LEFT = Alignment(horizontal="left", vertical="center")


def style_header_row(ws, row, ncols):
    """Apply header styling to a row."""
    for col in range(1, ncols + 1):
        cell = ws.cell(row=row, column=col)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = ALIGN_CENTER
        cell.border = THIN_BORDER


def auto_width(ws, min_width=10, max_width=45):
    """Auto-fit column widths based on content."""
    for col_cells in ws.columns:
        col_letter = get_column_letter(col_cells[0].column)
        lengths = []
        for cell in col_cells:
            if cell.value is not None:
                lengths.append(len(str(cell.value)))
        width = max(min(max(lengths, default=min_width) + 3, max_width), min_width)
        ws.column_dimensions[col_letter].width = width


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    con = duckdb.connect(str(DB_PATH), read_only=True)
    wb = Workbook()

    # ==================================================================
    # Sheet 1: Overview
    # ==================================================================
    ws = wb.active
    ws.title = "Overview"

    ws.cell(row=1, column=1, value="Corpus Summary Statistics").font = TITLE_FONT

    # --- Corpus size ---
    total = con.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    comments = con.execute(
        "SELECT COUNT(*) FROM posts WHERE post_type = 'comment'"
    ).fetchone()[0]
    submissions = total - comments
    unique_users = con.execute(
        "SELECT COUNT(DISTINCT author) FROM posts"
    ).fetchone()[0]

    user_stats = con.execute("""
        WITH per_user AS (
            SELECT COUNT(*) AS n FROM posts GROUP BY author
        )
        SELECT
            ROUND(AVG(n), 1) AS mean_posts,
            MEDIAN(n)        AS median_posts,
            MODE(n)          AS mode_posts
        FROM per_user
    """).fetchone()

    clean_count = None
    if CLEAN_PARQUET.exists():
        clean_count = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{CLEAN_PARQUET}')"
        ).fetchone()[0]

    overview_data = [
        ("Metric", "Value"),
        ("Total Content", total),
        ("Comments", comments),
        ("Submissions", submissions),
        ("Comment %", comments / total),
        ("Unique Users", unique_users),
        ("Mean Content per User", user_stats[0]),
        ("Median Content per User", int(user_stats[1])),
        ("Mode Content per User", int(user_stats[2])),
    ]
    if clean_count is not None:
        overview_data.append(("Content After Cleaning", clean_count))
        overview_data.append(("Removed by Cleaning", total - clean_count))
        overview_data.append(("% Removed", (total - clean_count) / total))

    start_row = 3
    for i, (metric, value) in enumerate(overview_data):
        r = start_row + i
        ws.cell(row=r, column=1, value=metric).alignment = ALIGN_LEFT
        cell = ws.cell(row=r, column=2, value=value)
        cell.alignment = ALIGN_RIGHT
        if isinstance(value, float) and value < 1:
            cell.number_format = PCT_FMT
        elif isinstance(value, (int, float)) and value >= 100:
            cell.number_format = NUM_FMT
        elif isinstance(value, float):
            cell.number_format = DEC_FMT

    style_header_row(ws, start_row, 2)
    auto_width(ws)

    # ==================================================================
    # Sheet 2: By Event
    # ==================================================================
    ws2 = wb.create_sheet("By Event")
    ws2.cell(row=1, column=1, value="Breakdown by Event").font = TITLE_FONT

    event_rows = con.execute("""
        WITH length_stats AS (
            SELECT
                event_label,
                ROUND(AVG(
                    LENGTH(text) - LENGTH(REPLACE(text, ' ', '')) + 1
                ), 1) AS mean_words,
                MEDIAN(
                    LENGTH(text) - LENGTH(REPLACE(text, ' ', '')) + 1
                ) AS median_words
            FROM posts
            WHERE text IS NOT NULL AND LENGTH(TRIM(text)) > 0
            GROUP BY event_label
        )
        SELECT
            p.event_label,
            COUNT(*) AS total,
            SUM(CASE WHEN p.post_type = 'comment' THEN 1 ELSE 0 END) AS comments,
            SUM(CASE WHEN p.post_type = 'submission' THEN 1 ELSE 0 END) AS submissions,
            COUNT(DISTINCT p.author) AS users,
            ls.mean_words,
            ls.median_words
        FROM posts p
        JOIN length_stats ls ON ls.event_label = p.event_label
        GROUP BY p.event_label, ls.mean_words, ls.median_words
        ORDER BY MIN(p.created_at)
    """).fetchall()

    headers = ["Event", "Content", "% of Corpus", "Comments", "Submissions",
               "Unique Users", "Mean Words", "Median Words"]
    start_row = 3
    for c, h in enumerate(headers, 1):
        ws2.cell(row=start_row, column=c, value=h)
    style_header_row(ws2, start_row, len(headers))

    for i, (label, tot, comm, sub, users, mean_w, med_w) in enumerate(event_rows):
        r = start_row + 1 + i
        ws2.cell(row=r, column=1, value=label).alignment = ALIGN_LEFT
        ws2.cell(row=r, column=2, value=tot).number_format = NUM_FMT
        ws2.cell(row=r, column=3, value=tot / total).number_format = PCT_FMT
        ws2.cell(row=r, column=4, value=comm).number_format = NUM_FMT
        ws2.cell(row=r, column=5, value=sub).number_format = NUM_FMT
        ws2.cell(row=r, column=6, value=users).number_format = NUM_FMT
        ws2.cell(row=r, column=7, value=mean_w).number_format = DEC_FMT
        ws2.cell(row=r, column=8, value=int(med_w)).number_format = NUM_FMT
        for c in range(2, len(headers) + 1):
            ws2.cell(row=r, column=c).alignment = ALIGN_RIGHT

    auto_width(ws2)

    # ==================================================================
    # Sheet 3: By Subreddit
    # ==================================================================
    ws3 = wb.create_sheet("By Subreddit")
    ws3.cell(row=1, column=1, value="Breakdown by Subreddit").font = TITLE_FONT

    sub_rows = con.execute("""
        SELECT
            subreddit,
            COUNT(*) AS total,
            SUM(CASE WHEN post_type = 'comment' THEN 1 ELSE 0 END) AS comments,
            SUM(CASE WHEN post_type = 'submission' THEN 1 ELSE 0 END) AS submissions,
            COUNT(DISTINCT author) AS users
        FROM posts
        GROUP BY subreddit
        ORDER BY total DESC
    """).fetchall()

    headers3 = ["Subreddit", "Content", "% of Corpus", "Comments", "Submissions", "Unique Users"]
    start_row = 3
    for c, h in enumerate(headers3, 1):
        ws3.cell(row=start_row, column=c, value=h)
    style_header_row(ws3, start_row, len(headers3))

    for i, (sub, tot, comm, subs_count, users) in enumerate(sub_rows):
        r = start_row + 1 + i
        ws3.cell(row=r, column=1, value=sub).alignment = ALIGN_LEFT
        ws3.cell(row=r, column=2, value=tot).number_format = NUM_FMT
        ws3.cell(row=r, column=3, value=tot / total).number_format = PCT_FMT
        ws3.cell(row=r, column=4, value=comm).number_format = NUM_FMT
        ws3.cell(row=r, column=5, value=subs_count).number_format = NUM_FMT
        ws3.cell(row=r, column=6, value=users).number_format = NUM_FMT
        for c in range(2, len(headers3) + 1):
            ws3.cell(row=r, column=c).alignment = ALIGN_RIGHT

    auto_width(ws3)

    # ==================================================================
    # Save
    # ==================================================================
    con.close()
    wb.save(str(OUT_PATH))
    print(f"Saved to {OUT_PATH}")


if __name__ == "__main__":
    main()
