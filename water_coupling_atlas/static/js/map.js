// Maps of sites. Plotly is loaded only when a map is first shown (it is the one large
// file), and every colour comes from the stylesheet's tokens, so maps follow the theme.
// State outlines are bundled (static/vendor/topojson): nothing is fetched from elsewhere.

const PLOTLY = "/static/vendor/plotly-4.3.0.min.js";
let loading = null;

export function loadPlotly() {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  loading ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = PLOTLY;
    s.onload = () => resolve(window.Plotly);
    s.onerror = () => {
      loading = null;
      reject(new Error("The map library didn't load."));
    };
    document.head.append(s);
  });
  return loading;
}

// Plotly reads a few HTML-like tags in hover text; data (site names) must never be one.
export function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

export function token(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Redraw maps when the theme changes (the toggle, or the OS setting).
const listeners = new Set();
export function onThemeChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
document.addEventListener("themechange", () => listeners.forEach((fn) => fn()));
window
  .matchMedia("(prefers-color-scheme: dark)")
  .addEventListener("change", () => listeners.forEach((fn) => fn()));

function baseLayout() {
  const border = token("--map-border");
  return {
    margin: { l: 0, r: 0, t: 0, b: 0 },
    paper_bgcolor: "rgba(0,0,0,0)",
    showlegend: false,
    dragmode: false,
    font: { family: token("--font"), color: token("--text") },
    hoverlabel: {
      bgcolor: token("--surface"),
      bordercolor: token("--border-strong"),
      font: { family: token("--font"), color: token("--text"), size: 13 },
      align: "left",
    },
    geo: {
      scope: "usa",
      projection: { type: "albers usa" },
      resolution: 50,
      bgcolor: "rgba(0,0,0,0)",
      showland: true,
      landcolor: token("--map-land"),
      showlakes: true,
      lakecolor: token("--map-water"),
      showsubunits: true,
      subunitcolor: border,
      subunitwidth: 0.7,
      showcountries: true,
      countrycolor: border,
      countrywidth: 0.7,
      showcoastlines: true,
      coastlinecolor: border,
      coastlinewidth: 0.7,
      showframe: false,
    },
  };
}

const CONFIG = {
  displayModeBar: false,
  responsive: true,
  scrollZoom: false,
  topojsonURL: "/static/vendor/topojson/",
};

// Plotly's `responsive` follows the window only. A map whose box changes size for
// another reason (the builder switching between one and two columns) is resized here.
const watched = new WeakSet();
function followSize(el, Plotly) {
  if (watched.has(el) || !window.ResizeObserver) return;
  watched.add(el);
  let frame = 0;
  new ResizeObserver(() => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      if (!el.isConnected || !el.data || !el.offsetWidth) return;
      if (el._reframe) el._reframe(); // a map framed on a box fits the box to its new shape
      else Plotly.Plots.resize(el);
    });
  }).observe(el);
}

// Sites as dots: one colour (one series), a ring in the surface colour so overlapping
// dots stay distinct, and the details on hover. `sites` is column-by-column.
export async function drawSites(el, sites, { label = (i) => "" } = {}) {
  const Plotly = await loadPlotly();
  const n = sites.site_id?.length ?? 0;
  const text = new Array(n);
  for (let i = 0; i < n; i++) text[i] = label(i);
  const trace = {
    type: "scattergeo",
    mode: "markers",
    lon: sites.lon,
    lat: sites.lat,
    text,
    hovertemplate: "%{text}<extra></extra>",
    marker: {
      size: n > 2000 ? 6 : n > 500 ? 8 : 10,
      color: token("--map-point"),
      opacity: 0.9,
      line: { color: token("--surface"), width: n > 2000 ? 0.8 : 1.5 },
    },
  };
  await Plotly.react(el, [trace], baseLayout(), CONFIG);
  followSize(el, Plotly);
}

export function clearMap(el) {
  if (window.Plotly && el) window.Plotly.purge(el);
}

