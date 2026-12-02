// Typhoon Talk: static showcase for the Philippine flood discourse pipeline.
// Reads data/ (built by Scripts/25_build_site.py). No network access beyond this folder.

const REPO_URL = "https://github.com/Kevin-Skinner/typhoon-talk"; // removal requests go to its issues

const CASE_LABEL = {
  flood: "Flooding mapped nearby",
  dry: "Observed, no flood mapped",
  unobserved: "Outside flood-map coverage",
};
const IMPACT_LABEL = {
  damaged_infrastructure: "Damaged infrastructure", impassable: "Impassable", casualties: "Casualties",
  relief_needed: "Relief needed", submerged: "Submerged", stranded: "Stranded",
  communications_loss: "Communications loss", isolated: "Isolated", evacuated: "Evacuated",
  water_loss: "Water supply loss", power_loss: "Power loss", other: "Other impact",
};

const state = {
  event: "all", selected: null,
  cases: new Set(["flood", "dry", "unobserved"]),
  postLang: {},        // post id -> "none" | "en" | language code (per-post override)
  threadLang: {},      // thread id -> default translation language for its posts
};
const langCache = {};  // code -> {post id: text | null}
let lastExemplar = null; // thread id of the last example opened from the landing list
let landingNodes;      // the "Pick a marker" landing panel, restored by the Prominent examples button
let D; // loaded data

