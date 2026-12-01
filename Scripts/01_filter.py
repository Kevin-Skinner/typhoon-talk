#!/usr/bin/env python3
"""
01_filter.py — Streaming filter pipeline for Reddit .zst corpus.

Reads .zst-compressed JSONL files, filters for target Philippine subreddits,
and writes matched lines to per-month output files.

Two modes:
  - Single-file test:  python Scripts/01_filter.py <path_to.zst>
  - Full directory run: python Scripts/01_filter.py
"""

import argparse
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import zstandard as zstd

# Add project root to path so config is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import TARGET_SUBS, DATA_ROOT, OUTPUT_DIR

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
# Core streaming filter
# ---------------------------------------------------------------------------


def stream_filter_zst(zst_path: Path, out_dir: Path) -> dict:
    """Stream-decompress a .zst file, filter by subreddit, write matches.

    Returns a stats dict: {scanned, matched, elapsed, output_path}.
    """
    # Derive month tag from filename (RC_2023-01.zst -> 2023-01)
    month_tag = _extract_month_tag(zst_path)
    # Prefix distinguishes comments vs submissions in output
    prefix = "RC" if zst_path.name.startswith("RC") else "RS"
    out_path = out_dir / f"{prefix}_{month_tag}.jsonl"

    scanned = 0
    matched = 0
    t0 = time.time()

    dctx = zstd.ZstdDecompressor(max_window_size=2**31)
    with open(zst_path, "rb") as fh:
        reader = dctx.stream_reader(fh)
        text_stream = _line_reader(reader)

        # Append mode so multiple source dirs for the same month merge safely
        with open(out_path, "a", encoding="utf-8") as out_fh:
            for line in text_stream:
                scanned += 1
                if scanned % 2_000_000 == 0:
                    elapsed = time.time() - t0
                    log.info(
                        "  %s — %dM scanned, %d matched (%.0fs)",
                        zst_path.name,
                        scanned // 1_000_000,
                        matched,
                        elapsed,
                    )

                try:
                    obj = json.loads(line)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue

                sub = obj.get("subreddit", "")
                if sub.lower() in TARGET_SUBS:
                    out_fh.write(line if line.endswith("\n") else line + "\n")
                    matched += 1

    elapsed = time.time() - t0
    return {
        "scanned": scanned,
        "matched": matched,
        "elapsed": elapsed,
        "output_path": str(out_path),
    }


def _line_reader(reader, chunk_size: int = 2**24):
    """Yield lines from a zstd stream_reader without loading full file."""
    buf = b""
    while True:
        chunk = reader.read(chunk_size)
        if not chunk:
            break
        buf += chunk
        *lines, buf = buf.split(b"\n")
        for raw_line in lines:
            if raw_line:
                yield raw_line.decode("utf-8", errors="replace")
    if buf:
        yield buf.decode("utf-8", errors="replace")


def _extract_month_tag(zst_path: Path) -> str:
    """Extract YYYY-MM from filename like RC_2023-01.zst."""
    m = re.search(r"(\d{4}-\d{2})", zst_path.name)
    if m:
        return m.group(1)
    return zst_path.stem


# ---------------------------------------------------------------------------
# Directory discovery
# ---------------------------------------------------------------------------


def discover_zst_files(input_dir: Path) -> list[Path]:
    """Find all .zst files under input_dir, sorted by name."""
    zst_files = sorted(input_dir.rglob("*.zst"))
    return zst_files


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def run_single(zst_path: str, output_dir: str):
    """Test mode: filter a single .zst file."""
    zst = Path(zst_path)
    if not zst.exists():
        log.error("File not found: %s", zst)
        sys.exit(1)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    log.info("Single-file mode: %s", zst.name)
    stats = stream_filter_zst(zst, out_dir)
    _log_stats(zst.name, stats)


def run_full(input_dir: str, output_dir: str):
    """Full run: process all .zst files under input_dir."""
    in_dir = Path(input_dir)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    zst_files = discover_zst_files(in_dir)
    log.info("Found %d .zst files under %s", len(zst_files), in_dir)

    if not zst_files:
        log.warning("No .zst files found. Check --input-dir path.")
        return

    total_scanned = 0
    total_matched = 0
    t0 = time.time()

    for i, zst in enumerate(zst_files, 1):
        log.info("[%d/%d] Processing %s", i, len(zst_files), zst.name)
        stats = stream_filter_zst(zst, out_dir)
        _log_stats(zst.name, stats)
        total_scanned += stats["scanned"]
        total_matched += stats["matched"]

    total_elapsed = time.time() - t0
    log.info(
        "=== DONE === %d files, %d lines scanned, %d matched, %.1fs total",
        len(zst_files),
        total_scanned,
        total_matched,
        total_elapsed,
    )


def _log_stats(name: str, stats: dict):
    log.info(
        "  %s — %d scanned, %d matched (%.1fs) -> %s",
        name,
        stats["scanned"],
        stats["matched"],
        stats["elapsed"],
        stats["output_path"],
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Filter Reddit .zst corpus for Philippine subreddits."
    )
    parser.add_argument(
        "zst_file",
        nargs="?",
        default=None,
        help="Path to a single .zst file (test mode). Omit for full run.",
    )
    parser.add_argument(
        "--input-dir",
        default=DATA_ROOT,
        help=f"Root directory containing .zst files (default: {DATA_ROOT})",
    )
    parser.add_argument(
        "--output-dir",
        default=OUTPUT_DIR,
        help=f"Output directory for filtered JSONL (default: {OUTPUT_DIR})",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Delete all files in output dir before running.",
    )
    args = parser.parse_args()

    if args.clean:
        out_dir = Path(args.output_dir)
        if out_dir.exists():
            removed = 0
            for f in out_dir.glob("*.jsonl"):
                f.unlink()
                removed += 1
            log.info("--clean: removed %d JSONL files from %s", removed, out_dir)

    if args.zst_file:
        run_single(args.zst_file, args.output_dir)
    else:
        run_full(args.input_dir, args.output_dir)


if __name__ == "__main__":
    main()
