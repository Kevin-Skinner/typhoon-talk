# Scripts README

This document describes the scripts in this directory, their purposes, and how to run them.

## Script Inventory

| Script | Purpose | Prerequisites |
|--------|---------|---------------|
| 01_filter.py | Stream-filter a single .zst file for Philippine subreddits | zstandard |
| 02_full_run.py | Manifest-driven batch runner for the full filter pass | 01_filter.py, data/manifest.json |
| 03_preprocess.py | Load filtered JSONL into DuckDB with derived columns | duckdb, data/filtered/*.jsonl |
| 04_sanity_check.py | Keyword frequency sanity check for flood signal in corpus | duckdb, data/reddit.duckdb |
| 05_embed.py | Embed all posts with multilingual-e5-large, store in DuckDB | sentence-transformers, torch, CUDA GPU |
| 06_embedding_similarity_test.py | Cross-lingual embedding similarity diagnostic (stdout only) | sentence-transformers, torch |
| 07_topic_model.py | (Superseded) Single-script BERTopic attempt — OOMed on full-corpus assignment | bertopic, umap-learn, hdbscan |
| 07a_topic_fit.py | Phase 1: Fit UMAP+HDBSCAN+BERTopic on 150K sample, save centroids | bertopic, umap-learn, hdbscan, CUDA GPU |
| 07b_topic_assign.py | Phase 2: Assign all 1.55M posts to nearest centroid via cosine similarity | duckdb, numpy |
| 08_retrieval_probe.py | Retrieval sanity check: embed queries, retrieve nearest posts from corpus | sentence-transformers, duckdb |
| 09_corpus_clean.py | Filter structural noise (bots, deleted, short text, baselines) for topic re-run | duckdb, numpy, pandas |
| 09a_drop_ondoy.py | Drop Typhoon Ondoy (Ketsana) posts from cleaned corpus (only 8 rows) | pandas |
| 10a_topic_fit.py | Phase 1 (v2): Fit topic model on 150K sample from cleaned corpus with mean-centering + Tagalog stop words | bertopic, umap-learn, hdbscan, pyarrow |
| 10b_topic_assign.py | Phase 2 (v2): Assign all 885K cleaned posts to nearest centroid via cosine similarity | pyarrow, numpy, pandas |
| 10c_sample_prevalence.py | Prevalence analysis on verified HDBSCAN sample assignments (presentation-ready) | pandas, numpy |
| 10d_baseline_prevalence.py | Compare infrastructure topic prevalence between typhoon and baseline periods | duckdb, joblib, umap-learn, numpy, pandas |
| 11_summary_stats.py | Corpus descriptive statistics (users, posts, events, subreddits, cleaning) | duckdb |
| 12_build_gazetteer.py | Build unified Philippine gazetteer from PSGC + OpenStreetMap | osmium, pandas |
| 13_reconstruct_threads.py | Group submissions + comments into thread-level units by link_id | duckdb, pandas |
| 14_gazetteer_scan.py | Naive Aho-Corasick multi-pattern scan of threads against gazetteer | pyahocorasick, pandas |
| 15_filter_and_rescan.py | Filter noisy gazetteer (stopwords, short names, tiered barangay) and rescan | pyahocorasick, sklearn, pandas |
| 16_comment_filter.py | Per-comment signal filter (gazetteer hit OR flood keyword) to shrink LLM input | pyahocorasick, duckdb, pandas |
| 17_phase1_location_verify.py | Checkpointed LLM location verification via claude -p (Sonnet) | claude CLI, pandas |
| 18_phase2_flood_relevance.py | Checkpointed LLM flood-impact classification via claude -p (Sonnet) | claude CLI, pandas |
| 19_build_map.py | Interactive Folium map of flood-relevant infrastructure mentions with translation toggle. Reads versioned thread_text + translations when VERSION is set; output filename is suffixed with VERSION. | folium, duckdb, pandas |
| 20_rebuild_thread_text.py | Build versioned thread_text + translations with prominent per-post `===` / centered `LABEL · YYYY-MM-DD HH:MM PHT` / `===` delimiters. Writes only to versioned files (`data/infra_flood_threads_text_<DATE>.parquet`, `data/thread_translations_<DATE>.json`); never mutates the DB column or the canonical translations file. | duckdb, pandas |
| 21_thin_map_locations.py | Within-thread thinning of `map_locations.parquet`: drops province-level rows when finer-grained rows exist, collapses near-coincident points (~5 km, keeping POI > road > municipality > barangay), and applies manual contextual snaps (e.g., thread 102 'maharlika highway' → Bicol primary-road segment). Writes versioned output to `data/map_locations_<DATE>.parquet`; canonical file untouched. | pandas |
| 22_export_site_data.py | Export the privacy-filtered showcase bundle for the 106 flood threads to `data/site_export/<DATE>[_vN]/`. It drops posts deleted or removed at archive time and 2024 posts flagged in `_meta` as deleted later or removed, strips authors, masks `u/` mentions and flags edited posts. Outputs `threads.json`, `posts.json`, `locations.geojson`, `funnel.json` and `export_log.txt`. | duckdb, pandas, pyarrow |
| 23_build_map_layers.py | Build self-contained vector map layers into `data/flood_layers/<DATE>[_vN]/`: per-event maximum flood extent from CEMS GFM (2020, 2021, 2024), EMSR058 flooded area (2013), the observed-coverage footprint for each event (separates observed-dry from not-observed), and Natural Earth province outlines. Downloads are cached; about 166 MB of GFM tiles. | rasterio, shapely, pyproj, pyogrio |
| 24_translate_posts.py | Per-post English machine translation of the bundle's posts through the Google gtx endpoint, with detected source language. Resumable cache at `data/translations/posts_en.json`; 22 merges it in on the next export. | (stdlib only) |
| 25_build_site.py | Assemble `space/data/` from the latest bundle (22) and layers (23). Re-serializes JSON strictly (no NaN) and tags each map marker as flood / dry / unobserved against its event's flood and coverage layers, using a radius set by location granularity. Writes `manifest.json`. | shapely |
| 26_publish_space.py | Upload `space/` (code + generated data) to the HF Space; preflight refuses if an `author` field appears. A local script because CI can't rebuild data from the 21 GB local store. | huggingface_hub |
| 27_translate_posts_claude.py | Translate published posts into 8 Philippine languages (tl, ceb, hil, war, bik, ilo, pag, pam) with `claude -p --model sonnet`, in batches of about 5,000 source characters with 4 parallel calls. Writes the same `data/translations/posts_<code>.json` cache as 24, so 25 picks it up. Replaces 24 for non-English targets after Google rate-limited every request. | claude CLI |

## Execution Order

For a full pipeline run, execute scripts in this order:

1. `02_full_run.py` — batch-processes all manifest months via 01_filter.py
2. `03_preprocess.py` — loads filtered JSONL into data/reddit.duckdb
3. `04_sanity_check.py` — verifies flood signal exists in the corpus
4. `05_embed.py` — embeds all posts with multilingual-e5-large
5. `07a_topic_fit.py` — fits topic model on 150K sample, saves centroids + artifacts
6. `07b_topic_assign.py` — assigns all posts to topics via centroid similarity
7. `09_corpus_clean.py` — filters noise from corpus, exports clean parquet for topic re-run
8. `09a_drop_ondoy.py` — removes 8 Ondoy posts from cleaned corpus
9. `10a_topic_fit.py` — fits topic model v2 on 150K sample (mean-centered, Tagalog stops, min_cluster_size=100)
10. `10b_topic_assign.py` — assigns all 885K cleaned posts to v2 centroids
11. `10c_sample_prevalence.py` — prevalence analysis on verified sample assignments
12. `10d_baseline_prevalence.py` — baseline vs typhoon infrastructure discourse comparison
13. `12_build_gazetteer.py` — builds unified gazetteer from PSGC + OSM
14. `13_reconstruct_threads.py` — groups posts into threads by link_id
15. `14_gazetteer_scan.py` — naive gazetteer scan (diagnostic, superseded by 15)
16. `15_filter_and_rescan.py` — filtered gazetteer scan with stopwords + tiered barangay filter
17. `16_comment_filter.py` — per-comment signal filter to shrink LLM input
18. `17_phase1_location_verify.py` — LLM Phase 1: verify genuine location references
19. `18_phase2_flood_relevance.py` — LLM Phase 2: classify flood relevance per location
20. `19_build_map.py` — Interactive flood infrastructure map with translations
21. `20_rebuild_thread_text.py` — versioned thread text with per-post date-time delimiters
22. `21_thin_map_locations.py` — thin within-thread map markers (versioned output)
23. `22_export_site_data.py` — privacy-filtered showcase bundle for the HF Space
24. `23_build_map_layers.py` — flood extent, coverage and province layers (independent of 22)
25. `24_translate_posts.py` — per-post translations of the latest bundle; then rerun 22 to merge them
26. `25_build_site.py` — copy bundle + layers into `space/data/`, tag marker cases
27. `26_publish_space.py` — publish `space/` to the Hugging Face Space
(Optional, before 25: `27_translate_posts_claude.py` for the extra site languages)

## Script Details

### 01_filter.py

**Purpose**: Streaming decompression and subreddit filter for Reddit .zst archives. Filters for Tier 1 Philippine subreddits (Philippines, Cebu, davao, Iloilo, CagayanDeOro) and writes matched posts/comments to per-month JSONL files.

**Usage**:
```bash
# Single-file test mode
python Scripts/01_filter.py "/mnt/i/Reddit Data/reddit/comments/RC_2023-01.zst"

# Full directory run (all .zst files under input dir)
python Scripts/01_filter.py

# Custom paths
python Scripts/01_filter.py --input-dir /path/to/zst/files --output-dir data/filtered

# Clean existing output first
python Scripts/01_filter.py --clean "/mnt/i/Reddit Data/reddit/comments/RC_2023-01.zst"
```

**Inputs**:
- Directory of .zst-compressed JSONL files (default: `/mnt/i/Reddit Data/`)
- Supports both flat layout (`reddit/comments/RC_*.zst`) and monthly layout (`MM-YYYY/reddit/comments/RC_*.zst`)

**Outputs**:
- One JSONL file per source file month, written to `data/filtered/` (WSL-native)
- Format: `RC_YYYY-MM.jsonl` (comments) or `RS_YYYY-MM.jsonl` (submissions)

**Prerequisites**:
- `pip install zstandard`

**Notes**:
- Never decompresses full files to disk — streams chunk-by-chunk
- Malformed JSON lines are silently skipped
- Progress logged every 2M lines per file
- Imports TARGET_SUBS, DATA_ROOT, OUTPUT_DIR from config.py

### 02_full_run.py

**Purpose**: Reads `data/manifest.json` and batch-processes all target months through the streaming filter. Designed for long unattended runs via nohup.

**Usage**:
```bash
# Standard run (skips months whose output already exists)
nohup python Scripts/02_full_run.py > /dev/null 2>&1 &

# Clean run (delete existing output first)
nohup python Scripts/02_full_run.py --clean > /dev/null 2>&1 &

# Interactive (foreground)
python Scripts/02_full_run.py
```

**Inputs**:
- `data/manifest.json` — defines event labels and YYYY-MM month tags
- .zst files resolved from config.py DATA_ROOT via two directory layouts

**Outputs**:
- Per-month JSONL files in `data/filtered/`
- `data/filtered/run_log.txt` — persistent log with per-file and summary stats

**Prerequisites**:
- 01_filter.py
- data/manifest.json
- zstandard

**Notes**:
- Skips files whose output JSONL already exists unless --clean is passed
- Logs to both terminal and run_log.txt (safe for nohup)
- Per-file stats: start time, lines scanned, lines matched, match rate, elapsed
- Summary at end: total files, total matched, total time

### 03_preprocess.py

**Purpose**: Loads all filtered JSONL files into a single DuckDB database with a unified `posts` table. Preserves all original JSON fields and adds derived columns for analysis.

**Usage**:
```bash
python Scripts/03_preprocess.py
```

**Inputs**:
- `data/filtered/RC_*.jsonl` and `data/filtered/RS_*.jsonl`
- `data/manifest.json` (for event_label mapping)

**Outputs**:
- `data/reddit.duckdb` — single `posts` table with all data

**Derived columns**:
- `post_type`: 'comment' or 'submission' (from filename prefix)
- `created_at`: TIMESTAMP converted from `created_utc`
- `event_label`: matched from manifest.json by YYYY-MM tag
- `text`: unified text — `body` for comments, `title + ' ' + selftext` for submissions

**Prerequisites**:
- duckdb
- Completed filter run (data/filtered/ populated)

**Notes**:
- Drops and recreates the database on each run (clean build)
- Handles schema differences across files (columns added dynamically)
- Empty JSONL files are skipped
- Prints summary table by event and post type on completion

### 04_sanity_check.py

**Purpose**: Keyword frequency sanity check that confirms flood-related signal exists in the corpus. Counts posts containing English and Tagalog flood keywords, grouped by event_label and post_type.

**Usage**:
```bash
python Scripts/04_sanity_check.py
```

**Inputs**:
- `data/reddit.duckdb` — preprocessed posts table

**Outputs**:
- Terminal: two formatted tables (per-event hit rates, per-keyword pivot)
- `data/sanity_check.csv` — both views saved for reference

**Keywords checked**:
- English: flood, typhoon, storm, rain, evacuate, evacuation, stranded, landslide
- Tagalog: baha, bagyo, ulan, likas, nakulong, bagyos, pagbaha

**Prerequisites**:
- duckdb
- Completed preprocessing (data/reddit.duckdb exists)

**Notes**:
- Case-insensitive regex matching on the `text` column
- View 1: per event_label + post_type — keyword hits, total posts, hit rate %
- View 2: per keyword × event_label wide pivot table

### 05_embed.py

**Purpose**: Embeds all posts using `intfloat/multilingual-e5-large` (1024-dim) via sentence-transformers on CUDA, writing vectors back into the DuckDB posts table.

**Usage**:
```bash
# Foreground
python Scripts/05_embed.py

# Long unattended run
nohup python Scripts/05_embed.py > logs/embed.log 2>&1 &
```

**Inputs**:
- `data/reddit.duckdb` — posts table with `text` column

**Outputs**:
- `embedding` column (FLOAT[1024]) added to posts table in `data/reddit.duckdb`

**Prerequisites**:
- sentence-transformers, torch (with CUDA)
- NVIDIA GPU (validated at startup via nvidia-smi + torch.cuda.is_available)
- Completed preprocessing (data/reddit.duckdb exists)

**Notes**:
- Batch size 64, tuned for RTX 3080 12 GB
- Text prefixed with "passage: " per e5 model convention; truncated at 512 tokens by the model
- Embeddings are L2-normalized
- Checkpoints every 50k rows — safe to Ctrl-C and resume
- Rows with NULL/empty text get an embedding of the prefix alone
- Progress logging: rows completed, rate, ETA

### 06_embedding_similarity_test.py

**Purpose**: Cross-lingual embedding similarity diagnostic. Tests whether `intfloat/multilingual-e5-large` places English↔Tagalog translations closer together than unrelated word pairs. Prints all output to stdout — no artifacts saved.

**Usage**:
```bash
python Scripts/06_embedding_similarity_test.py
```

**Inputs**: None (word pairs are hardcoded in the script)

**Outputs**: Terminal only — grouped tables of cosine similarity and dot product for each pair, plus a summary with category averages and translation-vs-baseline gap.

**Test categories**:
- Flood terms: EN↔TL translations (single words + short phrases)
- Infrastructure terms: EN↔TL translations (single words + short phrases)
- Baselines: unrelated EN↔TL, EN↔EN, and TL↔TL pairs

**Prerequisites**:
- sentence-transformers, torch
- GPU optional (runs on CPU — only ~50 embeddings)

**Notes**:
- Uses same pipeline settings as 05_embed.py: "passage: " prefix, normalize_embeddings=True
- Not part of the main pipeline — standalone diagnostic for validating model choice

### 07_topic_model.py (Superseded)

**Purpose**: Original single-script BERTopic attempt. Fits UMAP+HDBSCAN on 150K stratified sample, then assigns all 1.55M posts to nearest centroid in the same process. **OOMed** because Python's glibc allocator does not return freed memory to the OS after UMAP fit (~12 GB RSS), leaving no headroom for the full-corpus assignment pass.

**Status**: Superseded by the 07a/07b split. Kept for reference.

### 07a_topic_fit.py

**Purpose**: Phase 1 of topic modeling. Draws a 150K stratified proportional sample from all events (excluding Ondoy), fits UMAP (n_components=5) on the sample embeddings, runs HDBSCAN (min_cluster_size=150, min_samples=15), fits BERTopic c-TF-IDF for topic terms, and computes L2-normalized topic centroids in the original 1024-dim embedding space. Saves all artifacts and exits so the OS reclaims memory before Phase 2.

**Usage**:
```bash
python Scripts/07a_topic_fit.py
```

**Inputs**:
- `data/reddit.duckdb` — posts table with `embedding` column

**Outputs** (all in `data/topic_model_phase1/`):
- `centroids.npy` — (n_topics, 1024) L2-normalized topic centroids
- `topic_labels.json` — ordered list of HDBSCAN topic IDs
- `topic_info.csv` — BERTopic topic info table (topic ID, count, name, representation, representative docs)
- `topic_terms.json` — `{topic_id: [[term, score], ...]}` for all topics
- `sample_assignments.parquet` — sample posts with topic assignments and event labels

**Prerequisites**:
- bertopic, umap-learn, hdbscan, sentence-transformers, torch (CUDA)
- Completed embedding run (05_embed.py)

**Notes**:
- UMAP fit peaks at ~12 GB RSS on the 150K sample — requires ≥14 GB available
- Excludes Ondoy (9 posts, too sparse for stratified sampling)
- Process-boundary design: exits after saving, so Phase 2 starts with clean memory

### 07b_topic_assign.py

**Purpose**: Phase 2 of topic modeling. Loads precomputed centroids from Phase 1, then assigns all ~1.55M posts to their nearest topic via cosine similarity (embeddings @ centroids.T, argmax). Processes one event at a time, sub-batched in chunks of 50K rows to stay under 10 GB RSS.

**Usage**:
```bash
python Scripts/07b_topic_assign.py
```

**Inputs**:
- `data/reddit.duckdb` — posts table with `embedding` column
- `data/topic_model_phase1/centroids.npy`, `topic_labels.json`, `topic_info.csv`, `topic_terms.json`

**Outputs**:
- `data/topic_model_phase1/full_assignments.parquet` — (event_label, topic) for all posts
- Console: top 30 topics by volume, infrastructure-flagged topics, prevalence table (% by event)

**Prerequisites**:
- duckdb, numpy, pandas
- Completed Phase 1 (07a_topic_fit.py)

**Notes**:
- Sub-batches embeddings in chunks of 50K rows via SQL LIMIT/OFFSET to avoid OOM from DuckDB FLOAT[1024] → Python tuple conversion
- RSS printed after every chunk for memory monitoring
- No noise class — every post gets assigned to the nearest centroid
- Infrastructure keywords checked against top-15 terms per topic to flag relevant topics
- Prevalence table shows topic distribution across events with short event labels

### 08_retrieval_probe.py

**Purpose**: Retrieval sanity check. Embeds natural-language queries with `"query: "` prefix (asymmetric retrieval per e5 convention), retrieves top-K nearest posts from the corpus embeddings (stored with `"passage: "` prefix) via dot product similarity. Confirms whether infrastructure/accessibility signal exists in the embeddings.

**Usage**:
```bash
python Scripts/08_retrieval_probe.py
```

**Inputs**:
- `data/reddit.duckdb` — posts table with `embedding` and `text` columns

**Outputs**:
- Console: per-query ranked results with similarity score, event label, 200-char text preview
- `data/retrieval_probe_v2.txt` — results section saved as shareable artifact

**Prerequisites**:
- sentence-transformers, torch, duckdb, numpy
- Completed embedding run (05_embed.py)

**Notes**:
- Filters to typhoon events only (baselines excluded via SQL WHERE clause)
- Chunks embeddings in 50K-row batches (same pattern as 07b) to stay within memory limits
- Uses min-heap to track global top-K per query efficiently across all chunks
- Model loaded only for query embedding (~7 queries), then freed before corpus scan
- Not part of the main pipeline — standalone diagnostic for validating signal before topic model rework

### 09_corpus_clean.py

**Purpose**: Filters structural noise from the Reddit corpus so topic modeling can surface meaningful themes. The first BERTopic run (07a/07b) produced 11 topics dominated by platform artifacts (AutoModerator, deleted/removed content, daily discussion boilerplate). This script produces a cleaned subset for re-running topic modeling.

**Filters applied (in order)**:
1. Drop baseline event windows (keep typhoon events only)
2. Drop bot/mod authors: AutoModerator, the_yaya, Philippines-ModTeam
3. Drop deleted/removed text (`[deleted]`, `[removed]`)
4. Drop very short posts (< 15 chars after whitespace strip)

**Usage**:
```bash
python Scripts/09_corpus_clean.py
```

**Inputs**:
- `data/reddit.duckdb` — posts table with `text`, `embedding`, `event_label`, `author` columns

**Outputs**:
- `data/corpus_clean.parquet` — cleaned subset (id, author, text, event_label, embedding)
- `data/corpus_clean_log.txt` — filtering report with per-filter counts and 10-post spot check

**Prerequisites**:
- duckdb, numpy, pandas
- Completed embedding run (05_embed.py)

**Notes**:
- Does NOT modify reddit.duckdb — reads in read-only mode, writes to separate files
- Chunked reads (50K rows) with gc.collect() per chunk — same memory-safe pattern as 07b
- Embeddings stored as list column in parquet for downstream topic modeling
- Includes event-label distribution of cleaned corpus in the log
- Assertion verifies row count matches filter arithmetic before export

### 11_summary_stats.py

**Purpose**: Generates descriptive summary statistics for the full corpus and cleaned corpus. Covers user activity, content type breakdown, event distributions, subreddit proportions, post length, and cleaning impact.

**Usage**:
```bash
python Scripts/11_summary_stats.py
```

**Inputs**:
- `data/reddit.duckdb` — full posts table
- `data/corpus_clean.parquet` — cleaned corpus (optional; section 7 skipped if missing)

**Outputs**:
- Console: formatted report with 7 sections
- `data/summary_stats.txt` — same report saved as text file

**Sections**:
1. Corpus overview (total posts, comments vs submissions)
2. Users & posting activity (unique users, mean/median/mode posts per user, frequency buckets)
3. Time frames & events (date ranges, post counts, proportions)
4. Comments vs submissions by event
5. Subreddit breakdown (posts, proportions, comment/submission split)
6. Post length (word count) by event (mean, median, min, max)
7. Pre- vs post-cleaning corpus size comparison

**Prerequisites**:
- duckdb
- Completed preprocessing (data/reddit.duckdb exists)
