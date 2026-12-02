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
      if (el.isConnected && el.data && el.offsetWidth) Plotly.Plots.resize(el);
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
