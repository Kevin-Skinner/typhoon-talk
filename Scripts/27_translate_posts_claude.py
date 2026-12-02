"""
27_translate_posts_claude.py — Translate published posts into Philippine languages with Claude.

Why: the Google gtx endpoint used by 24 returned HTTP 429 for every request after
the English pass (12-01-2026) and never recovered. Claude also handles code-switched
Tagalog/Bisaya/English better. English stays from 24 (posts_en.json); this script
fills the other site languages.

Method: `claude -p --model sonnet` with a JSON schema (same pattern as 17/18). Posts
are batched up to BATCH_CHARS of source text per call, with WORKERS calls in parallel.
Placeholders ([link removed], u/[user], ...) and place names are kept as-is.

Cache (same format as 24, so 25_build_site.py picks it up unchanged):
  data/translations/posts_<code>.json  post id -> {"src_hash", "text"} or {"src_hash", "same": true}
Resumable: a post is skipped if its source-text hash is already cached.

Inputs:
  - data/site_export/<bundle>/posts.json  (latest bundle by default)
  - data/translations/posts_en.json       (detected source language per post, from 24)

Usage:
  python Scripts/27_translate_posts_claude.py --langs tl --limit 2      # smoke test: 2 batches
  python Scripts/27_translate_posts_claude.py                           # all 8 languages
  python Scripts/27_translate_posts_claude.py --langs tl ceb --workers 4
"""

import argparse
import hashlib
import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

MODEL = "sonnet"
CACHE_DIR = Path("data/translations")
BATCH_CHARS = 5000
TIMEOUT_S = 600
LANGUAGES = {"tl": "Tagalog (Filipino)", "ceb": "Cebuano (Bisaya)", "hil": "Hiligaynon (Ilonggo)",
             "war": "Waray", "bik": "Bikol (Central Bikol)", "ilo": "Ilocano",
             "pag": "Pangasinan", "pam": "Kapampangan"}

SCHEMA = {"type": "object", "required": ["items"], "properties": {"items": {"type": "array", "items": {
    "type": "object", "required": ["id", "text"],
    "properties": {"id": {"type": "string"}, "text": {"type": "string"}}}}}}

PROMPT = """Translate each Reddit post below into {lang}. These are posts from Philippine subreddits written during typhoons, often mixing English, Tagalog, Bisaya and other languages.

Rules:
- Translate the full meaning faithfully and naturally, in the register of the original (casual stays casual). Do not summarize, soften, or add commentary.
- Keep line breaks and paragraph structure.
- Keep these exactly as written: placeholders in square brackets such as [link removed], [detail removed], [number removed], [email removed], and u/[user]; URLs; place names, road and building names; names of organizations and public figures.
- If part of a post is already in {lang}, keep that part as is.
- Return every id exactly once.

Posts (JSON):
{posts}
"""

lock = threading.Lock()


def latest_bundle():
    return sorted((p for p in Path("data/site_export").iterdir() if p.is_dir()),
                  key=lambda p: p.stat().st_mtime)[-1]


def sha(text):
    return hashlib.sha1(text.encode()).hexdigest()


def batches(posts):
    cur, size = [], 0
    for p in posts:
        n = len(p["text"])
        if cur and size + n > BATCH_CHARS:
            yield cur
            cur, size = [], 0
        cur.append(p)
        size += n
    if cur:
        yield cur


def call_claude(prompt):
    cmd = ["claude", "-p", "--model", MODEL, "--output-format", "json", "--json-schema", json.dumps(SCHEMA)]
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"exit {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
    env = json.loads(r.stdout)
    if env.get("is_error") or env.get("structured_output") is None:
        raise RuntimeError(f"bad response: {str(env.get('result'))[:300]}")
    return env["structured_output"]["items"]


def translate_batch(batch, code):
    prompt = PROMPT.format(lang=LANGUAGES[code],
                           posts=json.dumps([{"id": p["id"], "text": p["text"]} for p in batch], ensure_ascii=False))
    for attempt in range(3):
        try:
            items = call_claude(prompt)
            return {i["id"]: i["text"] for i in items}
        except Exception as e:
            print(f"    {code} batch of {len(batch)}: {e} (attempt {attempt + 1})", flush=True)
            time.sleep(10 * (attempt + 1))
    return {}


def run_language(code, posts, src_lang, workers, limit):
    path = CACHE_DIR / f"posts_{code}.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    todo = []
    for p in posts:
        h = sha(p["text"])
        if cache.get(p["id"], {}).get("src_hash") == h:
            continue
        if src_lang.get(p["id"]) == code:
            cache[p["id"]] = {"src_hash": h, "same": True}
        else:
            todo.append(p)
    jobs = list(batches(todo))[: limit or None]
    print(f"{code}: {len(todo)} posts to translate in {len(jobs)} batches", flush=True)

    done, t0 = 0, time.time()
    with ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(translate_batch, b, code): b for b in jobs}
        for f in as_completed(futs):
            b, out = futs[f], f.result()
            with lock:
                for p in b:
                    if p["id"] in out and out[p["id"]].strip():
                        cache[p["id"]] = {"src_hash": sha(p["text"]), "text": out[p["id"]]}
                path.write_text(json.dumps(cache, ensure_ascii=False))
                done += 1
                missing = sum(1 for p in b if p["id"] not in out)
                print(f"  {code} {done}/{len(jobs)} batches ({(time.time() - t0) / 60:.1f} min)"
                      + (f", {missing} ids missing (rerun to retry)" if missing else ""), flush=True)
    complete = sum(1 for p in posts if cache.get(p["id"], {}).get("src_hash") == sha(p["text"]))
    print(f"{code}: {complete}/{len(posts)} posts cached", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", type=Path)
    ap.add_argument("--langs", nargs="+", default=list(LANGUAGES))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="max batches per language (smoke test)")
    args = ap.parse_args()
    bundle = args.bundle or latest_bundle()
    posts = json.loads((bundle / "posts.json").read_text())
    src_lang = {pid: e.get("src_lang") for pid, e in json.loads((CACHE_DIR / "posts_en.json").read_text()).items()}
    print(f"bundle {bundle}: {len(posts)} posts", flush=True)
    for code in args.langs:
        run_language(code, posts, src_lang, args.workers, args.limit)


if __name__ == "__main__":
    main()