// ---------------------------------------------------------------------------------------
// The Explore map: sites coloured by a metric, over the HUC-2 region outlines.

// One hue, light to dark (the palette's blue ramp, steps 200-700). In dark mode the ramp
// runs from step 600 to 100, so high values are always the prominent end.
const RAMP = [
  "#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced",
  "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e",
];

export function rampStops() {
  return token("--viz-dark") === "1" ? RAMP.slice(0, 11).reverse() : RAMP.slice(2);
}

function rgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [n >> 16, (n >> 8) & 255, n & 255];
}

export function alpha(hex, a) {
  return `rgba(${rgb(hex).join(",")},${a})`;
}

// t in [0, 1] -> a colour on the ramp
export function rampColor(t, stops = rampStops()) {
  const x = Math.min(1, Math.max(0, t)) * (stops.length - 1);
  const i = Math.min(stops.length - 2, Math.floor(x));
  const a = rgb(stops[i]);
  const b = rgb(stops[i + 1]);
  return `rgb(${a.map((v, k) => Math.round(v + (b[k] - v) * (x - i))).join(",")})`;
}

// The HUC-2 outlines (built by scripts/build_regions.py), fetched once.
let regions = null;
export function loadRegions() {
  regions ??= fetch("/static/data/huc2.json")
    .then((r) => {
      if (!r.ok) throw new Error("The region outlines didn't load.");
      return r.json();
    })
    .then((d) => d.regions)
    .catch((e) => {
      regions = null;
      throw e;
    });
  return regions;
}

function ringsTrace(list, extra) {
  const lon = [];
  const lat = [];
  for (const r of list) {
    for (const ring of r.rings) {
      for (const [x, y] of ring) {
        lon.push(x);
        lat.push(y);
      }
      lon.push(null);
      lat.push(null);
    }
  }
  return { type: "scattergeo", mode: "lines", lon, lat, hoverinfo: "skip", ...extra };
}

// Where a region or a set of sites is: [lon0, lon1, lat0, lat1]. Alaska's Aleutians
// cross 180 degrees; the east-of-180 bits are left out so the box stays sensible.
export function regionBounds(region) {
  let b = null;
  for (const ring of region.rings) {
    for (const [x, y] of ring) {
      if (x > 0) continue;
      b = b ? [Math.min(b[0], x), Math.max(b[1], x), Math.min(b[2], y), Math.max(b[3], y)] : [x, x, y, y];
    }
  }
  return b;
}

// Is a point on the US map projection (lower 48, Alaska and Hawaii insets)? Puerto Rico,
// the Virgin Islands and the Pacific islands are not, so the page says how many are missing.
export function onUsMap(lon, lat) {
  if (lat >= 24 && lat <= 50 && lon >= -125.5 && lon <= -66.5) return true; // lower 48
  if (lat >= 51 && (lon <= -129 || lon >= 172)) return true; // Alaska
  return lat >= 18.5 && lat <= 22.5 && lon >= -161 && lon <= -154; // Hawaii
}

// A box around `bounds`, widened or heightened to the map's own shape (`ratio` = width
// / height), so the map fills its frame instead of leaving blank strips at the sides.
function frameGeo(bounds, ratio) {
  if (!bounds) return { scope: "usa", projection: { type: "albers usa" } };
  let [x0, x1, y0, y1] = bounds;
  const cx = (x0 + x1) / 2;
  const cy = (y0 + y1) / 2;
  const shrink = Math.cos((cy * Math.PI) / 180); // a degree of longitude is shorter up north
  let w = Math.max(x1 - x0, 5) * 1.16;
  let h = Math.max(y1 - y0, 3.2) * 1.16;
  if (ratio > 0) {
    if ((w * shrink) / h < ratio) w = (ratio * h) / shrink;
    else h = (w * shrink) / ratio;
  }
  [x0, x1, y0, y1] = [cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2];
  return {
    scope: "north america",
    projection: {
      type: "albers",
      parallels: [y0 + h / 6, y1 - h / 6],
      rotation: { lon: cx },
    },
    lonaxis: { range: [x0, x1] },
    lataxis: { range: [y0, y1] },
  };
}

