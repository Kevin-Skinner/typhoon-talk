#!/usr/bin/env python3
"""
10c_sample_prevalence.py — Prevalence analysis on verified HDBSCAN sample
                           assignments from Phase 2 topic modeling.

Input:
  - data/topic_model_phase2/sample_assignments.parquet  (150K rows)
  - data/topic_model_phase2/topic_terms.json

Output:
  - stdout + data/topic_model_phase2/sample_prevalence_report.txt

Analyses:
  1. Event-normalized topic prevalence (all topics, flag >1.5x deviation)
  2. Infrastructure topic deep dive
  3. Overall infrastructure discourse share (headline number)
  4. Top 10 non-infra topics by volume (context)
"""

import io
import json
import sys
from pathlib import Path

import pandas as pd
import numpy as np

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

PHASE_DIR = Path(__file__).resolve().parent.parent / "data" / "topic_model_phase2"
SA_PATH = PHASE_DIR / "sample_assignments.parquet"
TERMS_PATH = PHASE_DIR / "topic_terms.json"
REPORT_PATH = PHASE_DIR / "sample_prevalence_report.txt"

# Infrastructure topic IDs (confirmed via spot-check)
INFRA_TIDS_MANUAL = {26, 38, 174, 74, 92, 23, 143, 66}

# Additional keyword scan for infra topics we might have missed
INFRA_KEYWORDS = {
    "flood", "flooded", "flooding", "floodwater", "baha", "bahain",
    "road", "roads", "bridge", "highway", "kalsada", "tulay",
    "power", "electricity", "blackout", "outage", "brownout", "kuryente",
    "water", "supply", "tubig",
    "hospital", "clinic", "medical", "health", "ospital",
    "school", "shelter", "evacuation", "evacuate", "likas",
    "rescue", "relief", "aid", "donate", "donation",
    "transport", "transportation", "bus", "train", "mrt", "lrt", "jeep",
    "typhoon", "bagyo", "storm", "ulan",
    "drainage", "dam", "dike",
    "infrastructure", "accessible", "accessibility", "disabled",
    "wheelchair", "pwd", "mobility",
    "nuclear", "solar", "energy", "meralco",
}

SHORT_LABELS = {
    "Typhoon Kristine (Trami)": "Kristine",
    "Typhoon Odette (Rai)": "Odette",
    "Typhoon Rolly/Ulysses (Goni/Vamco)": "Rolly/Uly",
    "Typhoon Yolanda (Haiyan)": "Yolanda",
}

DEVIATION_THRESHOLD = 1.5  # flag if event share > 1.5x base rate

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def short(ev):
    return SHORT_LABELS.get(ev, ev)


def topic_label(tid, topic_terms, n=3):
    """Return top-n terms as a compact label."""
    t = topic_terms.get(str(tid))
    if t:
        return ", ".join([x[0] for x in t[:n]])
    return "(no terms)"


