# Typhoon Talk: Philippine Flood Discourse vs. Satellite Flood Maps

**Live site:** https://huggingface.co/spaces/Kevin-Skinner/Typhoon_Talk

During a typhoon, people post about their own streets, bridges and barangays. This project filters **1.55 million Reddit posts** from five Philippine subreddits, covering four typhoons (2013–2024), down to a small set of geolocated, first-hand accounts of flood impacts on infrastructure. It then places those accounts beside **satellite-observed flood extents**.

It began as an exploratory, qualitative way to check physical flood models against what people actually reported. The map shows three situations:

| | Meaning |
|---|---|
| ● **Agreement** | People report impacts where flooding was mapped |
| ○ **Reported, not mapped** | People report impacts where the satellite looked and saw no water. This is the most interesting case, and often a sensor limitation: radar misses urban and flash flooding |
| ◌ **Not observed** | Outside the flood map's coverage, so no conclusion is possible |

Mapped flooding with no posts nearby is the fourth case, and it's common. Reddit users are concentrated in cities, and places that lose power go quiet.

![Site screenshot](docs/site_map.png)

## Pipeline

```
1.55M posts ─clean─► 885K ─thread─► 65,552 threads ─gazetteer─► 19,858 naming a place
   ─stratified sample─► 2,081 ─LLM: place genuine?─► 1,465 ─LLM: flood impact?─► 106 ─infrastructure─► 35
```

| Stage | How |
|---|---|
| Collect | Stream-filter Reddit archive dumps (.zst) for r/Philippines, r/Cebu, r/Davao, r/Iloilo, r/CagayanDeOro across typhoon and baseline windows (`Scripts/01–03`) |
| Embed and topic-model | multilingual-e5-large embeddings on code-switched Tagalog/Bisaya/English text; UMAP + HDBSCAN via BERTopic, 195 topics (`05`, `07a–10d`). Flood discourse spans infrastructure, resource, and political and governance themes |
| Geoparse | 135K-entry gazetteer (PSGC + OpenStreetMap), Aho-Corasick matching, and a three-layer false-positive filter for Tagalog words that are also barangay names (`12–16`) |
| LLM verification | Two passes with Claude Sonnet: is each place reference genuine, then is a flood impact described there, with impact type and evidence quote (`17–18`) |
| Map and showcase | Privacy-filtered export, Copernicus flood layers with coverage footprints, per-post translation, static site (`19–26`) |

Per-script details and run order: [`Scripts/SCRIPTS_README.md`](Scripts/SCRIPTS_README.md). Design decisions and data sources: [`docs/portfolio_spec.md`](docs/portfolio_spec.md).

## Findings and limitations

- **Most of the data is noise, by design.** Out of 538K posts during Typhoon Kristine, 19 threads described flood impacts at a specific place. The method depends on a platform whose users write about local places, so it won't transfer to every setting.
- **The LLM verifier is a first approximation.** It's a reasonable way to triage volumes no person could read, but it is not ground truth. Only a stratified sample of threads was sent to the LLM.
- **Topic modelling alone didn't isolate flood talk.** Nearest-centroid assignment of unclustered posts produced uniform noise, and infrastructure-topic prevalence was flat between typhoon and baseline periods. That result is why the pipeline turned to gazetteer + LLM filtering.
- **Satellite flood maps are partial.** Yolanda (2013) predates Sentinel-1, and its Copernicus delineation excludes Tacloban and Samar.
- **Future work:** human annotators score the LLM's judgments, and independently rank thread samples, to measure agreement.

## Data and privacy

The raw Reddit data, embeddings and intermediate outputs (~21 GB) are not in this repo. The site shows only the flood-relevant threads, with these rules:
- no usernames, and inline `u/` mentions masked
- posts deleted or removed before archiving are excluded, as are 2024 posts later flagged as deleted
- edited posts are labelled
- every published post was reviewed for identifying information (LLM reviewers plus pattern matching): 20 posts with clearly identifying content were removed, 40 had personal links or details redacted, and phone numbers and emails are masked everywhere

Removal requests: [open an issue](https://github.com/Kevin-Skinner/typhoon-talk/issues).

## License

Code: MIT (see [LICENSE](LICENSE)). Reddit post text belongs to its authors and is not covered by this license. Flood layers: Copernicus EMS terms (attribution required).

## Attribution

- Flood layers: contains modified Copernicus Emergency Management Service information (2013, 2020, 2021, 2024): Global Flood Monitoring and EMSR058.
- Province outlines: Natural Earth (public domain).
- Gazetteer: PSGC (Philippine Statistics Authority) and © OpenStreetMap contributors (ODbL).
- Leaflet (BSD-2-Clause).

## Reproducing

```bash
python -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
export REDDIT_DATA_ROOT=/path/to/reddit/dumps   # only Scripts/01–02 read raw dumps
# then follow the execution order in Scripts/SCRIPTS_README.md
```
