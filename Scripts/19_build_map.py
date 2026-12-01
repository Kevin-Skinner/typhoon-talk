"""
19_build_map.py — Interactive Folium map of flood-relevant infrastructure mentions.

Reads:
  - data/map_locations.parquet (geocoded location-thread pairs)
  - data/reddit.duckdb / infra_flood_threads (thread metadata; thread_text only
    if a versioned override is not provided)
  - Optional versioned overrides (preferred when set):
      data/infra_flood_threads_text_<VERSION>.parquet
      data/thread_translations_<VERSION>.json
  - Otherwise falls back to data/thread_translations.json

Output:
  - data/flood_map.html (when VERSION is None)
  - data/flood_map_<VERSION>.html (when VERSION is set)

Set VERSION below to switch between original and reformatted thread display.
"""

from pathlib import Path
import pandas as pd
import duckdb
import folium
from folium.plugins import MarkerCluster, GroupedLayerControl
import html
import json

# ── Version selector ───────────────────────────────────────────────────────────
# Set to None for the original (canonical thread_text + translations).
# Set to a date string to use the versioned reformatted artifacts produced by
# Scripts/20_rebuild_thread_text.py. Output filename is suffixed accordingly.
VERSION: str | None = "2026-04-26"

# ── Load data ──────────────────────────────────────────────────────────────────

locs_path = (
    Path(f'data/map_locations_{VERSION}.parquet') if VERSION
    else Path('data/map_locations.parquet')
)
if VERSION and not locs_path.exists():
    print(f"WARNING: {locs_path} not found — falling back to canonical map_locations")
    locs_path = Path('data/map_locations.parquet')
locs = pd.read_parquet(locs_path)
print(f"Using map_locations from {locs_path}")

con = duckdb.connect('data/reddit.duckdb', read_only=True)
threads = con.execute("""
    SELECT thread_index, thread_id, thread_text, event_label,
           subreddit, first_posted_date
    FROM infra_flood_threads
""").df()
con.close()

# Override thread_text from versioned parquet, if present
if VERSION:
    text_override_path = Path(f'data/infra_flood_threads_text_{VERSION}.parquet')
    if text_override_path.exists():
        text_override = pd.read_parquet(text_override_path)
        threads = threads.drop(columns=['thread_text']).merge(
            text_override, on='thread_index', how='left'
        )
        print(f"Using versioned thread_text from {text_override_path}")
    else:
        print(f"WARNING: VERSION={VERSION} set but {text_override_path} not found — "
              f"falling back to DB thread_text")

# Translations: prefer versioned file when VERSION set
trans_path = (
    Path(f'data/thread_translations_{VERSION}.json') if VERSION
    else Path('data/thread_translations.json')
)
if VERSION and not trans_path.exists():
    print(f"WARNING: {trans_path} not found — falling back to canonical translations")
    trans_path = Path('data/thread_translations.json')
with open(trans_path) as f:
    translations = json.load(f)
print(f"Using translations from {trans_path}")

# Merge thread text into locations
locs = locs.merge(
    threads[['thread_id', 'thread_text']],
    on='thread_id', how='left'
)

print(f"Map points: {len(locs)}, unique coords: {locs.groupby(['lat','lon']).ngroups}")

# ── Event colors ───────────────────────────────────────────────────────────────

EVENT_COLORS = {
    'Typhoon Yolanda (Haiyan)': '#e41a1c',          # red
    'Typhoon Odette (Rai)': '#377eb8',               # blue
    'Typhoon Kristine (Trami)': '#4daf4a',           # green
    'Typhoon Rolly/Ulysses (Goni/Vamco)': '#ff7f00', # orange
}

EVENT_SHORT = {
    'Typhoon Yolanda (Haiyan)': 'Yolanda',
    'Typhoon Odette (Rai)': 'Odette',
    'Typhoon Kristine (Trami)': 'Kristine',
    'Typhoon Rolly/Ulysses (Goni/Vamco)': 'Rolly/Ulysses',
}

# ── Build map ──────────────────────────────────────────────────────────────────

# Center on Philippines
m = folium.Map(
    location=[12.5, 122.5],
    zoom_start=6,
    tiles='CartoDB positron',
    width='100%',
    height='100%',
)

# Primary example thread indexes (best exemplars of infrastructure accessibility thesis)
PRIMARY_EXAMPLES = {63, 74, 102, 61, 64}

# Create one FeatureGroup per event for layer control filtering
event_groups = {}
for event_label in sorted(EVENT_COLORS.keys()):
    short = EVENT_SHORT[event_label]
    fg = folium.FeatureGroup(name=short, show=True)
    event_groups[event_label] = fg
    fg.add_to(m)

# Feature group for primary examples (star markers)
primary_fg = folium.FeatureGroup(name='Primary Examples', show=True)
primary_fg.add_to(m)