class TeeWriter:
    """Write to both stdout and a buffer simultaneously."""
    def __init__(self):
        self.buf = io.StringIO()

    def print(self, *args, **kwargs):
        line = io.StringIO()
        print(*args, file=line, **kwargs)
        text = line.getvalue()
        sys.stdout.write(text)
        self.buf.write(text)

    def getvalue(self):
        return self.buf.getvalue()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    out = TeeWriter()
    p = out.print

    # Load data
    sa = pd.read_parquet(SA_PATH)
    with open(TERMS_PATH) as f:
        topic_terms = json.load(f)

    # Exclude noise
    assigned = sa[sa["topic"] != -1].copy()
    total_assigned = len(assigned)
    total_noise = len(sa) - total_assigned

    p("=" * 80)
    p("SAMPLE PREVALENCE REPORT — Phase 2 Topic Model")
    p("=" * 80)
    p(f"Sample size:        {len(sa):>8,}")
    p(f"Assigned (non-noise): {total_assigned:>6,}  ({total_assigned/len(sa)*100:.1f}%)")
    p(f"Noise (topic -1):   {total_noise:>8,}  ({total_noise/len(sa)*100:.1f}%)")
    p(f"Topics:             {assigned['topic'].nunique():>8}")
    p()

    # Event base rates (among assigned posts)
    event_totals = assigned["event_label"].value_counts()
    event_order = event_totals.index.tolist()
    base_rates = event_totals / total_assigned

    p("Event composition (assigned posts only):")
    for ev in event_order:
        p(f"  {short(ev):12s}  {event_totals[ev]:>6,}  ({base_rates[ev]*100:.1f}%)")
    p()

    # ------------------------------------------------------------------
    # 1. Event-normalized topic prevalence
    # ------------------------------------------------------------------
    p("=" * 80)
    p("1. EVENT-NORMALIZED TOPIC PREVALENCE")
    p("=" * 80)
    p()
    p("Each cell = topic's share of that event's assigned posts (%).")
    p(f"Flag (***) = any event deviates from base rate by >{DEVIATION_THRESHOLD:.1f}x.")
    p()

    # Cross-tab: topic × event
    ct = pd.crosstab(assigned["topic"], assigned["event_label"])
    ct = ct.reindex(columns=event_order, fill_value=0)

    # Normalize: each column / column total → share of that event
    ct_pct = ct.div(event_totals, axis=1) * 100

    # Total count per topic
    topic_totals = ct.sum(axis=1).sort_values(ascending=False)
    ct_pct = ct_pct.loc[topic_totals.index]

    # Detect deviations
    base_pct = base_rates * 100  # base rate as %
    # For each topic-event cell, the "expected" share is:
    #   topic_total / total_assigned * 100
    # The "observed" share of that event is ct_pct[event].
    # Ratio = observed / expected. Flag if > DEVIATION_THRESHOLD.
    expected_pct = (topic_totals / total_assigned * 100)

    flags = {}
    for tid in topic_totals.index:
        exp = expected_pct[tid]
        if exp < 0.01:
            continue
        for ev in event_order:
            obs = ct_pct.loc[tid, ev]
            ratio = obs / exp if exp > 0 else 0
            if ratio > DEVIATION_THRESHOLD or (ratio < 1 / DEVIATION_THRESHOLD and exp > 0.1):
                if tid not in flags:
                    flags[tid] = []
                direction = "HIGH" if ratio > 1 else "LOW"
                flags[tid].append(f"{short(ev)} {ratio:.1f}x")

    # Build display table
    display = pd.DataFrame(index=topic_totals.index)
    display["n"] = topic_totals
    display["terms"] = [topic_label(t, topic_terms, 4) for t in display.index]
    for ev in event_order:
        display[short(ev)] = ct_pct[ev].map(lambda x: f"{x:.2f}")
    display["flag"] = display.index.map(
        lambda t: "; ".join(flags[t]) if t in flags else ""
    )

    pd.set_option("display.max_columns", 20)
    pd.set_option("display.width", 200)
    pd.set_option("display.max_colwidth", 40)
    pd.set_option("display.max_rows", 250)

    p(display.to_string())
    p()
    p(f"Topics with >1.5x deviation: {len(flags)} / {len(topic_totals)}")
    p()

    # ------------------------------------------------------------------
    # 2. Infrastructure topic deep dive
    # ------------------------------------------------------------------
    p("=" * 80)
    p("2. INFRASTRUCTURE TOPIC DEEP DIVE")
    p("=" * 80)
    p()

    # Auto-detect additional infra topics via keyword scan
    infra_tids = set(INFRA_TIDS_MANUAL)
    for tid_str, tlist in topic_terms.items():
        tid = int(tid_str)
        top15 = {t[0].lower() for t in tlist[:15]}
        if top15 & INFRA_KEYWORDS:
            infra_tids.add(tid)

    # Filter to topics that actually appear in sample
    infra_tids = infra_tids & set(assigned["topic"].unique())
    infra_tids_sorted = sorted(infra_tids, key=lambda t: -topic_totals.get(t, 0))

    p(f"Infrastructure-relevant topics: {len(infra_tids)}")
    p()

    # Header
    ev_short = [short(e) for e in event_order]
    header = f"{'Topic':>5s}  {'n':>5s}  {'Top terms':<35s}"
    for es in ev_short:
        header += f"  {es+' n':>10s}  {es+' %':>8s}"
    header += "  deviation"
    p(header)
    p("-" * len(header))

    for tid in infra_tids_sorted:
        n = topic_totals.get(tid, 0)
        terms_str = topic_label(tid, topic_terms, 3)
        row = f"{tid:>5d}  {n:>5,}  {terms_str:<35s}"
        for ev in event_order:
            ev_n = ct.loc[tid, ev] if tid in ct.index else 0
            ev_pct = ct_pct.loc[tid, ev] if tid in ct_pct.index else 0.0
            row += f"  {ev_n:>10,}  {ev_pct:>7.2f}%"
        flag_str = "; ".join(flags.get(tid, []))
        row += f"  {flag_str}"
        p(row)

    p()

    # ------------------------------------------------------------------
    # 3. Overall infrastructure discourse share
    # ------------------------------------------------------------------
    p("=" * 80)
    p("3. INFRASTRUCTURE DISCOURSE SHARE (HEADLINE NUMBERS)")
    p("=" * 80)
    p()

    infra_mask = assigned["topic"].isin(infra_tids)
    infra_total = infra_mask.sum()
    infra_pct = infra_total / total_assigned * 100

    p(f"Overall: {infra_total:,} / {total_assigned:,} assigned posts = "
      f"{infra_pct:.1f}% of typhoon-period discourse concerns infrastructure")
    p()

    p("Per event:")
    for ev in event_order:
        ev_mask = assigned["event_label"] == ev
        ev_infra = (ev_mask & infra_mask).sum()
        ev_total = ev_mask.sum()
        ev_pct = ev_infra / ev_total * 100 if ev_total > 0 else 0
        p(f"  {short(ev):12s}  {ev_infra:>5,} / {ev_total:>6,}  = {ev_pct:.1f}%")

    p()
    p("Breakdown by infrastructure sub-theme:")
    infra_sub = assigned[infra_mask].groupby("topic").size().sort_values(ascending=False)
    for tid in infra_sub.index:
        n = infra_sub[tid]
        pct_of_infra = n / infra_total * 100
        pct_of_all = n / total_assigned * 100
        terms_str = topic_label(tid, topic_terms, 4)
        p(f"  Topic {tid:>3d}  (n={n:>4,}, {pct_of_infra:>5.1f}% of infra, "
          f"{pct_of_all:.1f}% of all)  {terms_str}")

    p()

    # ------------------------------------------------------------------
    # 4. Top 10 topics by volume (non-infra, for context)
    # ------------------------------------------------------------------
    p("=" * 80)
    p("4. TOP 10 NON-INFRASTRUCTURE TOPICS (context)")
    p("=" * 80)
    p()
    p("What the corpus is mostly about when it's NOT about infrastructure:")
    p()

    non_infra = topic_totals[~topic_totals.index.isin(infra_tids)]
    top10 = non_infra.head(10)

    for rank, (tid, n) in enumerate(top10.items(), 1):
        terms_str = topic_label(tid, topic_terms, 6)
        pct = n / total_assigned * 100
        p(f"  {rank:>2d}. Topic {tid:>3d}  (n={n:>5,}, {pct:.1f}%)  {terms_str}")

    top10_total = top10.sum()
    p()
    p(f"These 10 topics account for {top10_total:,} / {total_assigned:,} posts "
      f"({top10_total/total_assigned*100:.1f}%)")
    p()

    # ------------------------------------------------------------------
    # Save report
    # ------------------------------------------------------------------
    REPORT_PATH.write_text(out.getvalue(), encoding="utf-8")
    print(f"\nReport saved to {REPORT_PATH}", flush=True)


if __name__ == "__main__":
    main()
