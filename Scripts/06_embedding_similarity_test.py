#!/usr/bin/env python3
"""
06_embedding_similarity_test.py — Cross-lingual embedding similarity demo.

Quick diagnostic to show that intfloat/multilingual-e5-large aligns
English and Tagalog translations into nearby regions of embedding space.

Tests flood-related, infrastructure-related, and baseline (unrelated) word
pairs using both single words and short phrases.  Prints cosine similarity
and dot product side-by-side (should be identical for L2-normalised vectors).

No artifacts saved — stdout only.
"""

import sys
import time

import numpy as np
import torch
from sentence_transformers import SentenceTransformer

# ---------------------------------------------------------------------------
# Config — matches 05_embed.py pipeline settings
# ---------------------------------------------------------------------------

MODEL_NAME = "intfloat/multilingual-e5-large"
PREFIX = "passage: "  # same prefix used in the corpus embedding pipeline

# ---------------------------------------------------------------------------
# Word / phrase pairs  (English, Tagalog)
# ---------------------------------------------------------------------------

FLOOD_PAIRS = {
    "single": [
        ("flood",       "baha"),
        ("typhoon",     "bagyo"),
        ("rain",        "ulan"),
        ("evacuation",  "likas"),
        ("stranded",    "nakulong"),
    ],
    "phrase": [
        ("severe flooding",         "malaking baha"),
        ("strong typhoon",          "malakas na bagyo"),
        ("heavy rain",              "malakas na ulan"),
        ("forced evacuation",       "sapilitang paglikas"),
        ("stranded residents",      "mga nakulong na residente"),
    ],
}

INFRA_PAIRS = {
    "single": [
        ("bridge",    "tulay"),
        ("road",      "daan"),
        ("building",  "gusali"),
        ("power",     "kuryente"),
        ("school",    "paaralan"),
    ],
    "phrase": [
        ("collapsed bridge",     "gumuho na tulay"),
        ("flooded road",         "binahang daan"),
        ("damaged building",     "nasirang gusali"),
        ("power outage",         "brownout ng kuryente"),
        ("evacuation center",    "evacuation center sa paaralan"),
    ],
}

# Baselines — unrelated pairs that should show LOW similarity
BASELINE_EN_TL_UNRELATED = [
    ("flood",    "tulay"),       # flood vs bridge
    ("typhoon",  "kuryente"),    # typhoon vs power/electricity
    ("rain",     "gusali"),      # rain vs building
    ("bridge",   "bagyo"),       # bridge vs typhoon
    ("school",   "baha"),        # school vs flood
]

BASELINE_EN_EN_UNRELATED = [
    ("flood",     "computer"),
    ("typhoon",   "furniture"),
    ("rain",      "basketball"),
    ("bridge",    "breakfast"),
    ("evacuation","guitar"),
]

BASELINE_TL_TL_UNRELATED = [
    ("baha",      "kompyuter"),   # flood vs computer
    ("bagyo",     "upuan"),       # typhoon vs chair
    ("ulan",      "basketball"),  # rain vs basketball
    ("tulay",     "almusal"),     # bridge vs breakfast
    ("likas",     "gitara"),      # evacuation vs guitar
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def embed(model: SentenceTransformer, texts: list[str]) -> np.ndarray:
    """Embed a list of raw terms/phrases with the pipeline prefix."""
    prefixed = [PREFIX + t for t in texts]
    return model.encode(prefixed, normalize_embeddings=True, show_progress_bar=False)


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


def dot_product(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b))


