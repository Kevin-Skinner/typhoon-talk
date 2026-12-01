# Project Log

## Document Conventions

This log follows reverse chronological order by day (newest entries at top). Within each day, time entries are chronological. Human-entered text appears in plain format; AI-generated updates appear in **bold** under a separator section.

### Formatting Reference
- Day entries: `### MM-DD-YYYY`
- Time entries: `#### HH:MM` (24-hour format)
- AI section separator: `-----` followed by `##### AI Log Updates`

---

### 12-01-2026

-----
##### AI Log Updates

#### 12:52

**Started converting the project into a portfolio showcase: a GitHub repo linking to a static Hugging Face Space, with a HF Dataset holding the published data. The full plan is in docs/portfolio_spec.md.**
**Scope decisions (user):**
**- Show the 106 flood-relevant threads, with the 35 infrastructure threads featured, as curated text plus a map overlay. Live embedding search was dropped, so no model runs at runtime.**
**- No comparison with the teammates' physical flood model. Instead, overlay existing licensed flood or impact layers per event and point out three cases: agreement, affected-but-silent, and posts-without-mapped-impact.**
**- Deleted content is filtered using local data only; Reddit is not re-queried. Filters: `[deleted]`/`[removed]` text at archive time (248 of 3,408 posts in the 106 threads), plus `_meta.was_deleted_later`/`removal_type` (2024 dumps only: 12 deleted later, 28 with a removal type). Later deletions for 2013–2021 posts can't be checked; this will be stated as a limitation, with a removal-request contact.**
**- Edited posts: show the archived text, flagged where the `edited`/`_meta.is_edited` fields mark an edit.**
**Findings:**
**- CARTO basemap tiles now return an "API KEY REQUIRED" placeholder with or without a Referer (verified by fetching a tile), so the existing maps render with no basemap. The new map will use vector admin boundaries with no tile layer, so it stays self-contained. Bulk-downloading OSM or CARTO tiles was ruled out because it violates their tile usage policies.**
**- The `_meta` deletion/edit fields exist only in the raw data/filtered JSONL. They were never loaded into DuckDB.**
**- data/flood_discourse_map.html is the 04-26 versioned map. The entry below calls it flood_map_2026-04-26.html; it was renamed by hand after generation.**
**Repo setup:**
**- git init (branch main, no commits).**
**- .gitignore now ignores all of data/ except summary_stats.txt and the phase-2 topic_labels/terms. topic_info.csv is excluded because it contains representative post text. Also ignored: .claude/settings.local.json, Zone.Identifier files and *.pid.**
**- requirements.txt is pinned to the venv versions and now includes bertopic, umap-learn, hdbscan, scikit-learn, joblib, osmium, pyahocorasick and openpyxl, which were missing.**
**- config.py: DATA_ROOT reads the REDDIT_DATA_ROOT environment variable, falling back to /mnt/i/Reddit Data/.**
_Session: 5299c31f-650e-464b-bb56-6573c11c0dce_

#### Afternoon

**Initial git commit made. Fixed the stale project paths in .claude/settings.local.json; the file is now git-ignored.**

**Created Scripts/22_export_site_data.py, which writes the privacy-filtered showcase bundle to data/site_export/<DATE>[_vN]/.**
**- Inputs: the 106 Phase 2 flood threads and their 3,408 posts. Edit and deletion flags come from the raw data/filtered JSONL, joined by Reddit ID.**
**- Dropped 255 posts that were deleted, removed or empty at archive time, plus 28 posts from 2024 flagged as deleted later or removed.**
**- Masked 8 u/ mentions. Kept 130 edited posts, with a flag.**
**- Result: 3,125 published posts in 102 threads. Four threads had no publishable posts left (jt5yv4, jt6vax, rkmg1b, rktm6y). One of them, jt6vax, was an infrastructure thread, so 34 featured threads and 81 of the 82 map markers remain.**
**- Map locations exist only for the infrastructure threads. The other 68 flood threads are not geocoded: data/map_locations.parquet was built ad hoc on 04-13, with no script.**
**- funnel.json gives per-event counts at each stage. Kristine example: 538K raw → 12,643 gazetteer threads → 1,292 sampled → 929 location-confirmed → 19 flood-relevant → 9 infrastructure threads.**
**Failure noted: the first run (data/site_export/2026-12-01) left 1 orphaned map feature for jt6vax. Fixed by filtering features to exported threads. Same-day reruns now write to _v2, _v3, … instead of refusing; the corrected bundle is 2026-12-01_v2, and the first directory is kept, unused.**

**Flood-layer research (detailed in docs/portfolio_spec.md):**
**- Recommended: CEMS Global Flood Monitoring (GFM) as the consistent layer for 2020, 2021 and 2024.**
**- Yolanda 2013 has no satellite flood extent covering Tacloban or Samar. EMSR058 covers only the Western Visayas, and the Global Flood Database has no Haiyan event. Fallback: a DROMIC choropleth (CC BY).**
**- UNOSAT layers are CC BY-SA, which forces share-alike on any derived layer we publish.**
_Session: 5299c31f-650e-464b-bb56-6573c11c0dce_

#### Late afternoon

**Defaults applied (user said "continue"): (1) the 68 non-infrastructure flood threads are listed in the thread browser but not mapped; (2) flood layers use only CEMS sources (GFM, EMSR058). UNOSAT is skipped to avoid CC BY-SA share-alike.**

**Created Scripts/23_build_map_layers.py. Output: data/flood_layers/2026-12-01_v2/, about 2 MB in total.**
**- GFM ensemble flood extent, unioned over each event window as a maximum extent: 205 tiles (166 MB cached), max-pooled from 20 m to 100 m, polygonized, specks under 0.05 km2 dropped, simplified to about 90 m.**
**- Yolanda: EMSR058 AOI01 flooded-area polygons.**
**- Province outlines: Natural Earth admin-1 (public domain), replacing tiles.**
**- Added observed-coverage footprints per event: GFM non-nodata at 1 km, EMSR058 area of interest. Why: the first preview showed Tacloban/Samar Yolanda posts sitting outside any flood observation. Without coverage, "not observed" reads as "not flooded", which would corrupt the three-case framing. GFM nodata includes its exclusion mask (urban, steep terrain), so "not observed" also covers places the sensor can't judge.**
**- Failure noted: run 1 died on an IndentationError before writing output. Run 2 (data/flood_layers/2026-12-01) had no coverage layers and is superseded by _v2.**

