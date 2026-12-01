"""
Phase 2: Flood relevance classification.

Takes the genuine-location output from Phase 1 (Scripts/17) and asks
Sonnet, for each confirmed Philippine location in a thread, whether the
thread describes flood conditions or impacts at that specific place.

Reads:
  data/phase1_results.jsonl       — Phase 1 output (latest non-error record wins)
  data/threads_filtered.parquet   — thread text

Writes:
  data/phase2_results.jsonl       — append-only, one row per thread processed
  data/phase2_progress.log        — human-readable progress log

Same checkpointing/resume pattern as Phase 1: rerun the same command after
a session limit hits and it picks up where it left off. Errors are
intentionally NOT marked done so they retry on resume.

Usage:
  python Scripts/18_phase2_flood_relevance.py             # default 4 workers
  python Scripts/18_phase2_flood_relevance.py --limit 5   # smoke test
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

PHASE1_PATH = Path("data/phase1_results.jsonl")
THREADS_PATH = Path("data/threads_filtered.parquet")

RESULTS_PATH = Path("data/phase2_results.jsonl")
LOG_PATH = Path("data/phase2_progress.log")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

MODEL = "sonnet"
MAX_THREAD_CHARS = 15_000
SUBPROCESS_TIMEOUT = 300
MAX_CONSECUTIVE_ERRORS = 8

JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "locations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "flood_relevant": {"type": "boolean"},
                    "impact_type": {"type": ["string", "null"]},
                    "impact_description": {"type": ["string", "null"]},
                    "evidence_quote": {"type": ["string", "null"]},
                },
                "required": ["name", "flood_relevant"],
            },
        }
    },
    "required": ["locations"],
}

INSTRUCTIONS = """You are analyzing a Reddit thread from a Philippine subreddit during a typhoon event. A previous step has already verified that the thread contains genuine references to the Philippine locations listed below. Your job now is to determine, for each confirmed location, whether the thread describes flood conditions or storm impacts AT THAT SPECIFIC LOCATION.

A location is FLOOD-RELEVANT if the thread describes any of the following AT or about that place:
  - flooded, submerged, underwater, inundated, washed out
  - roads, bridges, or transit at the location being impassable, closed, cut off, or damaged due to flooding
  - people there being stranded, trapped, isolated, evacuated, or rescued
  - property, homes, or infrastructure damaged by the storm
  - power, water, communications, or supplies cut off due to the storm
  - relief operations, donations, or help being requested or sent there
  - casualties, injuries, or loss of life from flooding/storm
  - any direct description of the storm's effects on the location

A location is NOT flood-relevant if the thread mentions it but discusses other topics (food, politics, dating, jobs, entertainment, biographical asides, etc.) without describing storm/flood impacts there. Mark flood_relevant=false in that case — even if the thread mentions floods elsewhere, the location must be tied to the flood discussion.

Be conservative: if the thread is ambiguous about whether the location itself was affected, prefer flood_relevant=false. If multiple locations are mentioned but the flood discussion clearly refers to only some of them, mark only those as relevant.

For each confirmed location, output:
  - name: the location name exactly as given (lowercase)
  - flood_relevant: true or false
  - impact_type: if flood_relevant, ONE of: "submerged", "impassable", "damaged_infrastructure", "evacuated", "stranded", "isolated", "power_loss", "water_loss", "communications_loss", "casualties", "relief_needed", "other". null if not flood_relevant.
  - impact_description: if flood_relevant, one short sentence describing what happened at the location. null if not.
  - evidence_quote: if flood_relevant, a short quote from the thread (≤200 chars) that supports the classification. null if not.