# Group locations by (lat, lon, thread_id) to combine multiple locations per marker
# Actually group by (thread_index, lat, lon) - multiple location names at same point in same thread
for (thread_idx, lat, lon), group in locs.groupby(['thread_index', 'lat', 'lon']):
    row = group.iloc[0]
    event = row['event_label']
    color = EVENT_COLORS.get(event, '#999999')
    short_event = EVENT_SHORT.get(event, event)
    date = row['first_posted_date']
    subreddit = row['subreddit']

    # Build location list for this marker
    loc_names = group['location_name'].unique()
    impacts = []
    for _, lr in group.iterrows():
        impact_str = f"<b>{html.escape(lr['location_name'])}</b>"
        if lr.get('impact_type'):
            impact_str += f" — {html.escape(str(lr['impact_type']))}"
        if lr.get('impact_description'):
            impact_str += f": {html.escape(str(lr['impact_description']))}"
        impacts.append(impact_str)

    # Thread text and translation
    thread_text = row.get('thread_text', '') or ''
    thread_text_html = html.escape(thread_text).replace('\n', '<br>')

    translated_text = translations.get(str(int(thread_idx)), '')
    translated_text_html = html.escape(translated_text).replace('\n', '<br>')

    # Unique ID for toggle state per marker
    uid = f"t{int(thread_idx)}_{int(lat*1000)}_{int(lon*1000)}"

    popup_html = f"""
    <div style="width:450px; max-height:500px; overflow-y:auto; font-family: system-ui, sans-serif; font-size:13px;">
        <div style="border-bottom: 2px solid {color}; padding-bottom:8px; margin-bottom:8px;">
            <b style="font-size:15px;">Thread {int(thread_idx)}</b>
            <span style="background:{color}; color:white; padding:2px 8px; border-radius:3px; margin-left:8px; font-size:12px;">{short_event}</span>
            <br>
            <span style="color:#666;">r/{html.escape(subreddit)} · {date}</span>
        </div>
        <div style="margin-bottom:8px;">
            <b>Flood impacts:</b><br>
            {'<br>'.join(impacts)}
        </div>
        <details>
            <summary style="cursor:pointer; color:#0066cc; font-weight:bold;">Show thread content</summary>
            <div style="margin-top:6px; margin-bottom:6px;">
                <label style="cursor:pointer; font-size:12px; user-select:none;">
                    <input type="checkbox" onchange="
                        var sb = document.getElementById('sb_{uid}');
                        var og = document.getElementById('og_{uid}');
                        var wrap = this.closest('.leaflet-popup-content');
                        if(this.checked) {{ sb.style.display='flex'; og.style.display='none'; if(wrap) wrap.style.width='850px'; }}
                        else {{ sb.style.display='none'; og.style.display='block'; if(wrap) wrap.style.width='450px'; }}
                    "> Show English translation (side-by-side)
                </label>
            </div>
            <div id="og_{uid}" style="display:block;">
                <div style="padding:8px; background:#f5f5f5; border-radius:4px;
                            max-height:300px; overflow-y:auto; font-size:12px; line-height:1.5; white-space:pre-wrap;
                            font-family: ui-monospace, 'SF Mono', Menlo, Consolas, monospace;">
                    {thread_text_html}
                </div>
            </div>
            <div id="sb_{uid}" style="display:none; flex-direction:row; gap:6px;">
                <div style="flex:1; padding:8px; background:#f5f5f5; border-radius:4px;
                            max-height:300px; overflow-y:auto; font-size:11px; line-height:1.4; white-space:pre-wrap;
                            font-family: ui-monospace, 'SF Mono', Menlo, Consolas, monospace;">
                    <div style="font-weight:bold; margin-bottom:4px; color:#666; font-family: system-ui, sans-serif;">Original</div>
                    {thread_text_html}
                </div>
                <div style="flex:1; padding:8px; background:#eef6ff; border-radius:4px;
                            max-height:300px; overflow-y:auto; font-size:11px; line-height:1.4; white-space:pre-wrap;
                            font-family: ui-monospace, 'SF Mono', Menlo, Consolas, monospace;">
                    <div style="font-weight:bold; margin-bottom:4px; color:#336; font-family: system-ui, sans-serif;">English Translation</div>
                    {translated_text_html}
                </div>
            </div>
        </details>
    </div>
    """

    popup = folium.Popup(popup_html, max_width=900)

    # Tooltip for hover
    tooltip = f"Thread {int(thread_idx)}: {', '.join(loc_names)} ({short_event})"

    marker_class = f"thread-marker thread-{int(thread_idx)}"
    marker = folium.CircleMarker(
        location=[lat, lon],
        radius=8,
        color=color,
        fill=True,
        fill_color=color,
        fill_opacity=0.7,
        weight=2,
        popup=popup,
        tooltip=tooltip,
        class_name=marker_class,
    )
    marker.add_to(event_groups[event])

    # Add star marker for primary examples
    if int(thread_idx) in PRIMARY_EXAMPLES:
        star_icon = folium.DivIcon(
            html='<div style="font-size:22px; color:#FFD700; text-shadow: 0 0 3px #000, 0 0 3px #000; line-height:22px;">&#9733;</div>',
            icon_size=(22, 22),
            icon_anchor=(11, 11),
            class_name=marker_class,
        )
        star_popup = folium.Popup(popup_html, max_width=500)
        star_marker = folium.Marker(
            location=[lat, lon],
            icon=star_icon,
            popup=star_popup,
            tooltip=f"PRIMARY — {tooltip}",
        )
        star_marker.add_to(primary_fg)

