#!/usr/bin/env python3
"""
02_full_run.py — Manifest-driven batch runner for the Reddit .zst filter pipeline.

Reads data/manifest.json, resolves each month to RC_ and RS_ .zst paths,
and runs the streaming subreddit filter from 01_filter.py on each.

Designed for nohup:
    nohup python Scripts/02_full_run.py > /dev/null 2>&1 &

Progress is logged to both terminal and data/filtered/run_log.txt.
"""

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import DATA_ROOT, OUTPUT_DIR

# Can't import from a filename starting with digits, so use importlib
import importlib.util

_filter_spec = importlib.util.spec_from_file_location(
    "filter_mod",
    Path(__file__).resolve().parent / "01_filter.py",
)
_filter_mod = importlib.util.module_from_spec(_filter_spec)
_filter_spec.loader.exec_module(_filter_mod)
stream_filter_zst = _filter_mod.stream_filter_zst

# ---------------------------------------------------------------------------
# Logging — dual output: terminal + file
# ---------------------------------------------------------------------------

MANIFEST_PATH = Path("data/manifest.json")
LOG_PATH = Path(OUTPUT_DIR) / "run_log.txt"


def setup_logging():
    Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    file_handler = logging.FileHandler(LOG_PATH, mode="a", encoding="utf-8")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # Avoid duplicate handlers on re-import
    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(stream_handler)

    return logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# File resolution
# ---------------------------------------------------------------------------

PREFIXES = ["RC", "RS"]


def resolve_zst_paths(month_tag: str) -> list[Path]:
    """Resolve a YYYY-MM tag to existing .zst file paths.

    Checks both layouts:
      - Legacy flat: {DATA_ROOT}/reddit/{comments,submissions}/{RC,RS}_YYYY-MM.zst
      - Monthly:     {DATA_ROOT}/MM-YYYY/reddit/{comments,submissions}/{RC,RS}_YYYY-MM.zst
    """
    root = Path(DATA_ROOT)
    yyyy, mm = month_tag.split("-")
    subdirs = {"RC": "comments", "RS": "submissions"}
    paths = []

    for prefix in PREFIXES:
        fname = f"{prefix}_{month_tag}.zst"
        sub = subdirs[prefix]

        # Legacy flat
        candidate = root / "reddit" / sub / fname
        if candidate.exists():
            paths.append(candidate)
            continue

        # Monthly layout (MM-YYYY)
        candidate = root / f"{mm}-{yyyy}" / "reddit" / sub / fname
        if candidate.exists():
            paths.append(candidate)

    return paths


# ---------------------------------------------------------------------------
# Batch runner
# ---------------------------------------------------------------------------


def run_batch(clean: bool):
    log = setup_logging()

    log.info("=" * 60)
    log.info("BATCH RUN STARTED at %s", datetime.now().isoformat())
    log.info("=" * 60)

    # Load manifest
    with open(MANIFEST_PATH) as f:
        manifest = json.load(f)

    out_dir = Path(OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Clean if requested
    if clean:
        removed = 0
        for f in out_dir.glob("*.jsonl"):
            f.unlink()
            removed += 1
        log.info("--clean: removed %d JSONL files from %s", removed, out_dir)

    # Build work list
    work = []
    for entry in manifest["entries"]:
        event = entry["event"]
        for month in entry["months"]:
            for zst_path in resolve_zst_paths(month):
                work.append((event, month, zst_path))

    log.info("Manifest: %d entries, %d total .zst files to process", len(manifest["entries"]), len(work))

    # Check for skips
    skipped = 0
    to_process = []
    for event, month, zst_path in work:
        prefix = "RC" if zst_path.name.startswith("RC") else "RS"
        out_path = out_dir / f"{prefix}_{month}.jsonl"
        if out_path.exists() and not clean:
            log.info("  SKIP %s — output exists: %s", zst_path.name, out_path.name)
            skipped += 1
        else:
            to_process.append((event, month, zst_path))

    log.info("%d files to process, %d skipped (output exists)", len(to_process), skipped)

    if not to_process:
        log.info("Nothing to do.")
        return

    # Process
    total_scanned = 0
    total_matched = 0
    t0 = time.time()

    for i, (event, month, zst_path) in enumerate(to_process, 1):
        log.info(
            "[%d/%d] %s — %s (%s)",
            i,
            len(to_process),
            zst_path.name,
            event,
            month,
        )
        file_t0 = time.time()
        stats = stream_filter_zst(zst_path, out_dir)
        file_elapsed = time.time() - file_t0

        rate = (
            f"{100 * stats['matched'] / stats['scanned']:.4f}%"
            if stats["scanned"] > 0
            else "N/A"
        )
        log.info(
            "  DONE %s — %d scanned, %d matched, rate=%s, %.1fs -> %s",
            zst_path.name,
            stats["scanned"],
            stats["matched"],
            rate,
            file_elapsed,
            stats["output_path"],
        )

        total_scanned += stats["scanned"]
        total_matched += stats["matched"]

    total_elapsed = time.time() - t0
    log.info("=" * 60)
    log.info(
        "BATCH COMPLETE — %d files processed, %d skipped",
        len(to_process),
        skipped,
    )
    log.info(
        "  Total: %d lines scanned, %d lines matched, %.1fs elapsed",
        total_scanned,
        total_matched,
        total_elapsed,
    )
    log.info("  Output: %s", out_dir.resolve())
    log.info("  Log: %s", LOG_PATH.resolve())
    log.info("=" * 60)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Manifest-driven batch filter for Reddit .zst corpus."
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Delete existing JSONL output files before running.",
    )
    args = parser.parse_args()
    run_batch(clean=args.clean)


if __name__ == "__main__":
    main()