def print_pair_table(pairs: list[tuple[str, str]], emb_map: dict[str, np.ndarray],
                     label: str):
    """Print a formatted table for a group of word pairs."""
    print(f"\n{'=' * 72}")
    print(f"  {label}")
    print(f"{'=' * 72}")
    print(f"  {'Term A':<28} {'Term B':<28} {'CosSim':>7}  {'Dot':>7}")
    print(f"  {'-'*28} {'-'*28} {'-'*7}  {'-'*7}")

    sims = []
    for a, b in pairs:
        cs = cosine_sim(emb_map[a], emb_map[b])
        dp = dot_product(emb_map[a], emb_map[b])
        sims.append(cs)
        print(f"  {a:<28} {b:<28} {cs:>7.4f}  {dp:>7.4f}")

    avg = np.mean(sims)
    print(f"  {'-'*28} {'-'*28} {'-'*7}  {'-'*7}")
    print(f"  {'AVERAGE':<57} {avg:>7.4f}")
    return avg


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    # --- Device selection (GPU preferred, CPU fine for ~50 embeddings) ---
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Device: {device}")

    print(f"Loading {MODEL_NAME}...")
    t0 = time.time()
    model = SentenceTransformer(MODEL_NAME, device=device)
    print(f"Model loaded in {time.time() - t0:.1f}s\n")

    # --- Collect every unique term/phrase we need to embed ---
    all_terms: set[str] = set()

    for group in (FLOOD_PAIRS, INFRA_PAIRS):
        for pairs in group.values():
            for a, b in pairs:
                all_terms.update([a, b])

    for pairs in (BASELINE_EN_TL_UNRELATED, BASELINE_EN_EN_UNRELATED,
                  BASELINE_TL_TL_UNRELATED):
        for a, b in pairs:
            all_terms.update([a, b])

    term_list = sorted(all_terms)
    print(f"Embedding {len(term_list)} unique terms...\n")
    vectors = embed(model, term_list)
    emb_map = {term: vec for term, vec in zip(term_list, vectors)}

    # --- Print results by category ---
    averages: dict[str, float] = {}

    # Cross-lingual translation pairs
    averages["Flood (single word, EN-TL)"] = print_pair_table(
        FLOOD_PAIRS["single"], emb_map, "FLOOD — Single-word translations (EN <-> TL)")

    averages["Flood (phrase, EN-TL)"] = print_pair_table(
        FLOOD_PAIRS["phrase"], emb_map, "FLOOD — Short-phrase translations (EN <-> TL)")

    averages["Infra (single word, EN-TL)"] = print_pair_table(
        INFRA_PAIRS["single"], emb_map, "INFRASTRUCTURE — Single-word translations (EN <-> TL)")

    averages["Infra (phrase, EN-TL)"] = print_pair_table(
        INFRA_PAIRS["phrase"], emb_map, "INFRASTRUCTURE — Short-phrase translations (EN <-> TL)")

    # Baselines
    averages["Baseline EN-TL unrelated"] = print_pair_table(
        BASELINE_EN_TL_UNRELATED, emb_map, "BASELINE — Unrelated cross-lingual (EN <-> TL)")

    averages["Baseline EN-EN unrelated"] = print_pair_table(
        BASELINE_EN_EN_UNRELATED, emb_map, "BASELINE — Unrelated same-language (EN <-> EN)")

    averages["Baseline TL-TL unrelated"] = print_pair_table(
        BASELINE_TL_TL_UNRELATED, emb_map, "BASELINE — Unrelated same-language (TL <-> TL)")

    # --- Summary ---
    print(f"\n{'=' * 72}")
    print("  SUMMARY — Average cosine similarity by category")
    print(f"{'=' * 72}")
    print(f"  {'Category':<40} {'Avg CosSim':>10}")
    print(f"  {'-'*40} {'-'*10}")
    for cat, avg in averages.items():
        print(f"  {cat:<40} {avg:>10.4f}")

    # Compute gap
    translation_avg = np.mean([v for k, v in averages.items()
                               if "unrelated" not in k.lower()])
    baseline_avg = np.mean([v for k, v in averages.items()
                            if "unrelated" in k.lower()])
    gap = translation_avg - baseline_avg
    print(f"  {'-'*40} {'-'*10}")
    print(f"  {'Translation pairs (mean)':<40} {translation_avg:>10.4f}")
    print(f"  {'Baseline unrelated (mean)':<40} {baseline_avg:>10.4f}")
    print(f"  {'Gap (translation - baseline)':<40} {gap:>10.4f}")
    print()


if __name__ == "__main__":
    main()