**Preliminary marker-vs-layer check. Markers are buffered 5 km, or 25 km for province-level locations; the buffer choice is a judgment call and is not final.**
**- All 81 markers: 20 have flood nearby, 34 were observed with no flood, 27 were not observed.**
**- Yolanda: 10 / 14 / 13. Rolly/Ulysses: 8 / 11 / 3. Odette: 0 / 6 / 0. Kristine: 2 / 3 / 11.**
**- Interpretation caveat: SAR misses urban and short-lived flooding, and Odette was mainly a wind event. "Observed, no flood" is therefore weaker evidence than it looks.**

**Created Scripts/24_translate_posts.py for per-post translation.**
**Failure noted: deep-translator's endpoint (translate.google.com/m) now returns 302 to a block page (TooManyRequests on the first call). Switched to the translate.googleapis.com gtx endpoint, which works and also returns the detected source language. It is unofficial and may break.**
**At about 1 post/s, the 3,125 posts take roughly 50 minutes. Scripts/22 now merges translations into posts.json by matching text hash.**

**Site build and UI (Scripts/25, space/):**
**- Static Leaflet site with map, thread browser and method views; verified in headless Chromium with zero external requests.**
**- Added toggleable case filters, a "Prominent examples" button and per-post/per-thread translation menus. The extra languages load lazily from data/translations/<code>.json.**
**- Bugs fixed: (1) posts.json contained NaN, which browsers reject; 22 now writes null and 25 re-serializes strictly. (2) 100 m flood patches were invisible at national zoom; they now get a constant-pixel outline. (3) A replace step recursed wireExemplars into itself.**
**- Deployment changed from a GitHub Action to a local script (26), because CI can't rebuild data from the 21 GB local store. 26 now uses cached `hf auth login` credentials instead of a token in env/commands.**

**Translation: English done for all posts (detected sources: en 1568, tl 1162, ceb 209, hil 41, war 39, bik 32, ilo 17, …). Google then returned HTTP 429 for every request. 24 now takes --target for 8 Philippine languages and backs off up to 15 min on 429; the chain is running in the background. A failed wait loop is noted: `pgrep -f` matched its own command line and never exited.**

**PII review of all 3,125 published posts. User decision: remove "yes" posts, redact "somewhat".**
**- Method: 5 Sonnet agents labelled each post no/somewhat/yes, then a regex sweep for links, phones, emails, handles and block/lot addresses.**
**- Agent totals: no 3,069, somewhat 38, yes 18. Three agents admitted reading only the start of long posts; the regex sweep caught a phone number and a private Twitter handle they missed. Final counts: 20 yes, 41 somewhat.**
**- Yes content: rescue requests with names, addresses and phones; a donation post with bank details; Tacloban block/lot addresses; a named missing teenager; personal emails and handles; Drive photos of missing family.**
**- 22 now drops yes posts, replaces links with [link removed] and flagged details with [detail removed] in somewhat posts, masks phones and emails everywhere, and drops LLM evidence quotes from threads that contained a yes post. The quotes were found still carrying a removed post's phone numbers.**
**- The review file holds the flagged substrings, so it stays in git-ignored data/pii_review/.**
**- Result: bundle 2026-12-01_v6 has 3,105 posts in 101 threads and 80 map markers; verified zero phones, emails, yes IDs or flagged spans. The privacy section on the site states the removals.**
**- License: MIT for code. Reddit text and Copernicus layers are excluded and attributed.**

**Installed into .venv: rasterio, shapely, pyproj, pyogrio. Noted that the .venv/bin entry points (pip etc.) still have shebangs pointing to the pre-move path, so use `.venv/bin/python -m pip`. Recreating the venv would fix it.**
_Session: 5299c31f-650e-464b-bb56-6573c11c0dce_

### 04-26-2026

-----
##### AI Log Updates

**Created Scripts/20_rebuild_thread_text.py — versioned thread_text rebuild with date-time delimiters.**
**Why: 13_reconstruct_threads.py concatenated posts with a plain '---' separator and dropped per-post timestamps during STRING_AGG. Map popups and review surfaces benefit from clearer post boundaries with explicit times. New format is a 3-line block: `===…===` / centered `SUBMISSION · YYYY-MM-DD HH:MM PHT` (or COMMENT for subsequent posts) / `===…===`. Manila local time (PHT, UTC+8) chosen since these are PH events and Filipino discussions.**
**Versioned-output policy: writes only to new files (`data/infra_flood_threads_text_<DATE>.parquet`, `data/thread_translations_<DATE>.json`) — never mutates the canonical DuckDB `infra_flood_threads.thread_text` column or `data/thread_translations.json`. Prevents loss of prior good outputs and lets us A/B compare against the original map.**
**Translation alignment: the translator's chunk count almost never matches the post count (it merges short adjacent posts during chunking for API efficiency). 8 of 35 threads have aligned chunks and get full per-post delimiters; the remaining 27 get a single thread-level SUBMISSION header prepended and the body left as-is.**
**Failure noted: first attempt of this script overwrote the canonical translations JSON and the DB column in place. Restored the originals (translations from .bak.json; DB column by re-aggregating from the `posts` table with the legacy '\n\n---\n\n' format) before redoing to versioned files.**

**Modified Scripts/19_build_map.py — version-aware artifact selection and monospace thread display.**
**Added a `VERSION` constant at the top: when set, reads thread_text from `data/infra_flood_threads_text_<VERSION>.parquet` and translations from `data/thread_translations_<VERSION>.json`, and writes output to `data/flood_map_<VERSION>.html`. When `VERSION=None`, reverts to the original behavior. Output write refuses to overwrite an existing versioned file.**
**Switched the thread-content `<div>`s to a monospace stack (`ui-monospace, SF Mono, Menlo, Consolas, monospace`) so the centered date-time line in the new delimiter aligns visually. Section headings ("Original" / "English Translation") kept in system-ui sans for contrast.**
**Generated `data/flood_map_2026-04-26.html` (12 MB) as the new versioned map. Original `data/flood_map.html` left untouched on disk.**

