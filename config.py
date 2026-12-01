"""Shared configuration for the flood discourse pipeline."""

import os

# Tier 1 Philippine subreddits (lowercase for case-insensitive matching).
# Manila excluded: confirmed dead in data (single removed comment, all-caps sub name).
TARGET_SUBS = {
    "philippines",
    "cebu",
    "davao",
    "iloilo",
    "cagayandeoro",
}

# Raw Reddit .zst dumps (read only by 01_filter.py / 02_full_run.py).
# Override with REDDIT_DATA_ROOT; default is the original external drive.
DATA_ROOT = os.environ.get("REDDIT_DATA_ROOT", "/mnt/i/Reddit Data/")
OUTPUT_DIR = "data/filtered"
