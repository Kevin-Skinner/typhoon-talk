#!/usr/bin/env python3
"""
09a_drop_ondoy.py — Drop Typhoon Ondoy (Ketsana) posts from the cleaned corpus.

Ondoy has only 8 posts in corpus_clean.parquet — far too few to contribute to
topic modeling.  This one-off script removes them in-place so downstream steps
don't carry dead weight.

Reads/writes: data/corpus_clean.parquet
"""

import sys
from pathlib import Path

import pandas as pd

PARQUET = Path("data/corpus_clean.parquet")
ONDOY_LABEL = "Typhoon Ondoy (Ketsana)"


def main():
    if not PARQUET.exists():
        print(f"ERROR: {PARQUET} not found", file=sys.stderr)
        sys.exit(1)

    df = pd.read_parquet(PARQUET)
    n_before = len(df)
    ondoy_mask = df["event_label"] == ONDOY_LABEL
    n_ondoy = ondoy_mask.sum()

    print(f"Before:  {n_before:,} rows")
    print(f"Ondoy:   {n_ondoy:,} rows to drop")

    if n_ondoy == 0:
        print("Nothing to drop — already clean.")
        return

    df = df[~ondoy_mask]
    n_after = len(df)

    df.to_parquet(PARQUET, index=False)

    # Verify
    check = pd.read_parquet(PARQUET, columns=["event_label"])
    remaining = (check["event_label"] == ONDOY_LABEL).sum()

    print(f"After:   {n_after:,} rows  (dropped {n_before - n_after:,})")
    print(f"Verify:  {remaining} Ondoy rows remain")

    if remaining != 0:
        print("WARNING: Ondoy rows still present!", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