const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) n.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) n.append(k);
  return n;
};
const fmtDate = (utc) => new Date(utc * 1000).toLocaleDateString("en-PH", { year: "numeric", month: "short", day: "numeric", timeZone: "Asia/Manila" });
const fmtTime = (utc) => new Date(utc * 1000).toLocaleString("en-PH", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Manila" });

async function load() {
  const get = (f) => fetch(`data/${f}`).then((r) => {
    if (!r.ok) throw new Error(`${f}: ${r.status}`);
    return r.json();
  });
  const manifest = await get("manifest.json");
  const keys = manifest.events.map((e) => e.key);
  const [threads, posts, funnel, locations, provinces, ...layers] = await Promise.all([
    get("threads.json"), get("posts.json"), get("funnel.json"), get("locations.geojson"), get("provinces.geojson"),
    ...keys.flatMap((k) => [get(`flood_${k}.geojson`), get(`coverage_${k}.geojson`)]),
  ]);
  const byLabel = Object.fromEntries(manifest.events.map((e) => [e.label, e]));
  const postsByThread = {};
  for (const p of posts) (postsByThread[p.thread_id] ||= []).push(p);
  const flood = {}, coverage = {};
  keys.forEach((k, i) => { flood[k] = layers[2 * i]; coverage[k] = layers[2 * i + 1]; });
  return { manifest, threads, posts, postsByThread, funnel, locations, provinces, flood, coverage, byLabel,
           threadById: Object.fromEntries(threads.map((t) => [t.thread_id, t])) };
}

/* ---------------- Map ---------------- */
let map, markerLayer, floodLayers = {}, coverageLayers = {};

function buildMap() {
  map = L.map("map", { zoomSnap: 0.25, minZoom: 5, maxZoom: 12, maxBounds: [[2, 112], [23, 131]], attributionControl: true })
    .fitBounds(PH_BOUNDS);
  map.attributionControl.setPrefix(false);
  map.attributionControl.addAttribution("Flood: Copernicus EMS · Provinces: Natural Earth");

  const land = getComputedStyle(document.documentElement);
  L.geoJSON(D.provinces, {
    style: { color: land.getPropertyValue("--land-stroke").trim(), weight: 0.7,
             fillColor: land.getPropertyValue("--land").trim(), fillOpacity: 1 },
    interactive: false,
  }).addTo(map);

  for (const ev of D.manifest.events) {
    coverageLayers[ev.key] = L.geoJSON(D.coverage[ev.key], {
      style: { color: ev.color, weight: 0.8, opacity: 0.35, fillColor: ev.color, fillOpacity: 0.07 },
      interactive: false,
    });
    floodLayers[ev.key] = L.geoJSON(D.flood[ev.key], {
      // Constant-pixel outline keeps 100 m flood patches visible at national zoom
      style: { color: ev.color, weight: 1.5, opacity: 0.85, fillColor: ev.color, fillOpacity: 0.6 },
      interactive: false,
    });
  }
  markerLayer = L.layerGroup().addTo(map);
  renderMapLayers();
}

const PH_BOUNDS = [[4.6, 116.9], [21.1, 126.7]];
function fitToEvent() {
  if (state.event === "all") return map.flyToBounds(PH_BOUNDS, { duration: 0.6 });
  const pts = D.locations.features.filter((f) => D.byLabel[f.properties.event_label].key === state.event)
    .map((f) => [f.geometry.coordinates[1], f.geometry.coordinates[0]]);
  const b = L.latLngBounds(pts).extend(floodLayers[state.event].getBounds());
  map.flyToBounds(b.pad(0.1), { duration: 0.6, maxZoom: 8 });
}

function threadTitle(t) {
  return t.title || `Comments about ${t.locations.map((l) => l.name.replace(/\b\w/g, (c) => c.toUpperCase())).join(", ")}`;
}

function markerStyle(p, ev) {
  const base = { radius: 7, weight: 2, color: ev.color, opacity: 1 };
  if (p.layer_case === "flood") return { ...base, fillColor: ev.color, fillOpacity: 0.9 };
  if (p.layer_case === "dry") return { ...base, fillColor: "#ffffff", fillOpacity: 1 };
  return { ...base, dashArray: "3 3", fillColor: ev.color, fillOpacity: 0.12 };
}

function renderMapLayers() {
  for (const ev of D.manifest.events) {
    const on = state.event === "all" || state.event === ev.key;
    floodLayers[ev.key][on ? "addTo" : "remove"](map);
    // Coverage only for a single event; with all four it is unreadable
    coverageLayers[ev.key][state.event === ev.key ? "addTo" : "remove"](map);
  }
  floodLayers[state.event]?.bringToFront?.();

  markerLayer.clearLayers();
  const counts = { flood: 0, dry: 0, unobserved: 0 };
  for (const f of D.locations.features) {
    const p = f.properties;
    const ev = D.byLabel[p.event_label];
    if (state.event !== "all" && ev.key !== state.event) continue;
    counts[p.layer_case]++;
    if (!state.cases.has(p.layer_case)) continue;
    const [lon, lat] = f.geometry.coordinates;
    const t = D.threadById[p.thread_id];
    const m = L.circleMarker([lat, lon], markerStyle(p, ev))
      .bindTooltip(`<strong>${escapeHtml(p.location_name)}</strong><br>${escapeHtml(IMPACT_LABEL[p.impact_type] || p.impact_type || "")}<br><em>${CASE_LABEL[p.layer_case]}</em>`)
      .on("click", () => selectThread(p.thread_id, "panel"));
    markerLayer.addLayer(m);
    if (t && t.exemplar === "primary") {
      markerLayer.addLayer(L.marker([lat, lon], {
        icon: L.divIcon({ className: "", html: '<div style="font-size:16px;line-height:1;transform:translate(9px,-16px);color:#e0a800;text-shadow:0 0 2px #000">★</div>' }),
        interactive: false,
      }));
    }
  }
  renderLegend(counts);
}

function renderLegend(counts) {
  const evs = state.event === "all" ? D.manifest.events : D.manifest.events.filter((e) => e.key === state.event);
  const legend = $("#legend");
  legend.replaceChildren(...[
    el("h3", {}, "Mapped flooding"),
    ...evs.map((e) => el("div", { class: "row" }, el("span", { class: "swatch", style: `background:${e.color};opacity:.6` }), e.name)),
    state.event !== "all" ? el("div", { class: "row" }, el("span", { class: "swatch", style: `background:${evs[0].color}22;border:1px solid ${evs[0].color}66` }), "Area the satellite observed") : null,
    el("h3", { style: "margin-top:8px" }, "Markers"),
    ...Object.entries(CASE_LABEL).map(([k, v]) => el("div", { class: "row" }, el("span", { class: `case-swatch ${k}` }), v)),
    state.event !== "all" ? el("div", { class: "src" }, evs[0].layer_source) : null,
  ].filter(Boolean));
  $("#case-summary").replaceChildren(
    ...Object.entries(CASE_LABEL).map(([k, v]) => el("button", {
      class: "pill", type: "button", "aria-pressed": String(state.cases.has(k)),
      title: state.cases.has(k) ? "Click to hide these markers" : "Click to show these markers",
      onclick: () => { state.cases.has(k) ? state.cases.delete(k) : state.cases.add(k); renderMapLayers(); },
    }, el("span", { class: `case-swatch ${k}` }), `${counts[k]} ${v.toLowerCase()}`)),
  );
}

/* ---------------- Thread detail ---------------- */
function threadDetail(t) {
  const ev = D.byLabel[t.event_label];
  const posts = (D.postsByThread[t.thread_id] || []).slice().sort((a, b) => (a.post_type === "submission" ? -1 : b.post_type === "submission" ? 1 : a.created_utc - b.created_utc));
  const langs = [{ code: "en", name: "English" }, ...D.manifest.languages];
  const threadDefault = state.threadLang[t.thread_id] ?? "en";
  const langFor = (p) => state.postLang[p.id] ?? threadDefault;
  const langSelect = (value, onchange, includeNone = true) => el("select", { class: "lang-select", onchange: (e) => onchange(e.target.value) },
    includeNone ? el("option", { value: "none", selected: value === "none" }, "Original only") : null,
    ...langs.map((l) => el("option", { value: l.code, selected: value === l.code }, l.name)));
  const translationBlock = (p) => {
    const code = langFor(p);
    if (code === "none") return null;
    const name = langs.find((l) => l.code === code)?.name || code;
    if (code === "en") {
      if (!p.translation || p.src_lang === "en") return null;
      return el("div", { class: "en" }, el("span", { class: "label" }, "English · machine translation"), p.translation);
    }
    const table = langCache[code];
    if (!table) { if (table === undefined) loadLang(code); return el("div", { class: "en" }, el("span", { class: "label" }, `Loading ${name}…`)); }
    if (table[p.id] === null || p.src_lang === code) return el("div", { class: "en" }, el("span", { class: "label" }, `Already in ${name}`));
    return el("div", { class: "en" }, el("span", { class: "label" }, `${name} · machine translation`), table[p.id]);
  };
  const mapLocs = D.locations.features.filter((f) => f.properties.thread_id === t.thread_id).map((f) => f.properties);
  const caseFor = (name) => mapLocs.find((l) => l.location_name.toLowerCase() === name.toLowerCase())?.layer_case;

  const postList = el("ol", { class: "posts" }, posts.map((p) => el("li", { class: `post ${p.post_type}` },
    el("div", { class: "when" },
      el("span", {}, p.post_type === "submission" ? "Original post" : "Comment"),
      el("span", {}, fmtTime(p.created_utc) + " PHT"),
      p.edited ? el("span", { class: "badge", title: "Edited by its author after posting; this is the archived version" }, "edited") : null,
      el("a", { href: p.permalink, target: "_blank", rel: "noopener" }, "on Reddit ↗"),
      el("label", { class: "muted" }, "Translate: ",
        langSelect(langFor(p), (v) => { state.postLang[p.id] = v; rerenderSelected(); }))),
    p.title ? el("div", { class: "body" }, el("strong", {}, p.title)) : null,
    el("div", { class: "body" }, p.post_type === "submission" && p.title ? p.text.replace(p.title, "").trim() : p.text),
    translationBlock(p),
  )));

  return el("article", {},
    el("div", { class: "thread-head" },
      el("h2", {}, threadTitle(t)),
      t.title ? null : el("p", { class: "muted", style: "margin:0 0 4px;font-size:.85rem" }, "The opening post isn't in the archive; only comments are shown."),
      el("div", { class: "meta" },
        el("span", {}, el("span", { class: "event-dot", style: `background:${ev.color}` }), ev.name),
        el("span", {}, `r/${t.subreddit}`),
        el("span", {}, fmtDate(t.first_posted_utc)),
        el("span", {}, `${t.n_posts} posts`),
        t.exemplar === "primary" ? el("span", { class: "badge star" }, "★ key example") : null,
        t.featured ? el("span", { class: "badge" }, "infrastructure") : null)),
    el("div", { class: "locations" }, t.locations.map((l) => el("div", { class: "loc", style: `border-left-color:${ev.color}` },
      el("div", {}, el("span", { class: "name" }, l.name),
        l.granularity ? el("span", { class: "muted" }, ` · ${l.granularity}`) : null,
        caseFor(l.name) ? el("span", { class: "muted" }, " · ", el("span", { class: `case-swatch ${caseFor(l.name)}` }), " ", CASE_LABEL[caseFor(l.name)].toLowerCase()) : null),
      el("div", { class: "impact" }, [IMPACT_LABEL[l.impact_type] || l.impact_type, l.impact_description].filter(Boolean).join(": ")),
      l.evidence_quote ? el("blockquote", {}, `“${l.evidence_quote}”`) : null))),
    el("div", { class: "post-controls" },
      el("strong", {}, "Thread"),
      el("label", { class: "muted" }, "Translate all posts: ",
        langSelect(threadDefault, (v) => {
          state.threadLang[t.thread_id] = v;
          for (const p of posts) delete state.postLang[p.id];
          rerenderSelected();
        }))),
    postList);
}

async function loadLang(code) {
  if (langCache[code] !== undefined) return;
  langCache[code] = null;  // in flight
  try {
    langCache[code] = await fetch(`data/translations/${code}.json`).then((r) => r.json());
  } catch (e) {
    console.error(e);
    delete langCache[code];
  }
  rerenderSelected();
}

function showLanding() {
  state.selected = null;
  $("#panel").replaceChildren(...landingNodes.map((n) => n.cloneNode(true)));
  wireExemplars();
  $("#prominent-btn").setAttribute("aria-pressed", "true");
}

function wireExemplars() {
  $("#exemplar-list").replaceChildren(...D.threads.filter((t) => t.exemplar).map((t) =>
    el("li", {}, el("button", { "aria-current": String(t.thread_id === lastExemplar),
                               onclick: () => { lastExemplar = t.thread_id; selectThread(t.thread_id, "panel"); } },
      t.exemplar === "primary" ? "★ " : "", el("strong", {}, threadTitle(t)),
      el("div", { class: "meta" }, D.byLabel[t.event_label].name)))));
}

function selectThread(id, target) {
  state.selected = { id, target };
  if (target === "panel") $("#prominent-btn").setAttribute("aria-pressed", "false");
  rerenderSelected();
  document.querySelectorAll(".thread-card").forEach((c) => c.setAttribute("aria-current", c.dataset.id === id));
}
function rerenderSelected() {
  if (!state.selected) return;
  const t = D.threadById[state.selected.id];
  const panel = state.selected.target === "panel" ? $("#panel") : $("#thread-panel");
  panel.replaceChildren(threadDetail(t));
  panel.scrollTop = 0;
}

/* ---------------- Threads view ---------------- */
function renderThreadList() {
  const ev = $("#thread-event-select").value;
  const q = $("#thread-search").value.trim().toLowerCase();
  const featured = $("#featured-only").checked;
  const list = D.threads.filter((t) => {
    if (featured && !t.featured) return false;
    if (ev !== "all" && D.byLabel[t.event_label].key !== ev) return false;
    if (!q) return true;
    if ((t.title || "").toLowerCase().includes(q)) return true;
    return (D.postsByThread[t.thread_id] || []).some((p) => p.text.toLowerCase().includes(q) || (p.translation || "").toLowerCase().includes(q));
  });
  $("#thread-count").textContent = `${list.length} of ${D.threads.length} threads`;
  $("#thread-list").replaceChildren(...list.map((t) => {
    const e = D.byLabel[t.event_label];
    const first = (D.postsByThread[t.thread_id] || [])[0];
    const snippet = (first?.translation || first?.text || "").slice(0, 220);
    return el("li", {}, el("button", { class: "thread-card", "data-id": t.thread_id, onclick: () => selectThread(t.thread_id, "thread-panel") },
      el("div", { class: "title" }, t.exemplar === "primary" ? "★ " : "", threadTitle(t)),
      el("div", { class: "meta" }, el("span", {}, el("span", { class: "event-dot", style: `background:${e.color}` }), e.name),
        el("span", {}, `r/${t.subreddit}`), el("span", {}, `${t.n_posts} posts`), t.featured ? el("span", { class: "badge" }, "infrastructure") : null),
      el("div", { class: "snippet" }, snippet)));
  }));
}

/* ---------------- Method view ---------------- */
function renderFunnel() {
  const stages = [
    ["raw_posts", "Posts collected"], ["clean_posts", "After cleaning"], ["threads", "Threads"],
    ["gazetteer_flagged_threads", "Threads naming a place"], ["llm_sampled_threads", "Sampled for LLM"],
    ["llm_location_confirmed_threads", "Place confirmed"], ["flood_relevant_threads", "Flood impact described"],
    ["infrastructure_threads", "Names specific infrastructure"], ["published_posts", "Posts shown here"],
  ];
  const evs = D.manifest.events;
  const n = (v) => (v === undefined ? "–" : v.toLocaleString("en-US"));
  $("#funnel-table").replaceChildren(
    el("thead", {}, el("tr", {}, el("th", {}, "Stage"), ...evs.map((e) => el("th", {}, `${e.name.split(" ")[0]} ${e.name.slice(-4)}`)))),
    el("tbody", {}, stages.map(([k, label]) => el("tr", {}, el("td", {}, label), ...evs.map((e) => el("td", {}, n(D.funnel[e.label]?.[k])))))));
  $("#radius-note").textContent = "about 3 km for roads, bridges and barangays, 8 km for cities and municipalities, 25 km for provinces and islands";
  if (REPO_URL) $("#removal-contact").replaceChildren("open an issue at ", el("a", { href: `${REPO_URL}/issues` }, REPO_URL.replace("https://", "")));
  $("#footer-version").textContent = `Data bundle ${D.manifest.bundle} · layers ${D.manifest.layers}`;
}

/* ---------------- Wiring ---------------- */
function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function setupTabs() {
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(".tabs button").forEach((x) => x.setAttribute("aria-selected", x === b));
    document.querySelectorAll(".view").forEach((v) => { v.hidden = v.id !== `view-${b.dataset.view}`; });
    if (b.dataset.view === "map") map.invalidateSize();
  }));
}

function fillEventSelect(sel) {
  sel.replaceChildren(el("option", { value: "all" }, "All four typhoons"),
    ...D.manifest.events.map((e) => el("option", { value: e.key }, e.name)));
}

load().then((data) => {
  D = data;
  setupTabs();
  fillEventSelect($("#event-select"));
  fillEventSelect($("#thread-event-select"));
  $("#event-select").addEventListener("change", (e) => { state.event = e.target.value; renderMapLayers(); fitToEvent(); });
  ["#thread-event-select", "#featured-only"].forEach((s) => $(s).addEventListener("change", renderThreadList));
  let timer;
  $("#thread-search").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(renderThreadList, 200); });

  landingNodes = [...$("#panel").childNodes].map((n) => n.cloneNode(true));
  wireExemplars();
  $("#prominent-btn").addEventListener("click", showLanding);

  buildMap();
  renderThreadList();
  renderFunnel();
}).catch((err) => {
  document.querySelector("main").prepend(el("p", { class: "panel" }, `Could not load data: ${err.message}`));
  console.error(err);
});