Output one entry per confirmed location. Do not omit any.
"""

# ---------------------------------------------------------------------------
# State helpers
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
    """Same pattern as Phase 1: error records do NOT count as done."""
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
# Phase 1 input
# ---------------------------------------------------------------------------

def load_phase1_genuine():
    """
    Build {thread_id: [(name, granularity), ...]} from phase1_results.jsonl.
    For each thread, keep only the LATEST successful record (later records
    win over earlier ones in case of retries) and only the locations marked
    genuine=true.
    """
    latest = {}  # thread_id -> result dict
    with open(PHASE1_PATH) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("error") or not rec.get("result"):
                continue
            latest[rec["thread_id"]] = rec  # later overwrites earlier

    out = {}
    for tid, rec in latest.items():
        locs = rec["result"].get("locations", [])
        genuine = [
            (loc["name"], loc.get("granularity"))
            for loc in locs
            if loc.get("genuine") is True
        ]
        if genuine:
            out[tid] = genuine
    return out


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

def build_prompt(confirmed_locations, thread_text):
    loc_lines = []
    for name, gran in confirmed_locations:
        gran_str = f" (type: {gran})" if gran else ""
        loc_lines.append(f"  - {name}{gran_str}")
    loc_block = "\n".join(loc_lines)

    truncated = False
    if len(thread_text) > MAX_THREAD_CHARS:
        thread_text = thread_text[:MAX_THREAD_CHARS] + "\n\n[... thread truncated for length]"
        truncated = True

    prompt = (
        f"{INSTRUCTIONS}\n"
        f"--- CONFIRMED LOCATIONS ---\n{loc_block}\n\n"
        f"--- THREAD CONTENT ---\n{thread_text}\n"
    )
    return prompt, truncated


# ---------------------------------------------------------------------------
# Subprocess call (identical to Phase 1)
# ---------------------------------------------------------------------------

def call_claude(prompt):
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
    except subprocess.TimeoutExpired:
        return None, None, f"timeout after {SUBPROCESS_TIMEOUT}s"

    if result.returncode != 0:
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

def process_thread(row, confirmed):
    thread_id = row["thread_id"]
    prompt, truncated = build_prompt(confirmed, row["thread_text"])
    t0 = time.time()
    structured, envelope, error = call_claude(prompt)
    elapsed = time.time() - t0

    record = {
        "thread_id": thread_id,
        "event_label": row["event_label"],
        "subreddit": row["subreddit"],
        "n_confirmed": len(confirmed),
        "truncated": truncated,
        "elapsed_s": round(elapsed, 2),
    }
    if error:
        record["error"] = error
        record["result"] = None
    else:
        record["error"] = None
        record["result"] = structured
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
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=None, help="stop after N threads (smoke test)")
    ap.add_argument("--progress-every", type=int, default=25)
    args = ap.parse_args()

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)

    log("=" * 60)
    log("PHASE 2: FLOOD RELEVANCE CLASSIFICATION")
    log("=" * 60)
    log(f"Workers: {args.workers}  Model: {MODEL}  Limit: {args.limit}")

    log("Loading Phase 1 genuine locations...")
    phase1 = load_phase1_genuine()
    log(f"Threads with at least one genuine location: {len(phase1):,}")

    log("Loading thread text...")
    threads = pd.read_parquet(THREADS_PATH)
    text_lookup = threads.set_index("thread_id")[["thread_text", "event_label", "subreddit"]]

    done = load_done_ids()
    log(f"Previously processed: {len(done):,}")

    pending_ids = [tid for tid in phase1 if tid not in done]
    if args.limit:
        pending_ids = pending_ids[: args.limit]
    total = len(pending_ids)
    log(f"Pending this run:     {total:,}")

    if total == 0:
        log("Nothing to do. Exiting.")
        return

    rows = []
    for tid in pending_ids:
        if tid not in text_lookup.index:
            log(f"WARN: thread {tid} not in threads_filtered (skipping)")
            continue
        meta = text_lookup.loc[tid]
        rows.append({
            "thread_id": tid,
            "thread_text": meta["thread_text"],
            "event_label": meta["event_label"],
            "subreddit": meta["subreddit"],
        })

    _stats["start_time"] = time.time()
    _stats["consecutive_errors"] = 0

    log(f"Starting {args.workers} workers...")
    stop_flag = threading.Event()

    def job(row_dict):
        if stop_flag.is_set():
            return None
        confirmed = phase1[row_dict["thread_id"]]
        return process_thread(row_dict, confirmed)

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
