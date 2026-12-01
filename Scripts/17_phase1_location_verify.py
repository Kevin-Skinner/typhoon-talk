"""
Phase 1: Location verification via `claude -p` subagent calls.

For each thread in data/threads_filtered.parquet, ask Sonnet to evaluate
whether each candidate gazetteer hit is a GENUINE reference to the named
Philippine place (not a common-word collision, biographical aside, person
name, etc.). Output is appended to a JSONL file, one row per thread.

Design:
  - Idempotent resume: on startup, read phase1_results.jsonl and skip
    any thread_id already present. Safe to kill/restart at any moment —
    at most one thread's work is lost.
  - Parallel workers: ThreadPoolExecutor with configurable concurrency.
    Each worker shells out to `claude -p --model sonnet --output-format json
    --json-schema ...` and parses the structured_output field.
  - File writes serialized via threading.Lock with flush() after each
    record — crash-safe.
  - Long threads truncated to MAX_THREAD_CHARS to keep per-call latency
    bounded. The 'truncated' flag is set on the output so truncated
    threads can be revisited later if needed.

Inputs:
  data/threads_filtered.parquet         — compacted threads for LLM
  data/gazetteer_hits_filtered.parquet  — candidate names per thread
  data/Gazetteer/gazetteer_filtered.parquet — type lookup

Outputs:
  data/phase1_results.jsonl             — append-only result log
  data/phase1_progress.log              — human-readable progress log

Usage:
  python Scripts/17_phase1_location_verify.py            # default 4 workers
  python Scripts/17_phase1_location_verify.py --workers 6
  python Scripts/17_phase1_location_verify.py --limit 10 # smoke test
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

THREADS_PATH = Path("data/threads_filtered.parquet")
HITS_PATH = Path("data/gazetteer_hits_filtered.parquet")
GAZETTEER_PATH = Path("data/Gazetteer/gazetteer_filtered.parquet")

RESULTS_PATH = Path("data/phase1_results.jsonl")
LOG_PATH = Path("data/phase1_progress.log")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

MODEL = "sonnet"
MAX_THREAD_CHARS = 15_000     # truncate thread_text beyond this
MAX_CANDIDATES = 40           # cap distinct candidates per thread
SUBPROCESS_TIMEOUT = 300      # seconds
MAX_CONSECUTIVE_ERRORS = 8    # stop the run if this many errors in a row

# JSON schema enforced by `claude --json-schema`
JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "locations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "genuine": {"type": "boolean"},
                    "granularity": {"type": ["string", "null"]},
                    "reason": {"type": "string"},
                },
                "required": ["name", "genuine", "reason"],
            },
        }
    },
    "required": ["locations"],
}

# The instruction block is identical across calls, so it benefits from
# prompt caching on the server side. Keep it stable between runs.
INSTRUCTIONS = """You are analyzing a Reddit thread from a Philippine subreddit during a typhoon event. A gazetteer scan flagged potential Philippine location or infrastructure mentions. Your job is to decide, for each candidate, whether the thread contains a GENUINE reference to that specific Philippine place.

A GENUINE reference means the post is discussing the place itself — its current state, an event happening there, its inhabitants, commentary directed to or from people there, or any substantive engagement with that specific place.

Mark as NOT genuine (genuine=false) when:
- the word is a common Tagalog/English word that happens to collide with a place name ("college" the noun vs College the LRT station; "tulong" meaning help vs the barangay)
- it's a person's name ("Marcos" the president, not the place; "Rizal" the national hero in a history reference)
- it's a biographical/institutional aside without engagement ("I grew up in Davao", "the Manila office emailed me")
- it refers to a same-named place elsewhere (e.g. "San Jose, California")
- it's a drive-by mention with no content about the place

Mark as genuine (genuine=true) when the thread says anything substantive about the named Philippine place, even if it doesn't mention flooding (flood relevance is a separate check handled downstream).

For each candidate, report:
  - name: the candidate string exactly as given (lowercase)
  - genuine: true or false
  - granularity: if genuine, one of "city", "municipality", "barangay", "province", "region", "bridge", "hospital", "school", "station", "road", "island", "neighborhood", "other". null if not genuine.
  - reason: one short sentence explaining your decision. If genuine, note briefly what the thread says about the place.

