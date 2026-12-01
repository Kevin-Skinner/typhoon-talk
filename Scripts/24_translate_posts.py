"""
24_translate_posts.py — Per-post English machine translation for the showcase bundle.

Why per post: the 04-13 translations (data/thread_translations*.json) were made per
thread in merged chunks, so they don't line up with individual posts (27 of 35
threads misaligned). The site shows each post next to its own translation.

Method: Google Translate's public `translate_a/single?client=gtx` endpoint, source auto,
target en. This is the same engine as the original deep-translator translations. As of
12-01-2026, deep-translator's endpoint (translate.google.com/m) redirects to a block page,
while gtx still works. gtx is unofficial and may break; it also returns the detected
source language, which is stored per post.
Posts longer than CHUNK_CHARS are split on paragraph or sentence breaks.

Resumable cache: data/translations/posts_en.json maps post id -> {"src_hash", "en", "src_lang"}.
A post is re-translated only if its text hash changes. The cache is append-only in spirit:
existing entries are never deleted, only added or replaced when the source text changed.

Inputs:
  - data/site_export/<bundle>/posts.json   (latest bundle by default)
Outputs:
  - data/translations/posts_en.json        (cache, merged into the next export by 22)

Usage:
  python Scripts/24_translate_posts.py                 # latest bundle
  python Scripts/24_translate_posts.py --bundle data/site_export/2026-12-01_v2
"""

import argparse
import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

GTX = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=en&dt=t&q="

CACHE = Path("data/translations/posts_en.json")
CHUNK_CHARS = 1800     # GET query string; keep URL-encoded length well under ~16 KB
SLEEP_S = 0.3          # be polite to the free endpoint
SAVE_EVERY = 25


def latest_bundle():
    return sorted(Path("data/site_export").iterdir(), key=lambda p: p.stat().st_mtime)[-1]


def chunks(text):
    """Split text into <= CHUNK_CHARS pieces on paragraph, then sentence, boundaries."""
    if len(text) <= CHUNK_CHARS:
        return [text]
    parts, cur = [], ""
    for piece in re.split(r"(\n\s*\n|(?<=[.!?])\s+)", text):
        if len(cur) + len(piece) > CHUNK_CHARS and cur:
            parts.append(cur)
            cur = ""
        while len(piece) > CHUNK_CHARS:          # a single giant run with no breaks
            parts.append(piece[:CHUNK_CHARS])
            piece = piece[CHUNK_CHARS:]
        cur += piece
    if cur.strip():
        parts.append(cur)
    return parts


def gtx(text):
    """Return (english, detected_source_lang) for one chunk."""
    req = urllib.request.Request(GTX + urllib.parse.quote(text), headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=60))
    return "".join(seg[0] for seg in r[0] if seg[0]), r[2]


def translate(text):
    """Translate a post chunk by chunk; returns (english, source language of first chunk)."""
    out, lang = [], None
    for c in chunks(text):
        for attempt in range(4):
            try:
                en, l = gtx(c)
                out.append(en)
                lang = lang or l
                break
            except Exception as e:  # network / rate limit
                if attempt == 3:
                    raise
                time.sleep(5 * (attempt + 1))
        time.sleep(SLEEP_S)
    return "".join(o if o.endswith(("\n", " ")) else o + " " for o in out).strip(), lang


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", type=Path, default=None)
    args = ap.parse_args()
    bundle = args.bundle or latest_bundle()
    posts = json.loads((bundle / "posts.json").read_text())

    CACHE.parent.mkdir(parents=True, exist_ok=True)
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}

    todo = []
    for p in posts:
        h = hashlib.sha1(p["text"].encode()).hexdigest()
        if cache.get(p["id"], {}).get("src_hash") != h:
            todo.append((p, h))
    print(f"Bundle {bundle}: {len(posts)} posts, {len(todo)} to translate", flush=True)

    t0 = time.time()
    for i, (p, h) in enumerate(todo, 1):
        en, lang = translate(p["text"])
        cache[p["id"]] = {"src_hash": h, "en": en, "src_lang": lang}
        if i % SAVE_EVERY == 0 or i == len(todo):
            CACHE.write_text(json.dumps(cache, ensure_ascii=False))
            rate = i / (time.time() - t0)
            print(f"  {i}/{len(todo)}  ({rate:.1f} posts/s)", flush=True)

    langs = {}
    for p in posts:
        l = cache[p["id"]]["src_lang"]
        langs[l] = langs.get(l, 0) + 1
    print(f"Done. Detected source languages: {dict(sorted(langs.items(), key=lambda kv: -kv[1]))}")


if __name__ == "__main__":
    main()
