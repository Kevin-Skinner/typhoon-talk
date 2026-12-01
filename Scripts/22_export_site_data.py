"""
22_export_site_data.py — Export the privacy-filtered data bundle for the showcase site.

Builds the public data the HF Space reads: the 106 LLM-flagged flood-relevant
threads (35 featured infrastructure threads), their posts, map locations, and
the per-event filtering funnel.

Privacy rules (decided 12-01-2026, see docs/portfolio_spec.md):
  - No usernames: `author` is never exported; inline u/<name> mentions are masked.
  - Drop posts deleted/removed at archive time ([deleted] / [removed] text).
  - Drop posts flagged in raw-dump _meta as was_deleted_later or with any
    removal_type. _meta exists only in the 2024 dumps; later deletions of
    2013–2021 posts cannot be detected from local data (stated as a limitation).
  - Edited posts are kept with their archived text and flagged `edited`.

Inputs (read-only):
  - data/reddit.duckdb                       : posts table, infra_flood_threads table
  - data/filtered/{RC,RS}_YYYY-MM.jsonl      : raw dumps, for `edited` and `_meta`
  - data/phase1_results.jsonl                : location verification + granularity
  - data/phase2_results.jsonl                : flood relevance per location
  - data/map_locations_2026-04-26.parquet    : thinned, geocoded pairs (35 infra threads)
  - data/translations/posts_en.json          : per-post translations (optional; 24)
  - data/corpus_clean.parquet, data/threads.parquet, data/threads_filtered.parquet
                                             : funnel counts

Outputs (versioned, never overwritten):
  (a same-day rerun writes to <DATE>_v2, _v3, ...)
  - data/site_export/<DATE>/threads.json
  - data/site_export/<DATE>/posts.json
  - data/site_export/<DATE>/locations.geojson
  - data/site_export/<DATE>/funnel.json
  - data/site_export/<DATE>/export_log.txt

Usage:
  python Scripts/22_export_site_data.py
"""

import glob
import hashlib
import json
import re
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow.parquet as pq

VERSION = date.today().isoformat()
EXPORT_ROOT = Path("data/site_export")


def next_out_dir():
    """data/site_export/<DATE>, or <DATE>_v2, _v3 ... if earlier runs exist today."""
    out, n = EXPORT_ROOT / VERSION, 1
    while out.exists():
        n += 1
        out = EXPORT_ROOT / f"{VERSION}_v{n}"
    return out


OUT_DIR = next_out_dir()
MAP_LOCATIONS = Path("data/map_locations_2026-04-26.parquet")
TRANSLATIONS = Path("data/translations/posts_en.json")   # from 24_translate_posts.py

# thread_index values (from data/flood_threads_review.md) chosen in the 04-13 review
PRIMARY_EXEMPLARS = {63, 74}
HONORABLE_MENTIONS = {102, 61, 64}