Return one entry per distinct candidate. Do not omit any candidate.
"""

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

_file_lock = threading.Lock()
_stats = {
    "processed": 0,
    "errors": 0,
    "consecutive_errors": 0,
    "start_time": None,
}


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with _file_lock:
        with open(LOG_PATH, "a") as f:
            f.write(line + "\n")


def load_done_ids():
    """
    Return the set of thread_ids that have a successful result on disk.
    Error records are intentionally NOT counted as done, so they can be
    retried on the next run. Downstream analysis should dedupe by
    thread_id and keep the latest non-error record.
    """
    if not RESULTS_PATH.exists():
        return set()
    done = set()
    error_ids = set()
    bad_lines = 0
    with open(RESULTS_PATH) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                tid = rec.get("thread_id")
                if tid is None:
                    continue
                if rec.get("error"):
                    error_ids.add(tid)
                else:
                    done.add(tid)
                    # A later successful record supersedes an earlier error
                    error_ids.discard(tid)
            except json.JSONDecodeError:
                bad_lines += 1
    if bad_lines:
        log(f"WARNING: {bad_lines} malformed lines in {RESULTS_PATH}")
    if error_ids:
        log(f"NOTE: {len(error_ids)} error records will be retried")
    return done


def append_result(record):
    line = json.dumps(record, ensure_ascii=False)
    with _file_lock:
        with open(RESULTS_PATH, "a") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

def build_prompt(candidates_with_types, thread_text):
    """Build the user prompt text sent to claude."""
    cand_lines = []
    for name, typ in candidates_with_types:
        typ_str = typ.replace("osm_", "").replace("psgc_", "")
        cand_lines.append(f"  - {name} (type hint: {typ_str})")
    cand_block = "\n".join(cand_lines) if cand_lines else "  (none)"

    truncated = False
    if len(thread_text) > MAX_THREAD_CHARS:
        thread_text = thread_text[:MAX_THREAD_CHARS] + "\n\n[... thread truncated for length]"
        truncated = True

    prompt = (
        f"{INSTRUCTIONS}\n"
        f"--- CANDIDATE LOCATIONS ---\n{cand_block}\n\n"
        f"--- THREAD CONTENT ---\n{thread_text}\n"
    )
    return prompt, truncated


# ---------------------------------------------------------------------------
# Subprocess call
# ---------------------------------------------------------------------------

def call_claude(prompt):
    """
    Invoke `claude -p` as a subprocess. Returns (structured_output_dict,
    raw_envelope, error_or_none).

    Raises RuntimeError on hard failures (auth, schema) so the caller
    can decide whether to retry or abort.
    """
    schema_json = json.dumps(JSON_SCHEMA)
    cmd = [
        "claude",
        "-p",
        "--model", MODEL,
        "--output-format", "json",
        "--json-schema", schema_json,
        prompt,
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT,
        )
    except subprocess.TimeoutExpired as e:
        return None, None, f"timeout after {SUBPROCESS_TIMEOUT}s"

    if result.returncode != 0:
        # Try to parse the error envelope for richer info
        stderr = (result.stderr or "").strip()[:500]
        stdout = (result.stdout or "").strip()[:500]
        return None, None, f"exit {result.returncode}: {stderr or stdout}"

    raw = result.stdout.strip()
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, raw[:500], f"envelope parse error: {e}"

    if envelope.get("is_error"):
        return None, envelope, f"claude is_error: {envelope.get('result', '')[:300]}"

    structured = envelope.get("structured_output")
    if structured is None:
        return None, envelope, "no structured_output in envelope"

    return structured, envelope, None


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------

def process_thread(row, candidates_with_types):
    """Process a single thread; return the record to append."""
    thread_id = row["thread_id"]
    prompt, truncated = build_prompt(candidates_with_types, row["thread_text"])
    t0 = time.time()
    structured, envelope, error = call_claude(prompt)
    elapsed = time.time() - t0

    record = {
        "thread_id": thread_id,
        "event_label": row["event_label"],
        "subreddit": row["subreddit"],
        "n_candidates": len(candidates_with_types),
        "truncated": truncated,
        "elapsed_s": round(elapsed, 2),
    }
    if error:
        record["error"] = error
        record["result"] = None
    else:
        record["error"] = None
        record["result"] = structured
        # Also pull usage stats if available for monitoring
        if isinstance(envelope, dict):
            usage = envelope.get("usage", {})
            record["input_tokens"] = usage.get("input_tokens")
            record["output_tokens"] = usage.get("output_tokens")
            record["cache_read"] = usage.get("cache_read_input_tokens")
    return record


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4, help="parallel claude calls")
    ap.add_argument("--limit", type=int, default=None, help="stop after N threads (smoke test)")
    ap.add_argument("--progress-every", type=int, default=25)
    ap.add_argument(
        "--sample-file",
        type=str,
        default=None,
        help="path to a file with one thread_id per line; restricts processing to this set",
    )
    args = ap.parse_args()

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)

    log("=" * 60)
    log("PHASE 1: LOCATION VERIFICATION")
    log("=" * 60)
    log(f"Workers: {args.workers}  Model: {MODEL}  Limit: {args.limit}")

    # --- Load ---
    log("Loading threads and hits...")
    threads = pd.read_parquet(THREADS_PATH)
    hits = pd.read_parquet(HITS_PATH)
    gz = pd.read_parquet(GAZETTEER_PATH)

    # Build per-thread candidate list (name, rep_type)
    # representative_type is already in hits_filtered
    hits_grouped = (
        hits.groupby("thread_id")
        .apply(lambda g: list(zip(
            g["matched_name"].tolist(),
            g["representative_type"].fillna("other").tolist(),
        )))
        .to_dict()
    )

    # --- Resume ---
    done = load_done_ids()
    log(f"Previously processed: {len(done):,}")

    pending_df = threads[~threads["thread_id"].isin(done)].reset_index(drop=True)

    # Optionally restrict to a specific sample set
    if args.sample_file:
        with open(args.sample_file) as f:
            sample_ids = {line.strip() for line in f if line.strip()}
        log(f"Sample file loaded: {len(sample_ids):,} thread_ids")
        before = len(pending_df)
        pending_df = pending_df[pending_df["thread_id"].isin(sample_ids)].reset_index(drop=True)
        log(f"Restricted pending: {before:,} -> {len(pending_df):,}")

    if args.limit:
        pending_df = pending_df.head(args.limit)
    total = len(pending_df)
    log(f"Pending this run:     {total:,}")

    if total == 0:
        log("Nothing to do. Exiting.")
        return

    # Drop threads that somehow have no candidates (shouldn't happen,
    # but be defensive).
    has_candidates = pending_df["thread_id"].isin(hits_grouped)
    dropped_no_cand = (~has_candidates).sum()
    if dropped_no_cand:
        log(f"Skipping {dropped_no_cand} threads with no candidates")
    pending_df = pending_df[has_candidates].reset_index(drop=True)
    total = len(pending_df)

    _stats["start_time"] = time.time()
    _stats["consecutive_errors"] = 0

    # --- Dispatch workers ---
    log(f"Starting {args.workers} workers...")
    stop_flag = threading.Event()

    def job(row_dict):
        if stop_flag.is_set():
            return None
        cands = hits_grouped.get(row_dict["thread_id"], [])
        # Dedupe by name, cap
        seen = set()
        deduped = []
        for n, t in cands:
            if n not in seen:
                seen.add(n)
                deduped.append((n, t))
            if len(deduped) >= MAX_CANDIDATES:
                break
        return process_thread(row_dict, deduped)

    # Convert to list of dicts for simple passing
    rows = pending_df.to_dict(orient="records")

    last_progress_t = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(job, r): r["thread_id"] for r in rows}
        for fut in as_completed(futures):
            if stop_flag.is_set():
                break
            try:
                record = fut.result()
            except Exception as e:
                log(f"WORKER EXCEPTION: {e}")
                _stats["errors"] += 1
                _stats["consecutive_errors"] += 1
                continue
            if record is None:
                continue

            append_result(record)

            if record.get("error"):
                _stats["errors"] += 1
                _stats["consecutive_errors"] += 1
                log(f"  ERROR  tid={record['thread_id']}  {record['error']}")
                if _stats["consecutive_errors"] >= MAX_CONSECUTIVE_ERRORS:
                    log(f"STOPPING: {MAX_CONSECUTIVE_ERRORS} consecutive errors — "
                        f"likely auth/rate-limit issue. Resume later with same command.")
                    stop_flag.set()
                    break
            else:
                _stats["consecutive_errors"] = 0

            _stats["processed"] += 1
            if _stats["processed"] % args.progress_every == 0:
                elapsed = time.time() - _stats["start_time"]
                rate = _stats["processed"] / elapsed
                remaining = total - _stats["processed"]
                eta_min = (remaining / rate / 60) if rate > 0 else float("inf")
                log(f"  [{_stats['processed']:,}/{total:,}] "
                    f"rate={rate:.2f}/s "
                    f"errors={_stats['errors']} "
                    f"ETA={eta_min:.1f}min")

    elapsed = time.time() - _stats["start_time"]
    log(f"Run complete: processed={_stats['processed']} errors={_stats['errors']} "
        f"elapsed={elapsed/60:.1f}min")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Interrupted by user. Safe to resume with the same command.")
        sys.exit(130)