// Draw the map. `points` has lon, lat, ids and hover text, one entry per site; each group
// draws some of them ({ idx, color (one, or one per site), empty }) in the order given,
// so the last group sits on top. `outlines` are the regions to draw, `shaded` the codes
// to fill lightly, `selected` the one region the page is focused on, and `bounds` frames
// the map on a box (null: the whole country). Clicking a site calls onSite(id).
//
// Draws never overlap: Plotly fails if a second draw starts while the first is still
// loading the map outlines, so a draw asked for meanwhile waits, and only the latest runs.
export function drawMetricMap(el, spec) {
  el._next = spec;
  el._busy ??= (async () => {
    try {
      while (el._next) {
        const s = el._next;
        el._next = null;
        await renderMetricMap(el, s);
      }
    } finally {
      el._busy = null;
    }
  })();
  return el._busy;
}

async function renderMetricMap(el, spec) {
  const { points, groups, outlines = [], shaded = [], selected = null, bounds = null, onSite = null } = spec;
  const Plotly = await loadPlotly();
  const n = points.lon.length;
  const traces = [];
  const line = token("--map-region");
  const accent = token("--accent");
  if (outlines.length) {
    const fill = outlines.filter((r) => shaded.includes(r.huc2) && r.huc2 !== selected);
    if (fill.length) {
      traces.push(ringsTrace(fill, { fill: "toself", fillcolor: alpha(line, 0.16), line: { width: 0 } }));
    }
    const sel = outlines.filter((r) => r.huc2 === selected);
    if (sel.length) {
      traces.push(ringsTrace(sel, { fill: "toself", fillcolor: alpha(accent, 0.08), line: { width: 0 } }));
    }
    traces.push(ringsTrace(outlines, { line: { color: line, width: 0.8 } }));
    if (sel.length) traces.push(ringsTrace(sel, { line: { color: accent, width: 1.6 } }));
    traces.push({
      type: "scattergeo",
      mode: "text",
      lon: outlines.map((r) => r.label[0]),
      lat: outlines.map((r) => r.label[1]),
      text: outlines.map((r) => r.huc2),
      textfont: { family: token("--font"), size: 11, color: token("--text-3") },
      hoverinfo: "skip",
    });
  }
  const size = n > 2000 ? 6 : n > 500 ? 8 : n > 60 ? 10 : 13;
  const ring = token("--surface");
  for (const g of groups) {
    if (!g.idx.length) continue;
    const pick = (a) => g.idx.map((i) => a[i]);
    traces.push({
      type: "scattergeo",
      mode: "markers",
      lon: pick(points.lon),
      lat: pick(points.lat),
      text: pick(points.text),
      customdata: pick(points.ids),
      hovertemplate: "%{text}<extra></extra>",
      marker: g.empty
        ? { size: size * 0.75, symbol: "circle-open", color: g.color, line: { width: 1.5 } }
        : {
            size,
            color: Array.isArray(g.color) ? pick(g.color) : g.color,
            opacity: 1,
            line: { color: ring, width: n > 2000 ? 0.6 : 1 },
          },
    });
  }
  const layout = baseLayout();
  Object.assign(layout.geo, frameGeo(bounds, el.offsetWidth / el.offsetHeight));
  layout.geo.subunitwidth = 0.5; // states quieter than the region lines
  el._reframe = bounds ? () => drawMetricMap(el, el._next || spec) : null;
  await Plotly.react(el, traces, layout, CONFIG);
  followSize(el, Plotly);
  el._onSite = onSite;
  if (!el._clicks) {
    el._clicks = true;
    el.on("plotly_click", (ev) => {
      const id = ev?.points?.[0]?.customdata;
      if (id && el._onSite) el._onSite(id);
    });
  }
}