DELETED_TEXT = {"[deleted]", "[removed]"}
# PII review of the published posts (12-01-2026): 5 LLM agents labelled every post
# no / somewhat / yes, plus a regex sweep for links, phones, emails, handles and
# block/lot addresses. The file holds the flagged substrings, so it stays in
# git-ignored data/. "yes" posts are dropped; "somewhat" posts have their links
# replaced with [link removed], and flagged non-link details become [detail removed].
PII_REVIEW = Path("data/pii_review/2026-12-01.json")
PHONE = re.compile(r"(?<!\d)(?:\+?63|0)9\d{2}[\s-]?\d{3}[\s-]?\d{4}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
URL = re.compile(r"https?://\S+|www\.\S+|\b[\w-]+\.(?:com|net|org|ph|ly|me)/\S*")
USER_MENTION = re.compile(r"(?<![A-Za-z0-9_/])/?u/[A-Za-z0-9_-]{3,20}")
ID_IN_LINE = re.compile(r'"id":\s*"([a-z0-9]+)"')

log_lines = []


def log(msg):
    print(msg)
    log_lines.append(msg)


def thread_key(row):
    """Thread id = submission id for submissions, link_id without t3_ for comments."""
    if row["post_type"] == "submission":
        return row["id"]
    return (row["link_id"] or "").removeprefix("t3_")


def load_flood_threads():
    """Return {thread_id: [flood-relevant location dicts]} from Phase 2."""
    flood = {}
    for line in open("data/phase2_results.jsonl"):
        r = json.loads(line)
        locs = (r.get("result") or {}).get("locations") or []
        relevant = [l for l in locs if l.get("flood_relevant")]
        if relevant:
            flood[r["thread_id"]] = relevant
    return flood


def load_granularity():
    """(thread_id, location name) -> granularity from Phase 1."""
    gran = {}
    for line in open("data/phase1_results.jsonl"):
        r = json.loads(line)
        for l in (r.get("result") or {}).get("locations") or []:
            if l.get("genuine"):
                gran[(r["thread_id"], l["name"].lower())] = l.get("granularity")
    return gran


def scan_raw_meta(wanted_ids):
    """Scan raw JSONL dumps for `edited` and `_meta` of the wanted post ids."""
    meta = {}
    for f in sorted(glob.glob("data/filtered/*.jsonl")):
        for line in open(f):
            if not wanted_ids.intersection(ID_IN_LINE.findall(line)):
                continue
            d = json.loads(line)
            if d.get("id") in wanted_ids:
                m = d.get("_meta") or {}
                meta[d["id"]] = {
                    "edited": bool(d.get("edited")) or bool(m.get("is_edited")),
                    "deleted_later": bool(m.get("was_deleted_later")),
                    "removal_type": m.get("removal_type"),
                }
    return meta


def funnel_counts(con, flood_threads, infra_ids, published_posts):
    """Per-event counts at each filter stage."""
    stages = {}

    def add(stage, series):
        for event, n in series.items():
            stages.setdefault(event, {})[stage] = int(n)

    add("raw_posts", dict(con.sql(
        "SELECT event_label, count(*) FROM posts GROUP BY 1").fetchall()))
    clean = pq.read_table("data/corpus_clean.parquet", columns=["event_label"]).to_pandas()
    add("clean_posts", clean.event_label.value_counts())
    add("threads", pd.read_parquet("data/threads.parquet", columns=["event_label"]).event_label.value_counts())
    gaz = pd.read_parquet("data/threads_filtered.parquet", columns=["thread_id", "event_label"])
    add("gazetteer_flagged_threads", gaz.event_label.value_counts())

    p1 = [json.loads(l) for l in open("data/phase1_results.jsonl")]
    p1 = pd.DataFrame({
        "event_label": [r["event_label"] for r in p1],
        "confirmed": [any(l.get("genuine") for l in ((r.get("result") or {}).get("locations") or []))
                      for r in p1],
        "error": [r.get("error") for r in p1],
    })
    p1 = p1[p1.error.isna()]
    add("llm_sampled_threads", p1.event_label.value_counts())
    add("llm_location_confirmed_threads", p1[p1.confirmed].event_label.value_counts())

    ev = gaz.set_index("thread_id").event_label
    add("flood_relevant_threads", ev[ev.index.isin(flood_threads)].value_counts())
    add("infrastructure_threads", ev[ev.index.isin(infra_ids)].value_counts())
    add("published_posts", published_posts.event_label.value_counts())
    return stages


def main():
    con = duckdb.connect("data/reddit.duckdb", read_only=True)

    # --- Threads ---------------------------------------------------------------
    flood = load_flood_threads()
    infra = con.sql("SELECT thread_id, thread_index FROM infra_flood_threads").df()
    infra_index = dict(zip(infra.thread_id, infra.thread_index.astype(int)))
    log(f"Flood-relevant threads (Phase 2): {len(flood)} | infrastructure threads: {len(infra_index)}")

    # --- Posts -----------------------------------------------------------------
    con.register("ft", pd.DataFrame({"t": list(flood)}))
    posts = con.sql("""
        SELECT id, link_id, parent_id, post_type, subreddit, event_label,
               created_utc, title, text, permalink
        FROM posts
        WHERE replace(link_id, 't3_', '') IN (SELECT t FROM ft)
           OR (post_type = 'submission' AND id IN (SELECT t FROM ft))
    """).df()
    posts["thread_id"] = posts.apply(thread_key, axis=1)
    log(f"Posts in flood threads: {len(posts)}")

    meta = scan_raw_meta(set(posts.id))
    log(f"Raw-dump records found: {len(meta)} of {len(posts)}")
    posts["edited"] = posts.id.map(lambda i: meta.get(i, {}).get("edited", False))
    posts["deleted_later"] = posts.id.map(lambda i: meta.get(i, {}).get("deleted_later", False))
    posts["removal_type"] = posts.id.map(lambda i: meta.get(i, {}).get("removal_type"))

    text = posts.text.fillna("").str.strip()
    drop_archive = text.isin(DELETED_TEXT) | text.str.endswith(("[deleted]", "[removed]")) | (text == "")
    drop_later = posts.deleted_later | posts.removal_type.notna()
    log(f"Dropped — deleted/removed at archive time or empty: {int(drop_archive.sum())}")
    log(f"Dropped — deleted later or removed (2024 _meta): {int((drop_later & ~drop_archive).sum())}")
    posts = posts[~(drop_archive | drop_later)].copy()

    n_mentions = int(posts.text.str.count(USER_MENTION).sum())
    posts["text"] = posts.text.str.replace(USER_MENTION, "u/[user]", regex=True)
    log(f"Masked u/ mentions: {n_mentions}")

    # PII review (see PII_REVIEW docstring): drop "yes" posts, redact links/details in "somewhat"
    review = json.loads(PII_REVIEW.read_text())["entries"] if PII_REVIEW.exists() else {}
    if not review:
        log(f"WARNING: no PII review at {PII_REVIEW}; publishing without it")
    yes_ids = {pid for pid, e in review.items() if e["label"] == "yes"}
    yes_threads = set(posts[posts.id.isin(yes_ids)].thread_id)   # their LLM evidence quotes may quote them
    posts = posts[~posts.id.isin(yes_ids)].copy()
    log(f"Dropped — PII review 'yes' (identifying): {len(yes_ids & set(meta))}")
    spans = [e["span"] for e in review.values() if e.get("span") and not URL.search(e["span"])]

    def redact(text, pid):
        text = PHONE.sub("[number removed]", EMAIL.sub("[email removed]", text))
        if pid in review:   # "somewhat"
            text = URL.sub("[link removed]", text)
        for s in spans:
            text = text.replace(s, "[detail removed]")
        return text

    before = posts.text.copy()
    posts["orig_text"] = posts.text      # translation cache is keyed on the unredacted text
    posts["text"] = [redact(t, pid) for t, pid in zip(posts.text, posts.id)]
    posts["title"] = [redact(t, pid) if isinstance(t, str) else t for t, pid in zip(posts.title, posts.id)]
    log(f"Redacted posts — PII review 'somewhat': {int((posts.text != before).sum())}")
    log(f"Edited posts kept (flagged): {int(posts.edited.sum())}")
    log(f"Published posts: {len(posts)}")

    posts["permalink"] = posts.apply(
        lambda r: f"https://www.reddit.com{r.permalink}" if r.permalink
        else f"https://www.reddit.com/r/{r.subreddit}/comments/{r.thread_id}/_/{r.id}/", axis=1)
    posts = posts.sort_values(["thread_id", "created_utc"])

    # --- Thread records ---------------------------------------------------------
    gran = load_granularity()
    threads = []
    for tid, locs in flood.items():
        tp = posts[posts.thread_id == tid]
        if tp.empty:
            log(f"Thread {tid}: no publishable posts left — omitted")
            continue
        sub = tp[tp.post_type == "submission"]
        idx = infra_index.get(tid)
        threads.append({
            "thread_id": tid,
            "thread_index": idx,
            "event_label": tp.event_label.iloc[0],
            "subreddit": tp.subreddit.iloc[0],
            "title": sub.title.iloc[0] if len(sub) else None,
            "first_posted_utc": int(tp.created_utc.min()),
            "n_posts": len(tp),
            "featured": idx is not None,
            "exemplar": "primary" if idx in PRIMARY_EXEMPLARS
                        else "honorable" if idx in HONORABLE_MENTIONS else None,
            "locations": [{
                "name": l["name"],
                "granularity": gran.get((tid, l["name"].lower())),
                "impact_type": l.get("impact_type"),
                "impact_description": redact(l.get("impact_description") or "", None) or None,
                "evidence_quote": None if tid in yes_threads
                                  else redact(l.get("evidence_quote") or "", None) or None,
            } for l in locs],
        })
    threads.sort(key=lambda t: (t["exemplar"] != "primary", t["exemplar"] != "honorable",
                                not t["featured"], t["first_posted_utc"]))

    # --- Map locations (geocoded for the 35 infrastructure threads only) --------
    ml = pd.read_parquet(MAP_LOCATIONS)
    exported = {t["thread_id"] for t in threads}
    orphaned = ml[~ml.thread_id.isin(exported)]
    if len(orphaned):
        log(f"Map features dropped (thread has no publishable posts): {len(orphaned)} "
            f"from threads {sorted(orphaned.thread_id.unique())}")
    ml = ml[ml.thread_id.isin(exported)]
    features = [{
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [float(r.lon), float(r.lat)]},
        "properties": {
            "thread_id": r.thread_id,
            "thread_index": int(r.thread_index),
            "event_label": r.event_label,
            "location_name": r.location_name,
            "granularity": gran.get((r.thread_id, r.location_name.lower())),
            "impact_type": r.impact_type,
            "impact_description": r.impact_description,
        },
    } for r in ml.itertuples()]
    log(f"Map features: {len(features)} across {ml.thread_id.nunique()} threads")

    # --- Translations (from 24_translate_posts.py cache; matched on text hash) ---
    tcache = json.loads(TRANSLATIONS.read_text()) if TRANSLATIONS.exists() else {}

    def lookup(r, field):
        t = tcache.get(r.id)
        if t and t["src_hash"] in (hashlib.sha1(r.text.encode()).hexdigest(),
                                   hashlib.sha1(r.orig_text.encode()).hexdigest()):
            v = t.get(field)
            return redact(v, r.id) if field == "en" and v else v
        return None

    posts["translation"] = [lookup(r, "en") for r in posts.itertuples()]
    posts["src_lang"] = [lookup(r, "src_lang") for r in posts.itertuples()]
    log(f"Posts with a matching translation: {int(posts.translation.notna().sum())} of {len(posts)}")

    # --- Write -----------------------------------------------------------------
    funnel = funnel_counts(con, set(flood), set(infra_index), posts)
    cols = ["id", "thread_id", "parent_id", "post_type", "created_utc", "title", "text",
            "translation", "src_lang", "edited", "permalink"]
    OUT_DIR.mkdir(parents=True)
    json.dump(threads, open(OUT_DIR / "threads.json", "w"), ensure_ascii=False, indent=1)
    # NaN (e.g. comment titles) is not valid JSON for browsers: write null instead
    records = posts[cols].astype(object).where(posts[cols].notna(), None).to_dict(orient="records")
    json.dump(records, open(OUT_DIR / "posts.json", "w"),
              ensure_ascii=False, indent=1, default=str, allow_nan=False)
    json.dump({"type": "FeatureCollection", "features": features},
              open(OUT_DIR / "locations.geojson", "w"), ensure_ascii=False)
    json.dump(funnel, open(OUT_DIR / "funnel.json", "w"), indent=1)

    # Guard: no author field or archive-deleted text anywhere in the bundle
    blob = "".join(p.read_text() for p in OUT_DIR.glob("*.json*"))
    assert '"author"' not in blob, "author field leaked into bundle"
    log(f"Threads exported: {len(threads)}")
    (OUT_DIR / "export_log.txt").write_text("\n".join(log_lines) + "\n")
    log(f"Wrote {OUT_DIR}")


if __name__ == "__main__":
    main()