# Layer control for event filtering
folium.LayerControl(collapsed=False).add_to(m)

# ── Title overlay ──────────────────────────────────────────────────────────────

title_html = """
<div style="position:fixed; top:10px; left:60px; z-index:1000;
            background:white; padding:12px 18px; border-radius:8px;
            box-shadow:0 2px 6px rgba(0,0,0,0.3); font-family:system-ui,sans-serif;">
    <b style="font-size:16px;">Philippine Flood Infrastructure Mentions</b><br>
    <span style="font-size:12px; color:#666;">35 Reddit threads · 126 location-impact pairs · 4 typhoon events</span>
</div>
"""
m.get_root().html.add_child(folium.Element(title_html))

# ── Legend ─────────────────────────────────────────────────────────────────────

legend_items = ''.join(
    f'<div style="margin:3px 0;"><span style="display:inline-block;width:12px;height:12px;'
    f'border-radius:50%;background:{color};margin-right:6px;"></span>{EVENT_SHORT[ev]}</div>'
    for ev, color in EVENT_COLORS.items()
)

legend_html = f"""
<div style="position:fixed; bottom:30px; left:10px; z-index:1000;
            background:white; padding:10px 14px; border-radius:8px;
            box-shadow:0 2px 6px rgba(0,0,0,0.3); font-family:system-ui,sans-serif; font-size:13px;">
    <b>Events</b><br>
    {legend_items}
    <div style="margin-top:6px; border-top:1px solid #ddd; padding-top:6px;">
        <span style="color:#FFD700; text-shadow:0 0 2px #000; font-size:16px; vertical-align:middle;">&#9733;</span>
        <span style="vertical-align:middle; margin-left:4px;">Primary Example</span>
    </div>
</div>
"""
m.get_root().html.add_child(folium.Element(legend_html))

# ── Hover-fade-others script ───────────────────────────────────────────────────
# When the cursor is over a marker tagged `thread-N`, fade every marker that
# does NOT belong to the same thread to ~50% opacity, so a single thread's
# markers visually pop out across the map. Uses event delegation on document
# so it survives Leaflet's pan/zoom redraws of SVG paths.

hover_js = """
<script>
(function() {
    var FADE_OPACITY = '0.5';

    function getThreadFromEl(el) {
        if (!el || !el.classList) return null;
        for (var i = 0; i < el.classList.length; i++) {
            var m = el.classList[i].match(/^thread-(\\d+)$/);
            if (m) return m[1];
        }
        return null;
    }
    function getThreadMarker(el) {
        while (el && el.classList) {
            if (el.classList.contains('thread-marker')) return el;
            el = el.parentElement;
        }
        return null;
    }

    var hovered = null;

    function fadeOthers(threadNum) {
        var all = document.querySelectorAll('.thread-marker');
        for (var i = 0; i < all.length; i++) {
            var t = getThreadFromEl(all[i]);
            all[i].style.opacity = (t === threadNum) ? '' : FADE_OPACITY;
        }
    }
    function clearFade() {
        var all = document.querySelectorAll('.thread-marker');
        for (var i = 0; i < all.length; i++) all[i].style.opacity = '';
    }

    document.addEventListener('mouseover', function(e) {
        var marker = getThreadMarker(e.target);
        if (!marker) return;
        var t = getThreadFromEl(marker);
        if (!t || t === hovered) return;
        hovered = t;
        fadeOthers(t);
    });

    document.addEventListener('mouseout', function(e) {
        var marker = getThreadMarker(e.target);
        if (!marker) return;
        var newMarker = getThreadMarker(e.relatedTarget);
        if (newMarker === marker) return;
        var newThread = newMarker ? getThreadFromEl(newMarker) : null;
        if (newThread === hovered) return;
        hovered = null;
        clearFade();
    });
})();
</script>
"""
m.get_root().html.add_child(folium.Element(hover_js))

# ── Save ───────────────────────────────────────────────────────────────────────

out_path = Path(f'data/flood_map_{VERSION}.html') if VERSION else Path('data/flood_map.html')
if out_path.exists() and VERSION:
    raise SystemExit(
        f"Refusing to overwrite {out_path}. "
        f"Bump VERSION at the top of this script or remove the file deliberately."
    )
m.save(str(out_path))
import os
size = os.path.getsize(out_path)
print(f"Saved {out_path} ({size/1024:.0f} KB)")
