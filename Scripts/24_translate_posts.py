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
  - data/translations/posts_<target>.json  (cache; en is merged into posts.json by 22,
                                            other targets are copied to the site by 25)

Targets: en (default), plus the Philippine languages offered on the site:
tl (Tagalog), ceb (Cebuano), hil (Hiligaynon), war (Waray), bik (Bikol),
ilo (Ilocano), pag (Pangasinan), pam (Kapampangan). A post whose detected source
language already equals the target is stored as {"same": true}, so no call is made.

Rate limits: after ~3,100 calls on 12-01-2026 the endpoint returned HTTP 429.
On 429 the script backs off for up to 15 minutes and keeps going instead of failing.

Usage:
  python Scripts/24_translate_posts.py                 # English, latest bundle
  python Scripts/24_translate_posts.py --target tl --sleep 1.0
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

GTX = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl={tl}&dt=t&q="

CACHE_DIR = Path("data/translations")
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


def gtx(text, tl="en"):
    """Return (translation, detected_source_lang) for one chunk."""
    req = urllib.request.Request(GTX.format(tl=tl) + urllib.parse.quote(text), headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=60))
    return "".join(seg[0] for seg in r[0] if seg[0]), r[2]


def translate(text, tl="en"):
    """Translate a post chunk by chunk; returns (translation, source language of first chunk)."""
    out, lang = [], None
    for c in chunks(text):
        wait = 30
        for attempt in range(12):
            try:
                tr, l = gtx(c, tl)
                out.append(tr)
                lang = lang or l
                break
            except Exception as e:  # network / rate limit (HTTP 429)
                if attempt == 11:
                    raise
                print(f"    {type(e).__name__}: {e} — retrying in {wait}s", flush=True)
                time.sleep(wait)
                wait = min(wait * 2, 900)
        time.sleep(SLEEP_S)
    return "".join(o if o.endswith(("\n", " ")) else o + " " for o in out).strip(), lang


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", type=Path, default=None)
    ap.add_argument("--target", default="en")
    ap.add_argument("--sleep", type=float, default=SLEEP_S)
    args = ap.parse_args()
    globals()["SLEEP_S"] = args.sleep
    CACHE = CACHE_DIR / f"posts_{args.target}.json"
    # Detected source languages come from the English pass
    en_cache = json.loads((CACHE_DIR / "posts_en.json").read_text()) if args.target != "en" else {}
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
        src = en_cache.get(p["id"], {}).get("src_lang")
        if args.target != "en" and src == args.target:
            cache[p["id"]] = {"src_hash": h, "same": True}
        else:
            tr, lang = translate(p["text"], args.target)
            cache[p["id"]] = ({"src_hash": h, "en": tr, "src_lang": lang} if args.target == "en"
                              else {"src_hash": h, "text": tr})
        if i % SAVE_EVERY == 0 or i == len(todo):
            CACHE.write_text(json.dumps(cache, ensure_ascii=False))
            rate = i / (time.time() - t0)
            print(f"  {i}/{len(todo)}  ({rate:.1f} posts/s)", flush=True)

    if args.target == "en":
        langs = {}
        for p in posts:
            l = cache[p["id"]]["src_lang"]
            langs[l] = langs.get(l, 0) + 1
        print(f"Done. Detected source languages: {dict(sorted(langs.items(), key=lambda kv: -kv[1]))}")
    else:
        print(f"Done: {args.target}, {sum(1 for p in posts if cache[p['id']].get('same'))} already in that language")


if __name__ == "__main__":
    main()