**Created Scripts/21_thin_map_locations.py — within-thread thinning of map_locations to render distinct, meaningful markers per thread.**
**Why: the canonical join produced redundant near-coincident markers (e.g., thread 102 had panaytayan + amomokpok + ragay all stacked within a few km, plus a province-level Camarines Sur centroid, plus a wrong-region Maharlika Highway point in Calabarzon). Stacked markers clutter the slide and a single thread's narrative — "trapped here, highway closed there" — gets lost. Centroid-per-thread was considered and rejected: the thesis is that infrastructure accessibility is a *relational* property between places, so collapsing to a single dot destroys the corridor-failure pattern the broader paper's network model is designed to surface.**
**Rules: (A) drop province-level rows in any thread that has finer-grained rows. (B) collapse near-coincident rows within a thread (< 5 km), keeping POI > road > municipality/city > barangay/neighborhood > province (priority favours the more recognizable place at slide scale). Granularity comes from Phase 1 LLM output. (C) manual contextual snaps for known-bad geocodes — currently just thread 102 'maharlika highway' → Bicol primary-road segment (13.141, 123.712), since the default joiner picked an OSM bridge in Calabarzon that's 700 km from the thread's actual Sipocot/Ragay context.**
**Threshold note: started at 3 km, bumped to 5 km after thread 102's amomokpok-vs-ragay pair landed at 3.9 km. Barangay/parent-municipality pairs scatter beyond a strict 3 km but should still collapse.**
**Output: data/map_locations_2026-04-26.parquet — 82 pairs across 35 threads (down from 126/35), mean 2.34 markers/thread. Thread 102 now renders as the intended 3 markers: Maharlika Highway (Bicol), Ragay (people trapped), Sipocot (highway bottleneck).**

