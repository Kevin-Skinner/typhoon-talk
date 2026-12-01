# Portfolio Showcase Spec — Philippine Typhoon Flood Discourse

_Created 12-01-2026. Status: data side built. Export (22), layers (23) and translations (24) are done or running; the site/UI is next and will be discussed first._

## Overview

Turn the INFO 288 discourse pipeline (the author's sole contribution to the course project) into a public portfolio piece:

- **GitHub repo**: the source of truth for the pipeline code, the export and build scripts, and the docs.
- **Hugging Face static Space**: the display. It holds a self-contained map and a thread browser.
- **Hugging Face Dataset**: the published, privacy-filtered data bundle that the Space reads.

**The showcase answers:** where does Reddit flood discourse during four Philippine typhoons line up with mapped flood or impact zones? It points out three cases:

1. **Agreement**: there are posts, and the area is a mapped affected zone.
2. **Silent zones**: the area is affected but has no posts. This may be the infrastructure failure itself, since power and internet loss suppress posting.
3. **Unmapped signal**: there are posts, but the area shows little mapped impact. This is the most interesting case. It must be checked against the event-vs-baseline mention rate, because Reddit's user base is concentrated in certain cities.

**Out of scope for now:**
- Live embedding search. It was dropped, so no model runs at runtime.
- Comparison with the teammates' physical flood model.
- Re-querying Reddit to check deletions. We only use the data already on disk.

## Existing Infrastructure

| Asset | Path | Notes |
|---|---|---|
| Full corpus + embeddings | `data/reddit.duckdb` (13 GB), `posts` table | Has `id`, `link_id`, `parent_id`, `permalink`, `author`, `text`, `created_utc`, `event_label`. Never published. |
| Raw filtered dumps | `data/filtered/{RC,RS}_YYYY-MM.jsonl` | Only source of `edited` and `_meta` (`was_deleted_later`, `removal_type`, `is_edited`). `_meta` exists for the 2024 files only. |
| Phase 2 LLM results | `data/phase2_results.jsonl` | 1,487 threads screened; **106** flood-relevant (from a 2,081-thread stratified sample of 19,858 gazetteer-flagged threads). |
| Infra threads | `infra_flood_threads` table (35 rows) | Manual review was done by AI agents. Say so in the README. |
| Map inputs | `data/map_locations_2026-04-26.parquet` (82 thinned pairs / 35 threads), `data/infra_flood_threads_text_2026-04-26.parquet`, `data/thread_translations_2026-04-26.json` | Translations are chunk-merged. 27 of 35 are not aligned per post. |
| Current map | `data/flood_discourse_map.html` | This is the 04-26 versioned output (`flood_map_2026-04-26.html` in the log), renamed by hand. It uses CARTO tiles, which now return "API KEY REQUIRED". |
| Gazetteer | `data/Gazetteer/` | PSGC + OSM (ODbL, requires attribution). |
| Topic model | `data/topic_model_phase2/` | 195 topics. `topic_labels.json` and `topic_terms.json` are committed. `topic_info.csv` is not, because it contains representative post text. |

**Post counts in the 106 flood threads:** 3,408 posts, all embedded.
- 248 posts are `[deleted]`/`[removed]` at archive time.
- Among the 655 posts from 2024, the `_meta` flags mark 12 as deleted later and 28 with a removal type.
- Posts from 2013–2021 (2,753) **cannot** be checked for later deletion using local data.

## What to Build

### 1. `Scripts/22_export_site_data.py` (new)
- **Input:** the 106 flood threads, their posts from DuckDB, and `_meta`/`edited` joined from `data/filtered` by Reddit ID.
- **Drop:**
  - posts whose text is `[deleted]`/`[removed]`
  - posts with `_meta.was_deleted_later`
  - posts with any `_meta.removal_type`
- **Strip:** `author`. Run a regex check for `u/<name>` mentions in the text and mask any it finds.
- **Flag:** `edited` (`true` where the raw `edited` field or `_meta.is_edited` says so). Show the archived text with an "edited after posting" badge.
- **Output:** a dated bundle in `data/site_export/<YYYY-MM-DD>/`. It never overwrites an earlier bundle. Contents:
  - `threads.json`: thread_id, event, subreddit, date, featured flag (35 infra threads), exemplar flag (63, 74, and honorable mentions)
  - `posts.json`: id, thread_id, type, created_utc, text, translation, edited, permalink
  - `locations.geojson`: thinned pairs with granularity (precision) and impact type
  - `funnel.json`: per-event counts at each filter stage
- **Log:** counts dropped per rule.

### 2. Per-post translations (new script or folded into step 1)
Translate every surviving post in the 106 threads one post at a time, so the original and the English line up. Mark the result as machine translation. Cache it in the bundle so it isn't re-translated on every export. The current 35-thread translations are chunk-merged and can't be reused per post.

### 3. Map layers
- **Basemap:** none. Natural Earth admin-1 province outlines (public domain, 0.13 MB), built by `Scripts/23_build_map_layers.py`.
- **Flood/impact layer per event:** see the section below.
- **Optional:** IBTrACS typhoon tracks (public domain).
- **Markers:** colored by event; size or shape shows location precision (POI/road vs municipality vs province).

### 4. Static site (`space/`)
- Leaflet, loaded from the CDN or vendored into the repo, reading the bundle JSON.
- **Views:**
  - **Map:** event toggle, flood layer toggle, and marker click opens the thread.
  - **Featured threads:** exemplars first, each showing the original text and its translation.
  - **Method & limitations:** the funnel and the caveats.
- Removal-request contact line on every page.

### 5. Repo ↔ HF coupling
- `.github/workflows/sync-space.yml`: on push to `main`, upload `space/` to the HF Space (`huggingface_hub.upload_folder`, with `HF_TOKEN` as a repo secret).
- The bundle is uploaded to the HF Dataset by a manual script, versioned by date. The Space pins a bundle version.

### 6. README
- **Pitch:** what the project does and the three cases.
- Funnel figure (1.55M → 885K → 65K threads → 19,858 → 2,081 sampled → 106 → 35) with per-event counts.
- Screenshot or GIF, and a link to the Space.
- Themes found: infrastructure, resources, political and governance discourse.
- **Limitations:**
  - not reproducible in every setting
  - most content was filtered out as non-flood
  - Reddit's user base is concentrated in certain cities
  - the LLM verifier is a first approximation
  - the 106 threads come from a sample
  - deletions after archive can't be checked for 2013–2021
- **Future work:** human annotators scoring the LLM results, plus independent human rankings of samples.
- **Attribution and licenses:** code license, OSM (ODbL), PSGC, flood-layer sources, e5, BERTopic.

## Flood / Impact Layers

_Researched 12-01-2026 by a research subagent. Licenses for HDX datasets were read from the HDX API because the HTML pages returned 403. Re-check each license before publishing._

| Event | Candidate layer | Source | License | Coverage / caveats |
|---|---|---|---|---|
| Yolanda 2013 | Copernicus EMS **EMSR058** AOI01 delineation ("Flooded Area" polygons, 2013-11-09) | mapping.emergency.copernicus.eu/activations/EMSR058 | CEMS terms: reuse allowed with attribution | Panay, N. Negros, Cebu, W. Leyte only. **No Tacloban or Samar.** No satellite flood extent exists for the surge zone. Global Flood Database has no Haiyan event. Sentinel-1 did not launch until 2014. |
| Yolanda 2013 (fallback) | DROMIC affected-population CSV, P-coded | HDX: 510 / Netherlands Red Cross "Impact data – Typhoon Haiyan" | CC BY | Choropleth; a different layer type from the flood extents |
| Rolly/Ulysses 2020 | UNOSAT **TC20201101PHL / TC20201111PHL** satellite-detected waters | HDX / unosat-maps.web.cern.ch | **CC BY-SA** | Catanduanes, Albay/CamSur, Sorsogon, Camarines Norte, Quezon, Cagayan, Ilocos/C. Luzon/NCR. NCR pass is Nov 17, after the Marikina peak on Nov 12. |
| Rolly/Ulysses 2020 | CEMS **GFM** ensemble flood extent (20 m COGs) | STAC stac.eodc.eu/api/v1, collection `GFM` | CEMS terms | 125 Luzon tiles, Nov 1–19 |
| Odette 2021 | CEMS **GFM** (58 tiles, Dec 17–22) and EOS-RS flood proxy maps | STAC; HDX `eos-rs-philippines-typhoon-odette-dec-2021` | CEMS terms; CC BY | Odette was mainly a wind and damage event. UNOSAT TC20211216PHL building damage (CC BY-SA) could serve as the impact overlay. |
| Kristine 2024 | PhilSA flood extents, Oct 24–29 (SHP) | HDX "Flooding in the Philippines on October 26, 2024" and sibling datasets | CC BY | Naga / Camarines Sur |
| Kristine 2024 | UNOSAT **TC20241028PHL** (Oct 26 cumulative, Oct 29); GFM (41 tiles) | unosat.org | CC BY-SA | Camarines Sur |

**Decision (12-01-2026):** CEMS only (GFM for 2020/2021/2024, EMSR058 for 2013); UNOSAT skipped (share-alike). Built by `Scripts/23_build_map_layers.py`, together with per-event observed-coverage footprints so the map can tell "observed dry" apart from "not observed". The DROMIC choropleth for Yolanda is deferred.

**Original recommendation:**
- Use **CEMS GFM** as the consistent layer for 2020, 2021 and 2024: one algorithm, one resolution, one attribution line. Mosaic each event window to a maximum extent.
- For Yolanda, use EMSR058 plus the DROMIC choropleth, labelled as a different layer type.
- Add the per-event best vector layers (UNOSAT, PhilSA) as optional toggles.

**License implications:**
- **CC BY-SA (UNOSAT):** any derived layer we publish must also be CC BY-SA.
- **CEMS:** requires the line "Contains modified Copernicus Emergency Management Service information [Year]".

**Interpretive caveat:** satellite water extent misses urban and flash flooding, which is where Reddit users are concentrated. Present "posts without mapped flooding" as a known sensor limitation as well as a possible finding, not as evidence that the posts are wrong.

## Repo Setup (done 12-01-2026)

- `git init` (branch `main`), no commits yet.
- `.gitignore`: the whole of `data/` is ignored except `summary_stats.txt` and the topic labels/terms. Also ignored: `.claude/settings.local.json`, `*:Zone.Identifier`, `*.pid`, and `resume_bullets.txt`.
- `requirements.txt` is pinned to the working venv, and the missing topic-model, gazetteer and Excel dependencies have been added.
- `config.py`: `DATA_ROOT` now reads the `REDDIT_DATA_ROOT` environment variable, with the old path as the default.

## Verification

- **Export:**
  - no `author` field in any bundle file
  - zero posts whose text is `[deleted]` or `[removed]`
  - zero posts with `was_deleted_later`
  - the dropped counts match the numbers above
- **Map:**
  - open `space/index.html` with the network disabled; it renders fully
  - devtools shows no tile requests
- **Space:** the deployed URL loads, and every featured thread opens with its translation.
- **Repo:** `git ls-files` shows no files larger than 10 MB and no files containing usernames.