**Modified Scripts/19_build_map.py — added hover-fade-others behavior on thread markers.**
**Each CircleMarker and primary-example star DivIcon is tagged with `class_name="thread-marker thread-N"` (Folium converts to Leaflet's `className` path option, which lands on the SVG path / icon div). On `mouseover` of any thread marker, every marker not belonging to the same thread fades to CSS opacity 0.5 (≈50% reduction); restored on `mouseout`. Uses document-level event delegation so the handlers survive Leaflet's pan/zoom redraws of SVG paths. Also reads thinned map_locations from the versioned parquet when VERSION is set.**
**Regenerated data/flood_map_2026-04-26.html (6.5 MB; smaller because thinned from 126 → 82 markers). Verified className tags rendered into the HTML and the hover script is present.**

**Literature scan to position the project.**
**Project framing: a multilingual, gazetteer-grounded, LLM-mediated study of Philippine Reddit discourse across four typhoons (Yolanda 2013, Rolly/Ulysses 2020, Odette 2021, Kristine 2024) testing whether infrastructure accessibility is an organically salient concern in flood discourse — or only an analyst frame. Funnel: 1.55M posts → 35 verified infrastructure-impact threads on an interactive map.**

**Closest related work: Hameed et al., "Extracting Disaster Impacts and Impact Related Locations in Social Media Posts Using Large Language Models" (arXiv 2511.21753, 2025). Same two-stage formulation as this pipeline's Phase 1/Phase 2 LLM split — separate *mentioned* locations from *impacted* locations, then extract typed impact + evidence. Their DILC dataset covers 19 events / 11 countries from Twitter; reports F1 0.69 (impact) / 0.74 (impacted location) after fine-tuning. Differs from this project on every other axis: Twitter not Reddit, English-leaning not Tagalog/Bisaya/Cebuano code-switched, no Philippine focus, no thread reconstruction, no infrastructure-accessibility thesis, no qualitative exemplar selection. Useful as the methodological anchor to cite when describing the impact/impacted-location distinction.**

**Other neighbors worth noting: TAGGS (de Bruijn et al. 2017) for group-context toponym disambiguation; Eilander et al. 2019 (Nature Scientific Data) as the canonical Twitter→flood-event-database paper; Takahashi/Tandoc 2015 as the canonical Philippines-Twitter-during-Haiyan paper (descriptive, no geoparsing); "Network-based analysis of critical resource accessibility during floods" (Frontiers in Water 2023) as the closest *substantive* match on the infrastructure-accessibility construct, but quantitative/network-based rather than discursive.**

**Identified gap: the combination of Reddit thread structure + multilingual Tagalog code-switching + multi-typhoon longitudinal frame + infrastructure-accessibility-as-dependent-construct does not appear to be occupied. Closest single papers each lack 3 of the 4. Suggested positioning for write-up: "a Reddit-and-Tagalog complement to the Twitter-and-English LLM-impact-extraction line," with the qualitative infrastructure thesis as the substantive contribution.**

### 04-13-2026

-----
##### AI Log Updates

**Goal: manually verify the 106 LLM-flagged flood-relevant threads, build an interactive map, and add English translations.**

**Created data/flood_threads_review.md — all 106 flood-relevant threads exported to a single numbered markdown file for manual review**
**Threads sorted by event then subreddit, each numbered 1–106 with LLM-flagged location metadata and full thread text in code blocks.**

**Manual review of all 106 threads to identify specific infrastructure/POI flood impacts**
**Criteria: thread must mention a specific named infrastructure item (road, bridge, hospital, school, airport, evacuation center, etc.) AND describe flooding impacts at that location. City/province-level mentions without named infrastructure rejected.**
**Review performed by three parallel agents covering threads 1–36, 37–72, and 73–106.**
**Result: 35 of 106 threads describe flood impacts at specific named infrastructure/POIs. Breakdown by event: Yolanda 8, Odette 4, Kristine 10, Rolly/Ulysses 13.**

**Created infra_flood_threads table in data/reddit.duckdb — 35 rows with thread_index, thread_id, event_label, subreddit, first_posted_date, first_posted_utc, thread_text**
**thread_index corresponds to the numbered index in flood_threads_review.md for cross-reference.**

**Identified primary exemplar threads for the infrastructure accessibility thesis:**
**Thread 63 (1fugu0b, Kristine, r/davao) — "Acacia/Roxas stranded people": first-person accounts of being stranded by flooding, named roads (Acacia/Roxas, Coastal Road, UM Matina) impassable, community outrage at public transit failures, direct demand for infrastructure plans. Infrastructure accessibility is the explicit subject of discourse.**
**Thread 74 (joc5vx, Rolly/Ulysses, r/Philippines) — Catanduanes first-person account: church roof destroyed, public high school flooded to ceiling of 1st floor, power poles down across barangay, no water supply for ~3 months, extended power outage. Cascading infrastructure isolation.**
**These two bookend the spectrum: Thread 63 shows recurring urban accessibility crisis (hours-scale stranding), Thread 74 shows catastrophic infrastructure collapse (months-scale isolation).**
**Honorable mentions: Thread 102 (Maharlika Highway impassable blocking rescue vehicles), Thread 61 (JICA flood control master plan policy discourse), Thread 64 (personal stranding accounts complementing Thread 63).**

**Created data/map_locations.parquet — geocoded location-impact pairs for mapping**
**Joined 129 location-thread pairs from phase2_results.jsonl to gazetteer coordinates. Disambiguation by type priority (province > city > municipality > barangay). 126 of 129 pairs geocoded (3 missing: region-level labels without point geometry). 82 unique coordinate points.**

**Created Scripts/19_build_map.py — interactive Folium map generator**
**Output: data/flood_map.html — self-contained HTML map of the Philippines with:**
**- CartoDB Positron basemap centered on Philippines (zoom level 6)**
**- 126 CircleMarkers colored by typhoon event (red=Yolanda, blue=Odette, green=Kristine, orange=Rolly/Ulysses)**
**- Layer control (top right) with checkboxes to toggle each event on/off**
**- "Primary Examples" toggle showing gold star markers on the 5 exemplar threads**
**- Click popup per marker: thread number, event badge, subreddit, date, flood impact summary, expandable thread content**
**- Translation toggle checkbox inside popup: "Show English translation (side-by-side)" switches to two-column view with original text (grey) and English translation (blue-tinted), popup auto-widens**
**- Hover tooltips with thread number and location names**
**- Fixed legend (bottom left) with event color key and star marker explanation**
**- Fixed title overlay (top left) with summary stats**

**Created data/thread_translations.json — Google Translate English translations of all 35 infrastructure threads**
**Used deep-translator package (GoogleTranslator, source='auto', target='en'). Auto-detect handles mixed Tagalog/Bisaya/Cebuano/English text.**
**Chunking strategy: split on '---' comment separators to stay under Google's ~5000 char/request limit, further split on newlines for oversized comments.**
**All 35 threads translated successfully. Added deep-translator to requirements.txt pipeline.**

**Map development note: Folium's LayerControl broke when popup objects were shared between CircleMarker and star Marker on the same coordinates. Fixed by creating separate Popup instances from the same HTML string for each marker type.**

**Created data/pipeline_description_04-13-26.md — shareable pipeline description document for collaborators**
**Covers all 10 pipeline steps from raw corpus (1.55M posts) through interactive map (35 infrastructure threads), the filtering funnel diagram, key artifacts table, and tools/dependencies list.**

### 04-10-2026 through 04-12-2026

-----
##### AI Log Updates

**Goal: build a pipeline to identify named Philippine locations mentioned in flood-related Reddit threads, for eventual overlay on a visual map.**

**Created Scripts/12_build_gazetteer.py — unified Philippine gazetteer from PSGC + OpenStreetMap**
**Inputs: data/Gazetteer/clean-psgc.csv (51K rows, admin hierarchy down to barangay) + data/Gazetteer/philippines-260409.osm.pbf (88M nodes, 14M ways, 55K relations)**
**PSGC provides 43,796 unique places with standardized names + 5,357 aliases but NO coordinates. OSM provides coordinates + infrastructure (bridges, hospitals, schools, transit stations, roads) but no admin hierarchy.**
**Cross-referenced PSGC names with OSM place nodes: 82.7% of PSGC entries received coordinates.**
**Output: data/Gazetteer/gazetteer.parquet — 135,938 entries (30K PSGC + 106K OSM), 94.2% with coordinates.**
**Key ambiguity finding: "San Jose" maps to 269 distinct places, "Poblacion" to 608. Disambiguation requires thread-level context.**

**Created Scripts/13_reconstruct_threads.py — groups submissions + comments by link_id into thread-level units**
**Result: 65,552 threads from 885K typhoon-period posts (13.5× reduction). Median thread: 2 posts, mean: 13.5, max: 2,125 posts (339K chars).**
**Thread reconstruction is prerequisite for downstream analysis because flood context often spans submission + comments: a submission asks about conditions, a comment names a location.**

**Created Scripts/14_gazetteer_scan.py — naive Aho-Corasick multi-pattern scan of all threads against gazetteer**
**Result: 43,590/65,552 threads (66.5%) had at least one hit, 557,369 total match rows. BUT false positive rate was catastrophic — top matches were Tagalog function words colliding with barangay names: "hindi" (61K), "sila" (53K), "talaga" (43K), "siya" (34K). psgc_bgy type alone accounted for 70% of all hits.**

**Created Scripts/15_filter_and_rescan.py — three-layer filter to fix false positives**
**Layer 1: static stopword filter — drop gazetteer entries matching ~100 Tagalog function words + sklearn English stopwords + common English nouns observed as generic OSM names (college, hospital, information, security, etc.)**
**Layer 2: minimum length (5 chars) for single-token entries; multi-word names kept regardless**
**Layer 3: thread-level tiered barangay filter — a barangay match only accepted if a parent municipality/city/province also matches in the same thread**
**Result: 19,858 threads flagged (vs 43,590 raw → 54% reduction), 61,759 hit rows (vs 557K → 89% reduction). Top entries now real places: Davao, Manila, Iloilo, Makati, Cebu City, etc.**
**Outputs: data/Gazetteer/gazetteer_filtered.parquet, data/gazetteer_hits_filtered.parquet**

**Created Scripts/16_comment_filter.py — per-comment signal filter to shrink LLM input volume**
**Within each of the 19,858 flagged threads, keeps submission (always) + comments that contain either a filtered-gazetteer hit OR a flood keyword (baha, flood, bagyo, typhoon, evacuate, stranded, etc.). Drops comments with neither signal.**
**Result: 604,242 comments dropped (72%), char volume 118M → 64M (46% reduction), rough token estimate ~16M.**
**Dropped comment IDs stored per thread for recovery if downstream LLM flags thread as relevant.**
**Output: data/threads_filtered.parquet — 19,858 threads with compacted text**

**Created Scripts/17_phase1_location_verify.py — checkpointed LLM location verification via claude -p**
**Design: Python driver script shells out to `claude -p --model sonnet --output-format json --json-schema ...` for each thread. ThreadPoolExecutor (4 workers) for parallelism. Results appended to JSONL with fsync after each write. Resume-safe: error records do NOT count as done, so they auto-retry on re-launch.**
**Prompt asks Sonnet to evaluate each gazetteer candidate as genuine Philippine place reference vs false positive (common-word collision, person's name, biographical aside, etc.). Structured output: name, genuine (bool), granularity, reason.**
**Ran on stratified subsample of 2,081 threads: 1,292 Kristine (proportional), 445 Rolly/Ulysses, 244 Odette, 100 Yolanda (oversampled for representation).**
**Throughput: ~0.3 threads/sec with 4 workers, ~650 threads per Max subscription 5-hour window. Required multiple sessions across ~3 days.**
**Bug found + fixed: initial load_done_ids() treated error records as "done", preventing retry. Fixed to exclude error records from done set.**
**Result: 1,465/2,081 threads (70%) had ≥1 genuine location; 616 (30%) had zero genuine locations (all candidates were false positives). 3,162 total genuine locations identified. Granularity: city (1591), province (547), municipality (303), neighborhood (248), road (113), island (95), region (74), bridge (15), hospital (19), station (22).**
**Output: data/phase1_results.jsonl (2,081 records)**

**Created Scripts/18_phase2_flood_relevance.py — checkpointed LLM flood-impact classification**
**Same subprocess/checkpoint architecture as Phase 1. Reads Phase 1 genuine locations per thread, asks Sonnet whether thread describes flood conditions or impacts AT each confirmed location.**
**Structured output: name, flood_relevant (bool), impact_type (submerged/impassable/damaged_infrastructure/evacuated/stranded/isolated/power_loss/water_loss/communications_loss/casualties/relief_needed/other), impact_description, evidence_quote.**
**Result: 106/1,465 threads (7.2%) had ≥1 flood-relevant location. 323 total (location, thread) flood-relevant pairs.**
**Per-event flood rates: Yolanda 38.7%, Rolly/Ulysses 12.8%, Odette 12.2%, Kristine 2.0%. Gradient reflects typhoon severity — Yolanda was far more devastating; Kristine's low rate reflects dilution by massive non-flood thread volume.**
**Impact type distribution: other (118), relief_needed (81), submerged (30), damaged_infrastructure (23), casualties (17), stranded (13), impassable (12), power_loss (12), communications_loss (11).**
**Quality spot-check confirmed: multilingual parsing (Tagalog, Cebuano, English), correct multi-location disambiguation within threads, appropriate rejection of drive-by mentions, and first-person flood accounts correctly extracted with evidence quotes.**
**Output: data/phase2_results.jsonl (1,465 records)**

**Full pipeline funnel:**
**885K posts → 65K threads → 19.9K gazetteer-flagged → 2,081 stratified sample → 1,465 with genuine locations → 106 with flood-relevant locations (323 location-impact pairs)**

**Next step: join the 323 flood-relevant (location, thread) pairs to gazetteer coordinates and produce a visual map of flood-mentioned Philippine locations.**

### 03-29-2026

-----
##### AI Log Updates

**Created Scripts/09a_drop_ondoy.py — removes Typhoon Ondoy (Ketsana) posts from data/corpus_clean.parquet**
**Only 8 Ondoy posts survived cleaning — too few for topic modeling. Script drops rows where event_label == "Typhoon Ondoy (Ketsana)", writes back in-place, verifies removal. Final corpus: 885,587 rows across 4 typhoon events.**

**Created Scripts/10a_topic_fit.py — Phase 2 topic model fit on 150K stratified sample from cleaned corpus**
**Three improvements over 07a: (1) mean-center embeddings before UMAP to reduce e5 anisotropy (mean norm 0.889 → centered 0.457), (2) UMAP n_components=15 (was 5) for more room for topical substructure, (3) HDBSCAN cluster_selection_method='leaf' with min_cluster_size=50 (was 'eom'/150) to prevent mega-cluster merging.**
**Also added bilingual stop words: scikit-learn English + 65 Tagalog function words (sa, na, ng, ang, ko, mga, lang...) + 27 informal English contractions (dont, doesnt, im, ive...) for c-TF-IDF CountVectorizer.**

**First 10a run (n_components=5, min_cluster_size=100, 'eom'): only 3 topics — two language buckets (English/Tagalog general discussion) + residual deleted content. HDBSCAN couldn't see past the language split. Failure logged, parameters revised.**

**Second 10a run (n_components=15, min_cluster_size=50, 'leaf'): 195 topics, 303 noise points (0.2% of sample). Rich semantic structure emerged — transport, power, healthcare, flood, PWD/disability, education, politics, food, music, etc.**
**Outputs: data/topic_model_phase2/ — centroids.npy, centroids_15d.npy, mean_vector.npy, umap_model.joblib, topic_labels.json, topic_info.csv, topic_terms.json, sample_assignments.parquet**

**Created Scripts/10b_topic_assign.py — full-corpus centroid assignment (885K posts)**
**Used pyarrow iter_batches for streaming chunked reads. Assigned all posts to nearest centroid in 1024D centered space via cosine similarity.**
**Result: topic sizes inflated dramatically (e.g. Topic 38 transport: 244 in sample → 36,824 full). Content spot-check revealed assignments are garbage — 15/15 random posts in each infra topic were completely unrelated to the topic label. The 75.5% noise posts from HDBSCAN flooded every bucket with generic content.**
**Root cause: HDBSCAN clusters are compact in UMAP's 15D projection, not in the original 1024D space. Nearest-centroid in 1024D cannot recover the nonlinear structure that defined the clusters.**

**Sample spot-check confirmed HDBSCAN labels are high quality:**
- **Topic 26 (typhoon/flood): all 15 posts about bagyo, baha, floodways, storm damage**
- **Topic 38 (transport): BRT, EDSA Carousel, bike lanes, mass transit investment**
- **Topic 174 (power): Meralco, brownouts, nuclear energy, kuryente costs**
- **Topic 74 (healthcare): PhilHealth, hospital conditions, HMO costs**
- **Topic 92 (jeepney/bus): actual route directions — "sakay ka ng Lapuz jeep"**
- **Topic 23 (roads): flooding, narrow roads, car-centric planning critique**

**Created Scripts/10c_sample_prevalence.py — prevalence analysis on verified HDBSCAN sample assignments**
**Key findings from 36,761 assigned posts (24.5% of 150K sample):**
- **Overall infrastructure discourse share: 7.4% (2,703 posts across 18 infra-flagged topics; ~6.4% excluding false positives 77=subreddit mod, 79=food)**
- **Per event: Yolanda 16.9%, Kristine 8.4%, Rolly/Ulysses 6.6%, Odette 4.2%**
- **Notable deviations: Topic 177 (storm meteorology) at 9.2x base rate for Yolanda; Topic 186 (schools) at 2.7x for Rolly/Ulysses; Topic 143 (LRT/MRT) Kristine-only**
- **Saved to data/topic_model_phase2/sample_prevalence_report.txt**

**Created Scripts/10d_baseline_prevalence.py — baseline vs typhoon infrastructure comparison**
**First run used HDBSCAN labels for typhoon vs 15D centroid assignment for baseline → methodologically invalid (different assignment methods). Baseline showed 11.0% infra vs typhoon 6.0% — an artifact of permissive centroid assignment inflating baseline counts.**
**Revised to use identical pipeline on both sides: mean-center → UMAP transform → nearest 15D centroid. Result: 11.4% typhoon vs 10.9% baseline (+0.5 pp) — essentially flat. Per-topic rates also flat. Topic 26 (bagyo/baha) showed 0.29% during typhoons vs 0.44% at baseline — flood vocabulary topic lower during floods, confirming assignment is meaningless noise.**

**Conclusion: nearest-centroid assignment (1024D or 15D) cannot extend HDBSCAN cluster structure to out-of-cluster posts. The 75% noise doesn't belong to any topic; forcing assignment produces uniform noise.**

**Topic modeling (Phase 2: UMAP 15D, HDBSCAN leaf, min_cluster_size=50) produced 195 topics from the cleaned 885K corpus. Infrastructure-access discourse emerged as an organic category (~6–7% of HDBSCAN-assigned posts), differentiating into transport, power, healthcare, education, and flood-specific sub-themes that map onto E2SFCA POI types. However, 75% of posts remained unassigned noise, and all attempts at full-corpus or baseline assignment via nearest-centroid (in both 1024D and 15D) failed — generic posts flood every topic bucket, producing uniform noise rather than meaningful distributional statistics. The baseline prevalence comparison is not viable through topic modeling. Pivoting to retrieval-based analysis: structured query battery against typhoon and baseline periods with similarity thresholds, which avoids the assignment problem entirely and better supports the qualitative validation goal.**

**Created Scripts/09_corpus_clean.py — filters structural noise from the Reddit corpus for topic model re-run**
**Motivation: first BERTopic run (07a/07b) produced 11 topics dominated entirely by platform artifacts (AutoModerator, deleted/removed, daily discussion boilerplate). Retrieval probe (08) confirmed infrastructure signal exists in embeddings, so the issue is noise, not missing signal.**
**Four filters applied in order:**
1. **Drop baseline event windows (keep typhoon events only)**
2. **Drop bot/mod authors: AutoModerator, the_yaya, Philippines-ModTeam**
3. **Drop deleted/removed text ('[deleted]', '[removed]')**
4. **Drop very short posts (< 15 chars after whitespace strip)**

**Does NOT modify reddit.duckdb — writes cleaned subset to separate files:**
- **data/corpus_clean.parquet (text, embedding, event_label, id, author)**
- **data/corpus_clean_log.txt (filtering report with counts + 10-post spot check)**

**Uses established chunked-read pattern (50K rows) for memory safety. Embeddings stored as list column in parquet for downstream topic modeling.**
**Status: not yet executed.**

### 03-25-2026

-----
##### AI Log Updates
**Created Scripts/04_sanity_check.py — keyword frequency sanity check for flood signal in corpus**
**Checks 15 keywords (8 English, 7 Tagalog) via case-insensitive regex on text column**
**Two output views: per-event hit rates, per-keyword×event pivot table. Also saves to data/sanity_check.csv**
**Results confirm flood signal: typhoon events show 3.2–18.6% hit rate vs 1.9–3.5% for baselines**
**Tagalog keywords (baha, ulan, bagyo) dominate in recent events — confirms code-switching in corpus**
**Notable: Ondoy's 9 posts too sparse for meaningful rates; rain/ulan high even in baselines (expected for PH weather)**

**Created Scripts/05_embed.py — embeds all posts with intfloat/multilingual-e5-large (1024-dim)**
**Batch size 64 on CUDA, checkpoints every 50k rows via DuckDB CHECKPOINT, resume-safe (queries WHERE embedding IS NULL)**
**Texts prefixed with "passage: " per e5 convention, L2-normalized, truncated at 512 tokens by model**
**Added sentence-transformers and torch to requirements.txt**
**Bug fix: torch.cuda.get_device_properties(0).total_mem → total_memory (API mismatch)**

**Created Scripts/06_embedding_similarity_test.py — cross-lingual embedding similarity diagnostic**
**Tests cosine similarity between EN↔TL translation pairs (flood, infrastructure) vs unrelated baselines (EN↔TL, EN↔EN, TL↔TL)**
**Uses both single words and short phrases, same pipeline settings (passage: prefix, normalize_embeddings=True)**
**Results: translation pairs avg 0.872 vs baseline unrelated avg 0.853 — gap of 0.019**
**Strongest signal: typhoon/bagyo at 0.928; phrases improved flood pairs (0.875→0.900) but hurt infra (0.870→0.842)**
**Baselines unexpectedly high (~0.85) — known e5 behavior with "passage: " prefix on short texts compressing similarity band**
**Conclusion: model does align languages (correct ordering), but single-word probes understate discriminative power on real multi-sentence text**
**CosSim and dot product identical across all pairs, confirming L2 normalization equivalence**

**Embedding run completed successfully on RTX 3080 10 GB**
**1,547,249 / 1,547,249 rows embedded — 100% coverage across all 8 event labels**
**All embeddings verified: 1024 dims, non-zero values, reasonable range (~-0.10 to ~+0.22)**
**DuckDB file size grew from ~656 MB to 12.2 GB (1024 floats × 1.5M rows)**

**BERTopic topic modeling — multiple iterations with OOM failures before stable approach found:**

**Attempt 1: Single script 07_topic_model.py — sample-only fit + full-corpus centroid assignment in one process. UMAP fit on 150K stratified sample succeeded (RSS ~12.4 GB), but full-corpus batch transform OOMed at 132K rows (RSS 13.4 GB). 16 GB WSL/Windows shared memory insufficient for UMAP model + 1.55M embeddings in same process.**

**Attempt 2: Added HDBSCAN fallback, still OOMed — Python allocator (glibc malloc) does not return freed memory to OS after UMAP fit. RSS stays ~12 GB even after del + gc.collect(), leaving no headroom for assignment pass.**

**Final approach: Split into two scripts with process boundary to force OS memory reclaim:**
- **07a_topic_fit.py (Phase 1) — fits UMAP (n_components=5) on 150K stratified sample, runs HDBSCAN (min_cluster_size=150, min_samples=15), fits BERTopic c-TF-IDF, computes L2-normalized topic centroids in original 1024-dim embedding space, saves all artifacts to data/topic_model_phase1/. Process exits, OS reclaims all memory.**
- **07b_topic_assign.py (Phase 2) — loads centroids (~44 KB), assigns all 1.55M posts to nearest topic via cosine similarity (embeddings @ centroids.T, argmax). Initially OOMed on Typhoon Kristine (538K rows) because DuckDB FLOAT[1024] → Python tuple conversion creates massive intermediate memory. Fixed by sub-batching: LIMIT/OFFSET in chunks of 50K rows, convert to numpy float32, compute similarity, free chunk before loading next. Peak RSS ~200 MB per chunk.**

**Phase 1 artifacts saved to data/topic_model_phase1/: centroids.npy (11 × 1024), topic_labels.json, topic_info.csv, topic_terms.json, sample_assignments.parquet**

**Topic modeling results — 11 topics (plus HDBSCAN noise cluster), but dominated by Reddit structural noise:**
- **Topic 0 (101,797 posts, ~68% of 150K sample): generic mixed EN/TL — daily discussion thread content (the/to/and/na/sa)**
- **Topic 1 (27,970): Tagalog function words only (na/sa/ng/ko/ang/lang) — no stop word removal**
- **Topic 2 (6,326): [deleted] post artifacts**
- **Topic 3 (5,096): Tagalog question patterns (ba/sa/na/ano/bakit)**
- **Topics 4, 6: [removed] content + copypasta (endurance/pacer test meme)**
- **Topics 5, 7, 8, 9, 10: AutoModerator / mod bot boilerplate from r/Philippines, r/davao, r/cagayandeoro**
- **Zero infrastructure or accessibility topics surfaced. Zero flood-related topics.**

**Root causes identified:**
1. **AutoModerator and mod bot posts dominate several topics — need to filter author="AutoModerator" and bot signatures**
2. **[deleted] and [removed] posts are content-free — need to filter text matching these patterns**
3. **Tagalog stop words not removed — function words (sa, na, ng, ang, ko, mga) absorb entire topics**
4. **Daily discussion / random thread boilerplate overwhelms organic content**

**Conclusion: preprocessing (filter bots, deleted/removed, boilerplate) and Tagalog stop words required before topic modeling can surface meaningful themes.**

**Next step planned: retrieval probe (Scripts/08_retrieval_probe.py) — embed natural-language queries about flood infrastructure access using "query: " prefix (per e5 asymmetric retrieval convention), retrieve top-50 nearest posts from corpus via cosine similarity. Goal: sanity-check whether infrastructure/accessibility signal exists in the embeddings before reworking the topic pipeline with preprocessing.**

**Created Scripts/08_retrieval_probe.py — retrieval sanity check against full 1.55M corpus**
**Embeds 7 natural-language queries with "query: " prefix (asymmetric retrieval per e5 convention), chunks through all posts via LIMIT/OFFSET (50K rows), tracks global top-50 per query via min-heap, prints results with similarity score, event label, and 200-char text preview**
**Same chunked DuckDB pattern as 07b — peak RSS climbed to 10.69 GB (tuple conversion leak), dropped to 1.03 GB after scan complete. 549s total scan time.**

**Retrieval probe v1 results — signal confirmed, English queries strongly outperform Tagalog:**
- **"No electricity, roads flooded, we need supplies" — best query. Direct hits: power outages during typhoons, supply cutoffs, flood reports. Posts like "More than one week na walang kuryente, hindi makapunta sa bayan kasi sira ang tulay" and "Guys, please help cebu. No water and no electricity." Scores 0.85–0.87**
- **"The roads are flooded, how do I get to the hospital" — good. Hospital navigation, commuting, but many are general transport questions not flood-specific. Scores 0.86–0.89**
- **"Is the bridge passable or closed due to flooding" — solid. Passability checks, bridge collapses, road conditions. Lower scores (0.82–0.84) but more semantically precise**
- **"Where can I buy food during the typhoon" — good. Food sourcing during disasters, grocery runs. Scores 0.84–0.85**
- **"Stranded because of flooding, can't get to work" — mixed. Retrieves work+weather frustration broadly, not just flood stranding. High scores (0.87–0.89) but loose precision**
- **"Hindi kami makaalis dahil sa baha..." (TL) — mixed. Some flood-trapped posts, lots of generic "we need help" sentiment matching. Scores 0.84–0.87**
- **"Saan pwede bumili ng pagkain, lahat ng daan binaha" (TL) — poor. Almost entirely generic food/shopping, flood context lost. Scores 0.84–0.86**
**Key finding: concrete infrastructure vocabulary (electricity, hospital, bridge, supplies) anchors retrieval well. Tagalog queries match sentiment patterns more than specific flood content — consistent with 06 finding about compressed similarity band for short text.**
**Corpus DOES contain infrastructure access content across Kristine, Rolly/Ulysses, and Odette — topic model just couldn't surface it through the noise.**

**Revised 08_retrieval_probe.py for v2 run — four changes:**
1. **New queries — more specific, combining flood context with infrastructure explicitly (e.g., "flooded roads impassable can't travel to town", "bridge collapsed damaged by typhoon", "evacuation center full, no food no water")**
2. **Baseline filtering — added TYPHOON_EVENTS set, WHERE clause in SQL to skip ~400K baseline rows entirely (faster scan, lower RSS, removes everyday commuting noise from results)**
3. **TOP_K: 50 → 25 for cleaner reading**
4. **Output tee'd to data/retrieval_probe_v2.txt as shareable artifact (progress/RSS logging to stdout only)**
**Updated SCRIPTS_README.md with 08_retrieval_probe.py entry**

---

### 03-24-2026

#### Embedding Model Selection

| Dimension | EmbeddingGemma-300M | multilingual-e5-large |
|---|---|---|
| Parameters | 300M | 560M |
| VRAM | ~2 GB | ~3-4 GB |
| Output dims | 768 (MRL to 128) | 1024 |
| Languages | 100+ | 100+ |
| Cross-lingual alignment | Moderate | Strong |
| Code-switching | Weak | Strong |
| Clustering (multilingual) | Good | Stronger |
| API key required | Yes (Google) | No — runs locally |
| Inference | API call | Local via sentence-transformers |

Selected: **multilingual-e5-large**

---

### 03-23-2026
#### 13:03
##### Project Plan
behavioral analysis of flood discourse on Philippine Reddit to assess whether infrastructure accessibility is a salient concern during flood events

##### Initial Scope
target subreddits (Tier 1 list), selected flood/baseline year pairs, topic modeling as primary output

##### Ideas
the null hypothesis is interesting — flood discourse may not center on infrastructure access, which is itself a finding

-----
##### AI Log Updates
**Initialized project scaffolding from PROJECT_SEED.md**
**Created: project_log.md, rules file, requirements.txt, directory structure (utilities/, Notebooks/, Scripts/), Scripts/SCRIPTS_README.md**

#### 13:05
-----
##### AI Log Updates
**Created Scripts/01_filter.py — streaming .zst filter pipeline for Reddit corpus**
**Filters for Tier 1 subreddits: Philippines, Manila, Cebu, Davao, Iloilo, CagayanDeOro**
**Input: /mnt/i/Reddit Data/ (two layouts discovered: legacy flat + monthly subdirs)**
**Output: data/filtered/{RC,RS}_YYYY-MM.jsonl (WSL-native, one file per month)**
**Supports single-file test mode and full directory scan**
**Added zstandard>=0.22.0 to requirements.txt**

#### 14:24
-----
##### AI Log Updates
**Created .venv, installed all requirements.txt dependencies**
**Added --clean flag to 01_filter.py (removes existing JSONL before run)**
**Fixed zstd decompressor: needed max_window_size=2^31 for large Reddit archives**
**Single-file test on RC_2020-11.zst (Typhoon Ulysses month): 186M lines scanned, 141,538 matched (0.076%), 29.6 min elapsed**
**Output: data/filtered/RC_2020-11.jsonl (179 MB). Throughput bottlenecked by /mnt/i/ 9P bridge (~105K lines/sec)**

#### 14:45
-----
##### AI Log Updates
**Created config.py — centralized TARGET_SUBS, DATA_ROOT, OUTPUT_DIR. Removed Manila from TARGET_SUBS (confirmed dead: 1 removed comment, all-caps sub name)**
**Refactored 01_filter.py to import from config.py instead of inline constants**
**Created data/manifest.json — 8 events (5 typhoons + 3 baselines), 12 months, 24 .zst files total. All resolved successfully from legacy flat layout**
**Created Scripts/02_full_run.py — manifest-driven batch runner with skip-existing logic, dual logging (terminal + run_log.txt), nohup-safe**
**Created .gitignore — excludes .venv/ and data/filtered/**
**Verified: all 24 manifest files found, RC_2020-11 correctly skipped (already filtered)**

#### 23:41
-----
##### AI Log Updates
**Created Scripts/03_preprocess.py — loads filtered JSONL into data/reddit.duckdb**
**Approach: bulk-load comments and submissions separately via read_json_auto (handles schema variation across years), extract typed analysis columns, UNION ALL into unified posts table**
**Derived columns: post_type, created_at (timestamp from epoch), event_label (from manifest), text (body for comments, title+selftext for submissions)**
**Structured columns kept: id, author, subreddit, created_utc, score, permalink, body, parent_id, link_id, title, selftext, domain, url, num_comments**
**Result: 1,547,249 rows (1,465,131 comments + 82,118 submissions), 655.8 MB database, 14.4s load time**
**Notable: Ondoy (2009) has only 9 posts — r/Philippines barely existed then. Kristine (2024) dominates at 538K posts**
**Added data/reddit.duckdb to .gitignore**
