// Explore: a built study's results for any period, region and measure, seven ways: a map;
// one measure against another (Compare); a measure's spread by region or state (Spread);
// season against season, through the year, and every pair in every period (Seasons); when
// the data overlap (Coverage); what the land and water use upstream go with (Watershed);
// and a table. Plus a page for each site. Everything chosen is kept in the address (after
// the "?"), so a view can be bookmarked or shared and comes back as it was. Each chart can
// be saved as a figure in the research's style (figure.js).

import { api } from "./api.js";
import { drawPeriods, drawScatter, drawSeries, purge, seriesColors, seriesLog } from "./charts.js";
import { FIGURE_COLOURS, downloadFigure, gradient, hasColourScale, researchCmap, slug, withColours } from "./figure.js";
import { count, date, inSentence, plural, value } from "./format.js";
import {
  drawMetricMap,
  esc,
  loadRegions,
  onThemeChange,
  onUsMap,
  rampColor,
  rampStops,
  regionBounds,
  token,
} from "./map.js";
import { drawCompare, drawCoverage, drawPairs, drawProfile, drawSpread } from "./plots.js";
import {
  aboveLine,
  allPositive,
  boxStats,
  missing,
  quantile,
  sortedValues,
  spearman,
  spearmanInterval,
  wantsLog,
} from "./stats.js";
import { toast } from "./ui.js";

const VIEWS = ["map", "compare", "spread", "seasons", "coverage", "watershed", "table"];
const BASINS = ["all", "ref", "other"];
const GROUPS = { region: ["region", "regions"], subregion: ["subregion", "subregions"], state: ["state", "states"] };
// A measure's key is its metric then the variable (median_streamflow) or, for a pair, the
// driver (nmi_streamflow). Longer prefixes first: "paired_days_" before "days_".
const PAIR_PREFIXES = ["paired_days_", "nmi_fd_", "nmi_p_", "nmi_", "mi_"];
const PAIR_KIND = { nmi: "nmi", mi: "nmi", nmi_fd: "nmi", nmi_p: "p", paired_days: "days" };

const SEASONS = [
  ["full", "Full record"],
  ["spring", "Spring"],
  ["summer", "Summer"],
  ["fall", "Fall"],
  ["winter", "Winter"],
];
const TICKS = {
  full: "Full",
  spring: "Spr",
  summer: "Sum",
  fall: "Fall",
  winter: "Win",
  january: "Jan",
  february: "Feb",
  march: "Mar",
  april: "Apr",
  may: "May",
  june: "Jun",
  july: "Jul",
  august: "Aug",
  september: "Sep",
  october: "Oct",
  november: "Nov",
  december: "Dec",
};
// On a narrow screen: one letter per month.
const TINY = {
  full: "All",
  spring: "Sp",
  summer: "Su",
  fall: "Fa",
  winter: "Wi",
  ...Object.fromEntries(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"].map((m) => [m, m[0].toUpperCase()]),
  ),
};
const MAX_ROWS = 200;

// "+0.34", "−0.33" (a true minus sign)
function signed(v) {
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}`;
}

// A watershed factor's value in words: "75.1% of basin", "0.12 per km²".
function factorText(f, v) {
  if (missing(v)) return "no value";
  const s = v === 0 ? "0" : value(v);
  if (f.unit.startsWith("% ")) return `${s}% ${f.unit.slice(2)}`;
  return f.unit ? `${s} ${f.unit}` : s;
}

// The Figure menu's colour scale, remembered between visits ("screen" until changed).
const FIGURE_COLOUR_KEY = "wca.figureColour";
function savedFigureColour() {
  try {
    const k = localStorage.getItem(FIGURE_COLOUR_KEY);
    if (FIGURE_COLOURS.some((c) => c.key === k)) return k;
  } catch {
    /* no storage */
  }
  return "screen";
}

// Colours from the 5th to the 95th percentile of `sorted` (log when a level spans more
// than 20 times), as the map and Compare colour sites; and the legend that goes with it.
function colourScale(sorted, { level = true, title = "" } = {}) {
  const lo = quantile(sorted, 0.05);
  const hi = quantile(sorted, 0.95);
  const log = level && sorted.length > 0 && sorted[0] > 0 && hi / lo > 20;
  const f = (v) => (log ? Math.log10(v) : v);
  const span = f(hi) - f(lo);
  const stops = rampStops();
  return {
    lo,
    hi,
    log,
    stops,
    at: (v) => rampColor(span > 0 ? (f(v) - f(lo)) / span : 0.5, stops),
    mid: log ? 10 ** ((Math.log10(lo) + Math.log10(hi)) / 2) : (lo + hi) / 2,
    title: `${title}${log ? ", log scale" : ""}`,
  };
}

// Every measure the table has for one response, in plain words. `main` ones are chips;
// the rest sit under "More".
export function catalog(vars, response, columns = null) {
  const R = vars.find((v) => v.key === response) || vars[0];
  if (!R) return [];
  const r = inSentence(R.label);
  const drivers = vars.filter((v) => v.key !== R.key);
  const out = [];
  const pair = (d, metric, kind, label, name, formal, unit = "", main = false, sym = "") =>
    out.push({ key: `${metric}_${d.key}`, metric, kind, driver: d.key, label, name, formal, unit, main, sym });
  const single = (v, metric, kind, label, name, formal, unit, main = false) =>
    out.push({ key: `${metric}_${v.key}`, metric, kind, variable: v.key, label, name, formal, unit, main });

  for (const d of drivers) {
    const dl = inSentence(d.label);
    pair(d, "nmi", "nmi", `How much ${dl} explains ${r}`, `of ${r} explained by ${dl}`,
      `Normalized mutual information U(${R.label} | ${d.label}), bias-corrected: 0 means no more shared information than ${dl} shuffled across the days; 1 means ${dl} fully determines ${r} (at 16-bin resolution). U still rises with the number of paired days, so compare sites and periods with similar records.`,
      "", true, `Normalized MI, U(${R.label} | ${d.label})`);
  }
  for (const v of vars) {
    single(v, "median", "level", `Median ${inSentence(v.label)}`, `median ${inSentence(v.label)}`,
      "The median of the daily values in the period.", v.unit, true);
  }
  for (const d of drivers) {
    const dl = inSentence(d.label);
    pair(d, "mi", "nmi", `Mutual information, ${dl} and ${r}`, "mutual information (nats)",
      `Kraskov k-nearest-neighbour (k = 3) estimate of the mutual information I(${d.label}; ${R.label}), in nats; with streamflow and nitrate, the research's I(Q;C).`,
      "nats", false, `Mutual information, I(${d.label}; ${R.label})`);
    pair(d, "nmi_fd", "nmi", `How much ${dl} explains ${r}, uncorrected`, "uncorrected normalized MI",
      `U(${R.label} | ${d.label}) from Freedman-Diaconis histograms, without the bias correction: for comparison only, as its bins narrow with record length.`,
      "", false, `Normalized MI, U(${R.label} | ${d.label}), uncorrected`);
    pair(d, "nmi_p", "p", `Permutation p-value, ${dl} and ${r}`, "permutation p-value",
      `The share of 100 shuffles of ${dl} across the days (plus the days as observed) that share at least as much information with ${r}. Shuffling ignores that each day is like the one before, so it overstates significance; it cannot go below 0.0099, and it isn't adjusted for testing many sites and periods.`,
      "", false, `Permutation p-value, U(${R.label} | ${d.label})`);
    pair(d, "paired_days", "days", `Days with both ${r} and ${dl}`, "days with both",
      "Days in the period on which both have a value.", "days");
  }
  for (const v of vars) {
    const vl = inSentence(v.label);
    single(v, "mean", "level", `Mean ${vl}`, `mean ${vl}`, "The mean of the daily values in the period.", v.unit);
    single(v, "days", "days", `Days with ${vl}`, `days with ${vl}`, "Days in the period with a value.", "days");
    single(v, "coverage", "coverage", `Share of days with ${vl}`, `share of days with ${vl}`,
      "Days with a value, out of the period's days in the study window.", "");
  }
  if (!columns) return out;
  return out.filter((m) => m.key in columns && (m.main || columns[m.key].some((x) => x !== null)));
}

export function formatValue(m, v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (v === 0) return "0";
  if (m.kind === "nmi") return Math.abs(v) >= 0.1 ? v.toFixed(2) : v.toPrecision(2);
  if (m.kind === "p") return v < 0.01 ? "< 0.01" : v.toFixed(2);
  if (m.kind === "days") return count(v);
  if (m.kind === "coverage") return `${Math.round(v * 100)}%`;
  return value(v);
}

function withUnit(m, v) {
  const s = formatValue(m, v);
  return m.kind === "level" && s !== "–" && m.unit ? `${s} ${m.unit}` : s;
}

// Swapping the response keeps a pair's question the other way round: with streamflow as
// the response, "how much streamflow explains nitrate" (nmi_streamflow) becomes "how much
// nitrate explains streamflow" (nmi_nitrate).
export function swapPairKey(key, now, was) {
  if (!key) return key;
  const p = PAIR_PREFIXES.find((x) => key.startsWith(x));
  return p && key.slice(p.length) === now ? p + was : key;
}

function axisTitle(m, log) {
  const unit = m.unit && (m.kind === "level" || m.unit === "nats") ? ` (${m.unit})` : "";
  return `${m.label}${unit}${log ? ", log scale" : ""}`;
}

// The same for a figure in a paper: the measure's formal name where it has one,
// "Normalized MI, U(Nitrate + nitrite | Streamflow)" rather than "How much streamflow...".
function figAxis(m, log) {
  return m.sym ? axisTitle({ ...m, label: m.sym }, log) : axisTitle(m, log);
}

// "2015-03" -> "Mar 2015"
function monthLabel(ym) {
  return new Date(`${ym}-01T00:00:00Z`).toLocaleString("en-US", { month: "short", year: "numeric", timeZone: "UTC" });
}

function niceRound(v) {
  if (!v) return 0;
  return Number(v.toPrecision(2));
}

// A date range with a little room either side.
function pad(a, b) {
  const t0 = new Date(a).getTime();
  const t1 = new Date(b).getTime();
  const m = Math.max((t1 - t0) * 0.02, 86400000 * 5);
  return [new Date(t0 - m).toISOString().slice(0, 10), new Date(t1 + m).toISOString().slice(0, 10)];
}

export function explore(getStudy) {
  // Kept out of Alpine's reactivity: tables and outlines can be large.
  let T = null; // the table being shown, column by column
  let S = null; // the open site's detail
  let OUT = []; // region outlines
  const tables = new Map(); // period|response|lag -> the per-site table
  const pooled = new Map(); // one measure in every period (the map's fixed colours)
  const sums = new Map(); // metric|lag|region -> the summary across sites
  const covers = new Map(); // variables -> days per site and month
  let facts = null; // the study's watershed factors (GAGES 3)
  let FIGS = {}; // what each chart on show draws, for saving as a figure
  let seq = 0;
  let drawSeq = 0;
  let siteSeq = 0;
  let offTheme = null;

  return {
    view: "map",
    period: "full",
    response: "",
    lag: 0,
    metric: "",
    region: "",
    colour: "scale",
    threshold: null,
    autoThreshold: null,
    lock: false,
    shade: false,
    // Compare: the measures across (x), up (y) and for colour; null = the automatic choice.
    cx: "",
    cy: "",
    cc: "",
    split: false,
    one: null,
    logx: null,
    logy: null,
    canOne: false,
    canLog: { x: false, y: false },
    autoLog: { x: false, y: false },
    // Spread, Seasons and Coverage.
    group: "region",
    spreadRows: [],
    pa: "fall",
    pb: "spring",
    seasonNote: "",
    profileNote: "",
    pairsNote: "",
    hasPairs: false,
    cov: "",
    csort: "region",
    // Watershed: the factor shown, which basins, and what the ranked list draws.
    fx: "pct_ag",
    basins: "all",
    basinCounts: { all: 0, ref: 0, other: 0 },
    factorRows: [],
    factorNote: "",
    factorSource: null,
    factorScale: { low: "", high: "" },
    wscatter: { title: "", note: "" },
    wlegend: null,
    figureList: [],
    figureBusy: "",
    figureColours: FIGURE_COLOURS.map((c) => ({ ...c, gradient: gradient(c.stops) })),
    figureColour: savedFigureColour(),

    periods: [],
    regionNames: {},
    counts: {},
    total: 0,
    version: 0,
    loading: true,
    busy: false,
    error: "",
    legend: null,
    summary: "",
    note: "",

    search: "",
    sortKey: "",
    sortDir: -1,
    showAll: false,
    tableCols: [],
    tableRows: [],

    siteId: "",
    site: null,
    siteLoading: false,
    siteError: "",
    cqDriver: "",

    async init() {
      const p = this.$store.route.params;
      this.view = VIEWS.includes(p.view) ? p.view : "map";
      this.period = p.period || "full";
      this.cx = p.x || "";
      this.cy = p.y || "";
      this.cc = p.c || "";
      this.split = p.split === "1";
      const flag = (v) => (v === "1" ? true : v === "0" ? false : null);
      this.one = flag(p.one);
      this.logx = flag(p.lx);
      this.logy = flag(p.ly);
      this.group = GROUPS[p.group] ? p.group : "region";
      this.pa = p.a || "fall";
      this.pb = p.b || "spring";
      this.cov = p.cov || "";
      this.csort = ["first", "days"].includes(p.order) ? p.order : "region";
      this.fx = p.f || "pct_ag";
      this.basins = BASINS.includes(p.basins) ? p.basins : "all";
      this.response = p.response || this.study?.response || "";
      this.lag = Number(p.lag) || 0;
      this.metric = p.metric || "";
      this.region = p.region || "";
      this.colour = p.colour === "threshold" ? "threshold" : "scale";
      this.threshold = p.t !== undefined && p.t !== "" && !Number.isNaN(Number(p.t)) ? Number(p.t) : null;
      this.lock = p.lock === "1";
      this.shade = p.shade === "1";
      offTheme = onThemeChange(() => {
        this.draw();
        this.drawSite();
      });
      try {
        this.periods = (await api("/api/periods")).periods;
      } catch (e) {
        this.error = e.message;
      }
      try {
        OUT = await loadRegions();
        this.regionNames = Object.fromEntries(OUT.map((r) => [r.huc2, r.name]));
      } catch {
        OUT = []; // the map still works without the outlines
      }
      this.check();
      await this.load();
      this.$watch("buildId", () => {
        tables.clear();
        pooled.clear();
        sums.clear();
        covers.clear();
        facts = null;
        this.load();
      });
      if (p.site) this.openSite(p.site);
    },

    destroy() {
      offTheme?.();
    },

    // ---- what the study has -------------------------------------------------------------
    get study() {
      return getStudy();
    },
    get build() {
      return this.study?.build || null;
    },
    get buildId() {
      return this.build?.build_id;
    },
    get variables() {
      return this.build?.variables || [];
    },
    get lags() {
      return this.build?.lags?.length ? this.build.lags : [0];
    },
    get responseVar() {
      return this.variables.find((v) => v.key === this.response) || this.variables[0];
    },
    get drivers() {
      return this.variables.filter((v) => v.key !== this.responseVar?.key);
    },
    get measures() {
      this.version; // re-read when a new table arrives
      return catalog(this.variables, this.response, T);
    },
    get mainMeasures() {
      return this.measures.filter((m) => m.main);
    },
    get moreMeasures() {
      return this.measures.filter((m) => !m.main);
    },
    get info() {
      return this.measures.find((m) => m.key === this.metric) || this.mainMeasures[0] || null;
    },
    get seasons() {
      return SEASONS.map(([key, label]) => ({ key, label }));
    },
    get months() {
      return this.periods.filter((p) => p.kind === "month");
    },
    get isMonth() {
      return this.months.some((p) => p.key === this.period);
    },
    get periodLabel() {
      return this.periods.find((p) => p.key === this.period)?.label || this.period;
    },
    get regionChips() {
      return Object.keys(this.counts)
        .filter((k) => k)
        .sort()
        .map((k) => ({ code: k, name: this.regionNames[k] || "", n: this.counts[k] }));
    },
    leadLabel(l) {
      return l === 0 ? "Same day" : plural(l, "day");
    },
    periodName(k) {
      return this.periods.find((p) => p.key === k)?.label || k;
    },
    // Mid-sentence: "spring (Mar-May)", "full record", but month names keep their capital.
    periodInSentence(k) {
      const p = this.periods.find((x) => x.key === k);
      return p && p.kind === "month" ? p.label : inSentence(this.periodName(k));
    },
    // ", streamflow 3 days earlier" when a pair measure is on show at a lag (the response's
    // day paired with the driver's day that many days before); for figure titles and names.
    lagText(...ms) {
      const m = ms.find((x) => x?.driver);
      if (!this.lag || !m) return "";
      const d = this.variables.find((v) => v.key === m.driver);
      return `, ${inSentence(d?.label || "driver")} ${plural(this.lag, "day")} earlier`;
    },
    lagSlug(...ms) {
      return this.lag && ms.some((x) => x?.driver) ? `lag${this.lag}` : "";
    },
    get where() {
      return this.region ? ` in region ${this.region} ${this.regionNames[this.region] || ""}`.trimEnd() : "";
    },

    // Compare: ready-made pairs of axes that reproduce the research's scatter plots.
    get presets() {
      const R = this.responseVar;
      const d = this.drivers;
      if (!R || !d.length) return [];
      const r = inSentence(R.label);
      const d0 = inSentence(d[0].label);
      const out = [
        // research figure 8: median(C) against I(Q;C)
        { key: "level", label: `Median ${r} vs how much ${d0} explains it`, x: `median_${R.key}`, y: `nmi_${d[0].key}`, c: "" },
        // figure 9: median(Q) against median(C), coloured by I(Q;C)
        { key: "levels", label: `Median ${d0} vs median ${r}`, x: `median_${d[0].key}`, y: `median_${R.key}`, c: `nmi_${d[0].key}` },
      ];
      if (d.length > 1) {
        // figure 17: U(N|DO) against U(N|Q), 1:1 line
        out.push({ key: "drivers", label: `${d[0].label} vs ${inSentence(d[1].label)}: which explains ${r} more`, x: `nmi_${d[0].key}`, y: `nmi_${d[1].key}`, c: "" });
      }
      return out;
    },
    get compareKeys() {
      const ok = (k) => this.measures.some((m) => m.key === k);
      const p = this.presets[0];
      return {
        x: ok(this.cx) ? this.cx : p?.x || "",
        y: ok(this.cy) ? this.cy : p?.y || "",
        c: this.cx || this.cy ? (ok(this.cc) ? this.cc : "") : p?.c || "",
      };
    },
    get activePreset() {
      const k = this.compareKeys;
      return this.presets.find((p) => p.x === k.x && p.y === k.y && p.c === k.c)?.key || "";
    },
    get canSplit() {
      return !this.region && this.regionChips.length > 1;
    },

    // Seasons and Coverage.
    get pairMetric() {
      return this.info?.driver ? this.info.metric : "nmi";
    },
    get coverOptions() {
      const R = this.responseVar;
      if (!R) return [];
      const out = this.drivers.map((d) => ({
        key: `${R.key},${d.key}`,
        label: `${R.label} and ${inSentence(d.label)}`,
        phrase: `both ${inSentence(R.label)} and ${inSentence(d.label)}`,
      }));
      for (const v of this.variables) out.push({ key: v.key, label: v.label, phrase: inSentence(v.label) });
      return out;
    },
    get coverKey() {
      return this.coverOptions.some((o) => o.key === this.cov) ? this.cov : this.coverOptions[0]?.key || "";
    },

    check() {
      if (this.periods.length && !this.periods.some((p) => p.key === this.period)) this.period = "full";
      if (this.periods.length && !this.periods.some((p) => p.key === this.pa)) this.pa = "fall";
      if (this.periods.length && !this.periods.some((p) => p.key === this.pb)) this.pb = "spring";
      if (!this.variables.some((v) => v.key === this.response)) {
        this.response = this.variables.find((v) => v.key === this.study?.response)?.key || this.variables[0]?.key || "";
      }
      if (!this.lags.includes(this.lag)) this.lag = this.lags[0];
    },

    // ---- choosing -----------------------------------------------------------------------
    setView(v) {
      this.view = v;
      this.sync();
      this.$nextTick(() => this.draw());
    },
    setPeriod(k) {
      if (!k || k === this.period) return;
      this.period = k;
      this.load();
    },
    setResponse(k) {
      if (k === this.response) return;
      const was = this.response;
      const preset = this.activePreset;
      this.response = k;
      // The same questions the other way round (swapPairKey); a quick pick stays that pick.
      this.metric = swapPairKey(this.metric, k, was);
      const again = preset && this.presets.find((p) => p.key === preset);
      this.cx = again ? again.x : swapPairKey(this.cx, k, was);
      this.cy = again ? again.y : swapPairKey(this.cy, k, was);
      this.cc = again ? again.c : swapPairKey(this.cc, k, was);
      this.threshold = null;
      this.load();
    },
    setPreset(p) {
      this.cx = p.x;
      this.cy = p.y;
      this.cc = p.c;
      this.one = null;
      this.logx = null;
      this.logy = null;
      this.draw();
      this.sync();
    },
    setAxis(name, key) {
      const k = this.compareKeys;
      // Choosing one axis keeps the others as they are shown.
      this.cx = k.x;
      this.cy = k.y;
      this.cc = k.c;
      this[name] = key;
      if (name !== "cc") {
        this.one = null;
        this[name === "cx" ? "logx" : "logy"] = null;
      }
      this.draw();
      this.sync();
    },
    setSeasons(name, k) {
      if (!k || this[name] === k) return;
      this[name] = k;
      this.draw();
      this.sync();
    },
    // Show one pair (a row of the overview): it becomes the measure, and the response
    // changes if the pair explains another variable.
    showPair(response, metric) {
      if (response !== this.response) {
        this.response = response;
        this.metric = metric;
        this.threshold = null;
        this.load();
      } else this.setMetric(metric);
      // The click is at the foot of the view; bring its top (what changed) into sight.
      const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
      document.querySelector(".explore-summary")?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
    },
    setLag(l) {
      if (l === this.lag) return;
      this.lag = l;
      this.load();
    },
    setMetric(k) {
      if (!k || k === this.metric) return;
      this.metric = k;
      this.threshold = null;
      this.sortKey = "";
      this.draw();
      this.sync();
    },
    setRegion(code) {
      this.region = code === this.region ? "" : code;
      this.draw();
      this.sync();
    },
    setColour(c) {
      this.colour = c;
      this.draw();
      this.sync();
    },
    setThreshold(text) {
      const v = Number(text);
      this.threshold = text === "" || Number.isNaN(v) ? null : v;
      this.draw();
      this.sync();
    },
    setOption(name, on) {
      this[name] = on;
      this.draw();
      this.sync();
    },

    // The address after "#": only what differs from the defaults.
    sync() {
      const s = this.study;
      if (!s) return;
      const q = new URLSearchParams();
      if (this.view !== "map") q.set("view", this.view);
      if (this.period !== "full") q.set("period", this.period);
      if (this.response && this.response !== s.response) q.set("response", this.response);
      if (this.lag) q.set("lag", String(this.lag));
      if (this.metric && this.metric !== this.mainMeasures[0]?.key) q.set("metric", this.metric);
      if (this.region) q.set("region", this.region);
      if (this.colour !== "scale") q.set("colour", this.colour);
      if (this.colour === "threshold" && this.threshold !== null) q.set("t", String(this.threshold));
      if (this.lock) q.set("lock", "1");
      if (this.shade) q.set("shade", "1");
      if (this.view === "compare") {
        const k = this.compareKeys;
        const p = this.presets[0];
        if (p && (k.x !== p.x || k.y !== p.y || k.c !== p.c)) {
          q.set("x", k.x);
          q.set("y", k.y);
          if (k.c) q.set("c", k.c);
        }
        if (this.one !== null) q.set("one", this.one ? "1" : "0");
        if (this.logx !== null) q.set("lx", this.logx ? "1" : "0");
        if (this.logy !== null) q.set("ly", this.logy ? "1" : "0");
      }
      if (this.split && ["compare", "seasons", "watershed"].includes(this.view)) q.set("split", "1");
      if (this.view === "spread" && this.group !== "region") q.set("group", this.group);
      if (this.view === "seasons") {
        if (this.pa !== "fall") q.set("a", this.pa);
        if (this.pb !== "spring") q.set("b", this.pb);
      }
      if (this.view === "coverage") {
        if (this.cov && this.cov !== this.coverOptions[0]?.key) q.set("cov", this.cov);
        if (this.csort !== "region") q.set("order", this.csort);
      }
      if (this.view === "watershed") {
        if (this.fx !== "pct_ag") q.set("f", this.fx);
        if (this.basins !== "all") q.set("basins", this.basins);
      }
      if (this.siteId) q.set("site", this.siteId);
      const tail = q.toString();
      const url = `#/study/${encodeURIComponent(s.id)}${tail ? `?${tail}` : ""}`;
      if (location.hash !== url) history.replaceState(null, "", url);
    },

    // ---- data ---------------------------------------------------------------------------
    // Each request is made once and kept (a failed one is forgotten, so it can be retried).
    cached(map, key, url) {
      if (!map.has(key)) {
        map.set(
          key,
          api(url).catch((e) => {
            map.delete(key);
            throw e;
          }),
        );
      }
      return map.get(key);
    },
    tableFor(period) {
      const q = new URLSearchParams({ period, response: this.response, lag: this.lag });
      return this.cached(tables, `${period}|${this.response}|${this.lag}`, `/api/studies/${this.study.id}/table?${q}`);
    },
    summaryFor(metric, region) {
      const q = new URLSearchParams({ metric, lag: this.lag });
      if (region) q.set("region", region);
      return this.cached(sums, q.toString(), `/api/studies/${this.study.id}/summary?${q}`);
    },
    coverageFor(variables) {
      const q = new URLSearchParams({ variables });
      return this.cached(covers, variables, `/api/studies/${this.study.id}/coverage?${q}`);
    },
    factorsFor() {
      facts ??= api(`/api/studies/${this.study.id}/factors`).catch((e) => {
        facts = null;
        throw e;
      });
      return facts;
    },

    async load() {
      const s = this.study;
      if (!s?.build) return;
      const mine = ++seq;
      this.loading = true;
      try {
        const t = await this.tableFor(this.period);
        if (mine !== seq) return;
        T = t;
        this.version += 1;
        this.error = "";
        const counts = {};
        for (const h of T.huc2) counts[h || ""] = (counts[h || ""] || 0) + 1;
        this.counts = counts;
        this.total = T.site_id.length;
        if (this.region && !counts[this.region]) this.region = "";
        if (this.info && this.info.key !== this.metric) this.metric = this.info.key;
        await this.draw();
      } catch (e) {
        if (mine === seq) this.error = e.message;
      } finally {
        if (mine === seq) this.loading = false;
      }
      this.sync();
    },

    // One measure in every period, for one colour scale across seasons.
    async pooledValues(m) {
      const resp = m.driver ? this.response : m.variable;
      const q = new URLSearchParams({ period: "all", metric: m.metric, response: resp, driver: m.driver || "" });
      if (m.driver) q.set("lag", String(this.lag));
      const key = q.toString();
      if (!pooled.has(key)) {
        pooled.set(
          key,
          api(`/api/studies/${this.study.id}/results?${q}`)
            .then((r) => r.value.filter((v) => !missing(v)).sort((a, b) => a - b))
            .catch((e) => {
              pooled.delete(key);
              throw e;
            }),
        );
      }
      return pooled.get(key);
    },

    // ---- drawing ------------------------------------------------------------------------
    rows() {
      const idx = [];
      if (!T) return idx;
      for (let i = 0; i < T.site_id.length; i++) if (!this.region || T.huc2[i] === this.region) idx.push(i);
      return idx;
    },

    reasonText(m, i) {
      const r = m.driver ? T[`reason_${m.driver}`]?.[i] : null;
      const rules = this.build?.rules || {};
      const need = this.period === "full" ? rules.min_paired_days : rules.min_paired_days_seasons_months || rules.min_paired_days;
      if (r === "too_few_paired_days") return need ? `fewer than ${need} days with both` : "too few days with both";
      if (r === "constant_series") return "a series never changes";
      return "no data in this period";
    },

    place(i) {
      return [`USGS ${T.site_number[i]}`, T.state[i], T.huc2[i] ? `region ${T.huc2[i]}` : ""].filter(Boolean).join(" · ");
    },

    hover(m, i, v) {
      const head = missing(v)
        ? `<b>No value</b> · ${esc(this.reasonText(m, i))}`
        : `<b>${esc(withUnit(m, v))}</b> · ${esc(m.name)}`;
      const days = m.driver ? T[`paired_days_${m.driver}`]?.[i] : T[`days_${m.variable}`]?.[i];
      const dayText = missing(days) ? "" : ` · ${count(days)} ${m.driver ? "days with both" : "days"}`;
      return `${head}<br>${esc(T.name[i])}<br>${esc(this.place(i) + dayText)}<br><i>Click for the site's page</i>`;
    },

    // Draw the view on show. Views that need more than the period's table fetch it here;
    // a newer draw replaces an older one still waiting.
    async draw() {
      if (!T) return;
      const mine = ++drawSeq;
      const views = {
        compare: this.drawCompareView,
        spread: this.drawSpreadView,
        seasons: this.drawSeasonsView,
        coverage: this.drawCoverageView,
        watershed: this.drawWatershedView,
      };
      const fn = views[this.view] || this.drawMapOrTable;
      FIGS = {};
      this.figureList = [];
      this.busy = true;
      try {
        await fn.call(this, mine);
      } catch (e) {
        if (mine === drawSeq) this.error = e.message;
      } finally {
        if (mine === drawSeq) this.busy = false;
      }
    },

    // ---- figures ------------------------------------------------------------------------
    // A chart that has just been drawn offers itself as a figure (if its draw is current).
    addFigure(mine, key, label, spec) {
      if (mine !== drawSeq) return;
      FIGS[key] = { region_names: this.regionNames, ...spec };
      const scaled = hasColourScale(spec);
      this.figureList = [...this.figureList.filter((f) => f.key !== key), { key, label, scaled }];
    },
    get figureScaled() {
      return this.figureList.some((f) => f.scaled);
    },
    setFigureColour(key) {
      this.figureColour = key;
      try {
        localStorage.setItem(FIGURE_COLOUR_KEY, key);
      } catch {
        /* private browsing: keep it for this visit */
      }
    },
    async saveFigure(key, format, dpi) {
      const spec = FIGS[key];
      if (!spec || this.figureBusy) return;
      this.figureBusy = `${key}|${format}|${dpi}`;
      try {
        const name = await downloadFigure(this.study.id, withColours(spec, this.figureColour), { format, dpi });
        toast(`Saved ${name}`);
      } catch (e) {
        toast(e.message, "danger");
      } finally {
        this.figureBusy = "";
      }
    },
    nums(idx, col) {
      return idx.map((i) => (missing(col?.[i]) ? null : col[i]));
    },
    regionsOf(idx) {
      return idx.map((i) => T.huc2[i] || null);
    },

    // The chart element of the view on show, once it has a size (or null).
    // Alpine's x-show reveals an element one animation frame after the change, so an element
    // that has just been shown gets that frame (and one more task) before we give up on it.
    async chart(id, mine) {
      await this.$nextTick();
      let el = document.getElementById(id);
      if (el && !el.offsetWidth) {
        await new Promise((r) =>
          document.visibilityState === "visible" ? requestAnimationFrame(() => setTimeout(r)) : setTimeout(r, 20),
        );
        el = document.getElementById(id);
      }
      return el && el.offsetWidth && mine === drawSeq ? el : null;
    },

    async drawMapOrTable(mine) {
      const m = this.info;
      if (!m) return;
      const idx = this.rows();
      const vals = T[m.key] || [];
      const has = idx.filter((i) => !missing(vals[i]));
      const none = idx.filter((i) => missing(vals[i]));
      const sorted = has.map((i) => vals[i]).sort((a, b) => a - b);
      const med = quantile(sorted, 0.5);

      this.summary =
        `${this.periodLabel}${this.where}: ${count(has.length)} of ${plural(idx.length, "site")} ` +
        `${idx.length === 1 ? "has" : "have"} a value` +
        (med === null ? "." : `; the median is ${withUnit(m, med)}.`);

      if (this.view === "table") {
        this.legend = null;
        this.buildTable(idx, m);
      }
      if (this.view !== "map") return;

      // Colours: a scale (5th to 95th percentile, log when the values span decades), or
      // two colours either side of a threshold. Sites without a value get their own mark.
      const color = new Array(T.site_id.length).fill(null);
      let groups;
      this.autoThreshold = niceRound(med);
      const fig = {
        kind: "map",
        name: slug("map", this.period, m.key, this.lagSlug(m), this.region),
        title: `${m.label}${this.lagText(m)}, ${this.periodLabel}${this.where}`,
        lon: this.nums(idx, T.lon),
        lat: this.nums(idx, T.lat),
        value: this.nums(idx, vals),
        region: this.regionsOf(idx),
        shade: this.shade ? Object.keys(this.counts).filter(Boolean) : [],
        focus: this.region || null,
      };
      if (this.colour === "threshold") {
        const t = this.threshold ?? this.autoThreshold ?? 0;
        const above = has.filter((i) => vals[i] > t);
        const below = has.filter((i) => vals[i] <= t);
        const hi = token("--viz-above");
        const lo = token("--viz-below");
        const tt = withUnit(m, t);
        groups = [
          { idx: none, color: token("--viz-none"), empty: true },
          { idx: below, color: lo },
          { idx: above, color: hi },
        ];
        this.legend = {
          kind: "threshold",
          items: [
            { color: hi, label: `Above ${tt}`, n: count(above.length) },
            { color: lo, label: `${tt} or less`, n: count(below.length) },
          ],
          none: none.length ? count(none.length) : "",
        };
        fig.threshold = t;
        fig.threshold_labels = [`Above ${tt}`, `${tt} or less`];
      } else {
        let src = sorted;
        if (this.lock) {
          try {
            const all = await this.pooledValues(m);
            if (all.length) src = all;
          } catch (e) {
            this.error = e.message;
          }
          if (this.info !== m && this.info?.key !== m.key) return; // changed while waiting
        }
        const lo = quantile(src, 0.05);
        const hi = quantile(src, 0.95);
        const log = m.kind === "level" && src.length > 0 && src[0] > 0 && hi / lo > 20;
        const f = (v) => (log ? Math.log10(v) : v);
        const span = f(hi) - f(lo);
        const pos = (v) => (span > 0 ? (f(v) - f(lo)) / span : 0.5);
        const stops = rampStops();
        for (const i of has) color[i] = rampColor(pos(vals[i]), stops);
        // Low values first, so the high (prominent) ones sit on top where they overlap.
        const order = [...has].sort((a, b) => vals[a] - vals[b]);
        groups = [
          { idx: none, color: token("--viz-none"), empty: true },
          { idx: order, color },
        ];
        const mid = log ? 10 ** ((Math.log10(lo) + Math.log10(hi)) / 2) : (lo + hi) / 2;
        const minV = sorted[0];
        const maxV = sorted[sorted.length - 1];
        this.legend = {
          kind: "scale",
          title: `${m.label}${m.kind === "level" && m.unit ? ` (${m.unit})` : ""}${log ? ", log scale" : ""}`,
          gradient: `linear-gradient(90deg, ${stops.join(", ")})`,
          low: lo === null ? "" : `${minV < lo ? "≤ " : ""}${formatValue(m, lo)}`,
          mid: lo === null ? "" : formatValue(m, mid),
          high: hi === null ? "" : `${maxV > hi ? "≥ " : ""}${formatValue(m, hi)}`,
          none: none.length ? count(none.length) : "",
          locked: this.lock,
        };
        if (lo !== null) fig.scale = { lo, hi, log, cmap: researchCmap(m), label: figAxis(m, log) };
      }

      if (sorted.length) this.addFigure(mine, "map", "Map", { ...fig, subtitle: this.summary });

      const { bounds, off } = this.frameFor(idx);
      this.note = off
        ? `${plural(off, "site")} in Puerto Rico or the Pacific islands ${off === 1 ? "isn't" : "aren't"} on this map; ${off === 1 ? "it's" : "they're"} in the table.`
        : "";

      const text = new Array(T.site_id.length);
      for (const i of idx) text[i] = this.hover(m, i, vals[i]);
      await this.$nextTick();
      const el = document.getElementById("explore-map");
      if (!el || !el.offsetWidth) return;
      try {
        await drawMetricMap(el, {
          points: { lon: T.lon, lat: T.lat, ids: T.site_id, text },
          groups,
          outlines: OUT,
          shaded: this.shade ? Object.keys(this.counts) : [],
          selected: this.region || null,
          bounds,
          onSite: (id) => this.openSite(id),
        });
      } catch (e) {
        this.error = e.message;
      }
    },

    // A map's frame: the region chosen; or the sites, when they sit in one part of the
    // lower 48; else the whole country (with Alaska and Hawaii as insets). `off`: sites the
    // whole-country map can't show (Puerto Rico, the Pacific islands).
    frameFor(idx) {
      let bounds = null;
      if (this.region) {
        const r = OUT.find((x) => x.huc2 === this.region);
        bounds = r ? regionBounds(r) : null;
      }
      if (!bounds) {
        let b = null;
        let wide = false;
        for (const i of idx) {
          const x = T.lon[i];
          const y = T.lat[i];
          if (missing(x) || missing(y)) continue;
          if (!(y >= 24 && y <= 50 && x >= -125.5 && x <= -66.5)) wide = true;
          b = b ? [Math.min(b[0], x), Math.max(b[1], x), Math.min(b[2], y), Math.max(b[3], y)] : [x, x, y, y];
        }
        if (b && !wide && b[1] - b[0] <= 28 && b[3] - b[2] <= 13) bounds = b;
      }
      const off = bounds ? 0 : idx.filter((i) => !onUsMap(T.lon[i], T.lat[i])).length;
      return { bounds, off };
    },

    // ---- Compare: one measure against another --------------------------------------------
    async drawCompareView(mine) {
      const k = this.compareKeys;
      const find = (key) => this.measures.find((m) => m.key === key) || null;
      const mx = find(k.x);
      const my = find(k.y);
      const mc = k.c ? find(k.c) : null;
      this.legend = null;
      if (!mx || !my) {
        this.summary = "Choose what goes across and up.";
        return;
      }
      const X = T[mx.key] || [];
      const Y = T[my.key] || [];
      const idx = this.rows();
      const order = idx.filter((i) => !missing(X[i]) && !missing(Y[i]));
      const xs = order.map((i) => X[i]);
      const ys = order.map((i) => Y[i]);
      this.canLog = { x: allPositive(xs), y: allPositive(ys) };
      this.autoLog = { x: mx.kind === "level" && wantsLog(xs), y: my.kind === "level" && wantsLog(ys) };
      const logX = this.canLog.x && (this.logx ?? this.autoLog.x);
      const logY = this.canLog.y && (this.logy ?? this.autoLog.y);
      // A 1:1 line only means something when both axes measure the same thing.
      this.canOne = mx.kind === my.kind && (mx.kind !== "level" || mx.unit === my.unit) && mx.key !== my.key;
      const one = this.canOne && (this.one ?? true);

      // Colour: one colour, or a third measure on the blue scale (5th-95th percentile).
      let color = null;
      let drawOrder = order;
      let figScale = null;
      if (mc) {
        const C = T[mc.key] || [];
        const has = order.filter((i) => !missing(C[i]));
        const sorted = sortedValues(has.map((i) => C[i]));
        const lo = quantile(sorted, 0.05);
        const hi = quantile(sorted, 0.95);
        const log = mc.kind === "level" && sorted.length > 0 && sorted[0] > 0 && hi / lo > 20;
        const f = (v) => (log ? Math.log10(v) : v);
        const span = f(hi) - f(lo);
        const stops = rampStops();
        color = new Array(T.site_id.length).fill(token("--viz-none"));
        for (const i of has) color[i] = rampColor(span > 0 ? (f(C[i]) - f(lo)) / span : 0.5, stops);
        drawOrder = [...order.filter((i) => missing(C[i])), ...has.sort((a, b) => C[a] - C[b])];
        const mid = log ? 10 ** ((Math.log10(lo) + Math.log10(hi)) / 2) : (lo + hi) / 2;
        this.legend = {
          kind: "scale",
          title: `Colour: ${axisTitle(mc, log)}`,
          gradient: `linear-gradient(90deg, ${stops.join(", ")})`,
          low: lo === null ? "" : `${sorted[0] < lo ? "≤ " : ""}${formatValue(mc, lo)}`,
          mid: lo === null ? "" : formatValue(mc, mid),
          high: hi === null ? "" : `${sorted[sorted.length - 1] > hi ? "≥ " : ""}${formatValue(mc, hi)}`,
          none: order.length > has.length ? count(order.length - has.length) : "",
          noneLabel: "No colour value",
        };
        if (lo !== null) figScale = { lo, hi, log, cmap: researchCmap(mc), label: figAxis(mc, log) };
      }

      let panels = null;
      if (this.split && this.canSplit) {
        panels = this.regionChips
          .map((r) => {
            const set = new Set(order.filter((i) => T.huc2[i] === r.code));
            return { code: r.code, name: r.name, set, idx: drawOrder.filter((i) => set.has(i)) };
          })
          .filter((p) => p.idx.length);
      }

      const C = mc ? T[mc.key] || [] : null;
      const text = new Array(T.site_id.length);
      for (const i of order) {
        const lines = [
          `<b>${esc(T.name[i])}</b>`,
          `${esc(mx.label)}: <b>${esc(withUnit(mx, X[i]))}</b>`,
          `${esc(my.label)}: <b>${esc(withUnit(my, Y[i]))}</b>`,
        ];
        if (mc) lines.push(`${esc(mc.label)}: <b>${esc(withUnit(mc, C[i]))}</b>`);
        lines.push(esc(this.place(i)), "<i>Click for the site's page</i>");
        text[i] = lines.join("<br>");
      }

      const rho = spearman(xs, ys);
      let s = `${this.periodLabel}${this.where}: ${count(order.length)} of ${plural(idx.length, "site")} have both`;
      if (rho !== null) s += `; rank correlation (Spearman) ${rho.toFixed(2)}`;
      if (one) {
        const a = aboveLine(xs, ys);
        s += `; ${count(a.above)} above the 1:1 line, ${count(a.below)} below`;
      }
      this.summary = `${s}.`;
      const split = Boolean(panels);
      this.addFigure(mine, "compare", split ? "Compare, one chart per region" : "Compare", {
        kind: "scatter",
        name: slug("compare", this.period, mx.key, my.key, this.lagSlug(mx, my, mc), split && "regions"),
        title: `${my.label} against ${inSentence(mx.label)}${this.lagText(mx, my, mc)}, ${this.periodLabel}${this.where}`,
        subtitle: this.summary,
        x: this.nums(idx, X),
        y: this.nums(idx, Y),
        region: this.regionsOf(idx),
        colour: figScale ? this.nums(idx, T[mc.key]) : null,
        scale: figScale,
        xlabel: figAxis(mx, logX),
        ylabel: figAxis(my, logY),
        logx: logX,
        logy: logY,
        one,
        split,
      });

      const el = await this.chart("explore-compare", mine);
      if (!el) return;
      await drawCompare(el, {
        x: X,
        y: Y,
        ids: T.site_id,
        text,
        color,
        order: drawOrder,
        xTitle: axisTitle(mx, logX),
        yTitle: axisTitle(my, logY),
        logX,
        logY,
        one,
        panels,
        onSite: (id) => this.openSite(id),
      });
    },

    // ---- Spread: a measure by region, subregion or state ---------------------------------
    async drawSpreadView(mine) {
      const m = this.info;
      this.legend = null;
      if (!m) return;
      const V = T[m.key] || [];
      const idx = this.rows().filter((i) => !missing(V[i]));
      const keyOf =
        this.group === "state"
          ? (i) => T.state[i] || ""
          : this.group === "subregion"
            ? (i) => String(T.huc?.[i] || "").slice(0, 4)
            : (i) => T.huc2[i] || "";
      const by = new Map();
      for (const i of idx) {
        const key = keyOf(i);
        if (!key) continue;
        if (!by.has(key)) by.set(key, []);
        by.get(key).push(i);
      }
      const groups = [...by.keys()].sort().map((key) => {
        const g = by.get(key);
        const name = this.group === "region" ? this.regionNames[key] || "" : "";
        return { key, tick: key, name, idx: g, stats: boxStats(g.map((i) => V[i])) };
      });
      const log = m.kind === "level" && wantsLog(idx.map((i) => V[i]));
      this.spreadRows = groups.map((g) => ({
        key: g.key,
        name: g.name,
        n: g.stats.n,
        median: formatValue(m, g.stats.median),
        middle: `${formatValue(m, g.stats.q1)} – ${formatValue(m, g.stats.q3)}`,
        range: `${formatValue(m, g.stats.min)} – ${formatValue(m, g.stats.max)}`,
      }));
      const [one, many] = GROUPS[this.group];
      const top = groups.filter((g) => g.stats.n >= 3).sort((a, b) => b.stats.median - a.stats.median)[0];
      this.summary =
        `${this.periodLabel}${this.where}: ${plural(idx.length, "site")} in ${plural(groups.length, one, many)}` +
        (top ? `; the highest median (3 or more sites) is ${top.key}${top.name ? ` ${top.name}` : ""}, ${withUnit(m, top.stats.median)}.` : ".");
      this.addFigure(mine, "spread", "Spread", {
        kind: "box",
        name: slug("spread", this.period, m.key, this.lagSlug(m), this.group, this.region),
        title: `${m.label}${this.lagText(m)} by ${one}, ${this.periodLabel}${this.where}`,
        subtitle: this.summary,
        groups: groups.map((g) => ({ key: g.key, label: g.name, values: g.idx.map((i) => V[i]) })),
        ylabel: figAxis(m, log),
        log,
        by_region: this.group === "region",
      });
      const text = new Array(T.site_id.length);
      for (const i of idx) text[i] = this.hover(m, i, V[i]);
      const el = await this.chart("explore-spread", mine);
      if (!el) return;
      await drawSpread(el, {
        groups,
        values: V,
        ids: T.site_id,
        text,
        log,
        title: axisTitle(m, log),
        onSite: (id) => this.openSite(id),
      });
    },

    // ---- Seasons: season against season, through the year, every pair -------------------
    async drawSeasonsView(mine) {
      const m = this.info;
      this.legend = null;
      if (!m) return;
      const resp = m.driver ? this.response : m.variable;
      const driver = m.driver || "";
      const [A, B, sum, ctx] = await Promise.all([
        this.tableFor(this.pa),
        this.tableFor(this.pb),
        this.summaryFor(m.metric, this.region),
        this.region ? this.summaryFor(m.metric, "") : null,
      ]);
      if (mine !== drawSeq) return;

      // 1. One period against another, site by site, with a 1:1 line.
      const at = (t) => {
        const pos = new Map(t.site_id.map((id, i) => [id, i]));
        const col = t[m.key] || [];
        return T.site_id.map((id) => (pos.has(id) ? col[pos.get(id)] : null));
      };
      const X = at(A);
      const Y = at(B);
      const idx = this.rows();
      const order = idx.filter((i) => !missing(X[i]) && !missing(Y[i]));
      const xs = order.map((i) => X[i]);
      const ys = order.map((i) => Y[i]);
      const log = m.kind === "level" && allPositive([...xs, ...ys]) && wantsLog([...xs, ...ys]);
      const la = this.periodName(this.pa);
      const lb = this.periodName(this.pb);
      const text = new Array(T.site_id.length);
      for (const i of order) {
        text[i] =
          `<b>${esc(T.name[i])}</b><br>${esc(la)}: <b>${esc(withUnit(m, X[i]))}</b><br>` +
          `${esc(lb)}: <b>${esc(withUnit(m, Y[i]))}</b><br>${esc(this.place(i))}<br><i>Click for the site's page</i>`;
      }
      const a = aboveLine(xs, ys);
      const sa = this.periodInSentence(this.pa);
      const sb = this.periodInSentence(this.pb);
      this.summary =
        `${m.label}${this.where}, ${sb} against ${sa}: ${count(order.length)} of ` +
        `${plural(idx.length, "site")} have both; higher in ${sb} at ${count(a.above)}, in ${sa} at ${count(a.below)}.`;
      let panels = null;
      if (this.split && this.canSplit) {
        panels = this.regionChips
          .map((r) => {
            const set = new Set(order.filter((i) => T.huc2[i] === r.code));
            return { code: r.code, name: r.name, set, idx: order.filter((i) => set.has(i)) };
          })
          .filter((p) => p.idx.length);
      }
      this.addFigure(mine, "seasons", `${lb} against ${la}`, {
        kind: "scatter",
        name: slug("seasons", this.pb, "vs", this.pa, m.key, this.lagSlug(m), panels && "regions"),
        title: `${m.label}${this.lagText(m)}${this.where}: ${lb} against ${la}`,
        subtitle: this.summary,
        x: this.nums(idx, X),
        y: this.nums(idx, Y),
        region: this.regionsOf(idx),
        xlabel: `${la}: ${figAxis(m, log)}`,
        ylabel: `${lb}: ${figAxis(m, log)}`,
        logx: log,
        logy: log,
        one: true,
        split: Boolean(panels),
      });
      const el1 = await this.chart("explore-seasons", mine);
      if (el1) {
        await drawCompare(el1, {
          x: X,
          y: Y,
          ids: T.site_id,
          text,
          color: null,
          order,
          xTitle: `${la}: ${axisTitle(m, log)}`,
          yTitle: `${lb}: ${axisTitle(m, log)}`,
          logX: log,
          logY: log,
          one: true,
          panels,
          onSite: (id) => this.openSite(id),
        });
      }

      // 2. Through the year: the sites' median and middle half in each month.
      const pick = (s, period) => {
        if (!s) return null;
        for (let i = 0; i < s.period.length; i++) {
          if (s.period[i] === period && s.response[i] === resp && s.driver[i] === driver) {
            return { sites: s.sites[i], median: s.median[i], p25: s.p25[i], p75: s.p75[i] };
          }
        }
        return null;
      };
      const months = this.months;
      const rows = months.map((p) => pick(sum, p.key));
      const full = pick(sum, "full");
      const ctxRows = ctx ? months.map((p) => pick(ctx, p.key)) : null;
      const levels = rows.flatMap((r) => (r ? [r.median, r.p25, r.p75] : []));
      const logP = m.kind === "level" && allPositive(levels) && wantsLog(levels);
      this.profileNote =
        `${m.label}${this.where}: the line is the sites' median in each month, the band their 25th to 75th percentiles` +
        `${full ? `, the dashed line the full record (${withUnit(m, full.median)})` : ""}` +
        `${ctx ? "; dotted, every site in the study" : ""}.` +
        (m.metric === "nmi" && full ? " A month has far fewer paired days than the full record, and U rises with paired days, so part of the gap to the dashed line is record length." : "");
      if (rows.some(Boolean)) {
        this.addFigure(mine, "profile", "Through the year", {
          kind: "profile",
          name: slug("year", m.key, this.lagSlug(m), this.region),
          title: `${m.label}${this.lagText(m)}${this.where}, through the year`,
          subtitle: this.profileNote,
          ticks: months.map((p) => TICKS[p.key]),
          median: rows.map((r) => r?.median ?? null),
          p25: rows.map((r) => r?.p25 ?? null),
          p75: rows.map((r) => r?.p75 ?? null),
          context: ctxRows ? ctxRows.map((r) => r?.median ?? null) : null,
          full: full?.median ?? null,
          ylabel: figAxis(m, logP),
          log: logP,
        });
      }
      const el2 = await this.chart("explore-profile", mine);
      if (el2) {
        await drawProfile(el2, {
          keys: months.map((p) => p.key),
          ticks: months.map((p) => TICKS[p.key]),
          tiny: months.map((p) => TINY[p.key]),
          median: rows.map((r) => r?.median ?? null),
          p25: rows.map((r) => r?.p25 ?? null),
          p75: rows.map((r) => r?.p75 ?? null),
          text: rows.map((r, k) =>
            r
              ? `<b>${esc(months[k].label)}</b><br>Median <b>${esc(withUnit(m, r.median))}</b> across ${plural(r.sites, "site")}` +
                `<br>Middle half ${esc(formatValue(m, r.p25))} – ${esc(formatValue(m, r.p75))}`
              : "",
          ),
          full: full?.median ?? null,
          fullText: full ? `Full record: median <b>${esc(withUnit(m, full.median))}</b>` : "",
          context: ctxRows
            ? {
                median: ctxRows.map((r) => r?.median ?? null),
                text: ctxRows.map((r, k) => (r ? `${esc(months[k].label)}, every site: median <b>${esc(withUnit(m, r.median))}</b>` : "")),
              }
            : null,
          title: axisTitle(m, logP),
          log: logP,
        });
      }

      // 3. Every ordered pair in every period: the median across the sites.
      const metric = this.pairMetric;
      const ps = metric === m.metric ? sum : await this.summaryFor(metric, this.region);
      if (mine !== drawSeq) return;
      const varOf = (key) => this.variables.find((v) => v.key === key);
      const pairs = [];
      for (let i = 0; i < ps.period.length; i++) {
        if (!ps.driver[i]) continue;
        const key = `${ps.response[i]}|${ps.driver[i]}`;
        if (!pairs.some((p) => p.key === key)) pairs.push({ key, response: ps.response[i], driver: ps.driver[i] });
      }
      const rank = (p) => (p.response === this.response ? 0 : 1) * 100 + this.variables.findIndex((v) => v.key === p.response) * 10 + this.variables.findIndex((v) => v.key === p.driver);
      pairs.sort((x, y) => rank(x) - rank(y));
      this.hasPairs = pairs.length > 0;
      const kind = { kind: PAIR_KIND[metric] || "nmi" };
      const cell = new Map();
      for (let i = 0; i < ps.period.length; i++) cell.set(`${ps.response[i]}|${ps.driver[i]}|${ps.period[i]}`, i);
      const keys = this.periods.map((p) => p.key);
      const z = [];
      const cellText = [];
      const hover = [];
      for (const p of pairs) {
        const R = varOf(p.response);
        const D = varOf(p.driver);
        const sentence = `${D?.label || p.driver} explains ${inSentence(R?.label || p.response)}`;
        p.label = `${esc(D?.label || p.driver)}<br>explains ${esc(inSentence(R?.label || p.response))}`;
        z.push(keys.map((k) => (cell.has(`${p.key}|${k}`) ? ps.median[cell.get(`${p.key}|${k}`)] : null)));
        cellText.push(keys.map((k) => (cell.has(`${p.key}|${k}`) ? formatValue(kind, ps.median[cell.get(`${p.key}|${k}`)]) : "")));
        hover.push(
          keys.map((k) => {
            const i = cell.get(`${p.key}|${k}`);
            return i === undefined
              ? `${esc(sentence)}<br>${esc(this.periodName(k))}: no sites`
              : `<b>${esc(sentence)}</b><br>${esc(this.periodName(k))}: median <b>${esc(formatValue(kind, ps.median[i]))}</b> across ${plural(ps.sites[i], "site")}<br><i>Click to show this pair</i>`;
          }),
        );
      }
      const metricName = { nmi: "how much one variable explains another", mi: "mutual information (nats)", nmi_fd: "uncorrected normalized MI", nmi_p: "the permutation p-value", paired_days: "days with both" }[metric] || metric;
      this.pairsNote = `The median across the sites${this.where} of ${metricName}, for every pair and period. Click a cell to show that pair.`;
      const zs = z.flat().filter((v) => !missing(v));
      if (pairs.length && zs.length) {
        const plain = (p) => `${this.variables.find((v) => v.key === p.driver)?.label || p.driver} explains ${inSentence(varOf(p.response)?.label || p.response)}`;
        this.addFigure(mine, "pairs", "Every pair, every period", {
          kind: "pairs",
          name: slug("pairs", metric, this.lag && `lag${this.lag}`, this.region),
          title: `Every pair, every period${this.lag ? `, drivers ${plural(this.lag, "day")} earlier` : ""}${this.where}`,
          subtitle: this.pairsNote.replace(" Click a cell to show that pair.", ""),
          rows: pairs.map(plain),
          cols: keys.map((k) => TICKS[k] || k),
          z,
          text: cellText,
          scale: {
            lo: Math.min(...zs),
            hi: Math.max(...zs),
            cmap: metric === "paired_days" ? "Blues" : "viridis",
            label: `Median across the sites: ${metricName}`,
          },
        });
      }
      const el3 = pairs.length ? await this.chart("explore-pairs", mine) : null;
      if (el3) {
        await drawPairs(el3, {
          rows: pairs,
          keys,
          ticks: keys.map((k) => TICKS[k] || k),
          tiny: keys.map((k) => TINY[k] || k),
          z,
          text: cellText,
          hover,
          onCell: (r) => {
            const p = pairs[r];
            if (p) this.showPair(p.response, `${metric}_${p.driver}`);
          },
        });
      }
    },

    // ---- Coverage: when the data overlap, site by site and month by month ---------------
    async drawCoverageView(mine) {
      const key = this.coverKey;
      if (!key) return;
      const opt = this.coverOptions.find((o) => o.key === key);
      const c = await this.coverageFor(key);
      if (mine !== drawSeq) return;
      const pos = new Map(T.site_id.map((id, i) => [id, i]));
      const rows = [];
      c.site_id.forEach((id, k) => {
        const i = pos.get(id);
        if (i === undefined || (this.region && T.huc2[i] !== this.region)) return;
        const days = c.days[k];
        let total = 0;
        let first = -1;
        for (let j = 0; j < days.length; j++) {
          total += days[j];
          if (first < 0 && days[j] > 0) first = j;
        }
        rows.push({ k, i, total, first: first < 0 ? Infinity : first, region: T.huc2[i] || "" });
      });
      const by = {
        region: (a, b) => a.region.localeCompare(b.region) || a.first - b.first || b.total - a.total,
        first: (a, b) => a.first - b.first || b.total - a.total,
        days: (a, b) => b.total - a.total,
      };
      rows.sort(by[this.csort] || by.region);
      const groups = [];
      if (this.csort === "region") {
        rows.forEach((r, n) => {
          const g = groups[groups.length - 1];
          if (g && g.label === r.region) g.to = n;
          else groups.push({ label: r.region, from: n, to: n });
        });
      }
      const months = c.months;
      const z = rows.map((r) => c.days[r.k].map((d, j) => (d ? d / c.month_days[j] : null)));
      const hover = rows.map((r) =>
        c.days[r.k].map((d, j) =>
          d
            ? `<b>${esc(T.name[r.i])}</b><br>${monthLabel(months[j])}: ${d} of ${c.month_days[j]} days<br>${esc(this.place(r.i))}<br><i>Click for the site's page</i>`
            : null,
        ),
      );
      const counts = months.map((_, j) => rows.reduce((n, r) => n + (c.days[r.k][j] > 0 ? 1 : 0), 0));
      const sorted = [...counts].sort((x, y) => x - y);
      const peak = counts.indexOf(sorted[sorted.length - 1]);
      this.summary = rows.length
        ? `${plural(rows.length, "site")}${this.where}, ${monthLabel(months[0])} to ${monthLabel(months[months.length - 1])}: ` +
          `in a typical month ${count(Math.round(quantile(sorted, 0.5)))} have a day with ${opt.phrase}; at most ${count(sorted[sorted.length - 1])} (${monthLabel(months[peak])}).`
        : "No sites.";
      const stops = rampStops();
      this.legend = {
        kind: "scale",
        title: `Days in the month with ${opt.phrase}`,
        gradient: `linear-gradient(90deg, ${stops.join(", ")})`,
        low: "1 day",
        mid: "",
        high: "every day",
        none: "",
      };
      if (rows.length) {
        this.addFigure(mine, "coverage", "Coverage", {
          kind: "coverage",
          name: slug("coverage", key.replace(",", "-"), this.region),
          title: `Days with ${opt.phrase}${this.where}, month by month`,
          subtitle: this.summary,
          months,
          z,
          counts,
          bands: groups.map((g) => ({ label: g.label, start: g.from, stop: g.to })),
          label: this.legend.title,
          cmap: "Blues",
        });
      }
      const el = await this.chart("explore-coverage", mine);
      if (!el) return;
      await drawCoverage(el, {
        x: months.map((m) => `${m}-15`),
        z,
        hover,
        counts,
        groups,
        onRow: (n) => rows[n] && this.openSite(T.site_id[rows[n].i]),
      });
    },

    // ---- Watershed: what the land and water use upstream go with ------------------------
    // GAGES 3 describes the basin above each gage: row crops, cities, discharges, canals,
    // dams... For the measure on show: how each factor rank-correlates with it across the
    // sites (with a 95% interval), the chosen factor against it site by site, and a map of
    // the factor (research figure 18).
    setFactor(key) {
      if (key === this.fx) return;
      this.fx = key;
      this.draw();
      this.sync();
    },

    async drawWatershedView(mine) {
      const m = this.info;
      this.legend = null;
      if (!m) return;
      const F = await this.factorsFor();
      if (mine !== drawSeq) return;
      this.factorSource = F.source;
      const pos = new Map(F.site_id.map((id, k) => [id, k]));
      const col = (key) => {
        const c = F[key] || [];
        return T.site_id.map((id) => (pos.has(id) ? c[pos.get(id)] : null));
      };
      const ref = col("reference");
      const base = this.rows();
      const known = base.filter((i) => ref[i] === true || ref[i] === false);
      this.basinCounts = {
        all: base.length,
        ref: known.filter((i) => ref[i] === true).length,
        other: known.filter((i) => ref[i] === false).length,
      };
      const idx = this.basins === "ref" ? known.filter((i) => ref[i] === true) : this.basins === "other" ? known.filter((i) => ref[i] === false) : base;
      const Y = T[m.key] || [];
      const X = {};
      const rank = {};
      for (const f of F.factors) {
        X[f.key] = col(f.key);
        rank[f.key] = col(`${f.key}_rank`);
      }

      // 1. Each factor's rank correlation with the measure, strongest positive first.
      const rows = F.factors.map((f) => ({ ...f, ...spearmanInterval(idx.map((i) => X[f.key][i]), idx.map((i) => Y[i])) }));
      rows.sort((a, b) => (b.rho ?? -2) - (a.rho ?? -2));
      const fx = rows.some((r) => r.key === this.fx) ? this.fx : rows[0]?.key;
      const f = rows.find((r) => r.key === fx);
      const reach = Math.max(0.5, ...rows.flatMap((r) => [r.rho, r.lo, r.hi]).filter((v) => !missing(v)).map(Math.abs));
      const span = Math.ceil(reach * 4) / 4;
      const at = (v) => `${((v + span) / (2 * span)) * 100}%`;
      this.factorRows = rows.map((r) => ({
        key: r.key,
        label: r.label,
        unit: r.unit,
        definition: r.definition,
        selected: r.key === fx,
        rho: r.rho,
        text: r.rho === null ? "–" : signed(r.rho),
        n: r.n,
        sign: r.rho > 0 ? "pos" : r.rho < 0 ? "neg" : "",
        dot: r.rho === null ? null : at(r.rho),
        from: r.lo === null ? null : at(r.lo),
        width: r.lo === null ? null : `${((r.hi - r.lo) / (2 * span)) * 100}%`,
        zero: at(0),
        title:
          r.rho === null
            ? `${r.label}: too few sites (${r.n})`
            : `${r.label}: rank correlation ${signed(r.rho)}` + (r.lo === null ? "" : `, 95% interval ${signed(r.lo)} to ${signed(r.hi)}`) + `, ${plural(r.n, "site")}`,
      }));
      this.factorScale = { low: signed(-span), high: signed(span) };
      const shown = rows.filter((r) => r.rho !== null && r.lo !== null);
      const top = shown[0];
      const bottom = shown[shown.length - 1];
      // Land and water use only: drainage area (listed for reference) nearly every gage has.
      const withAny = idx.filter((i) => F.factors.some((g) => g.key !== "drainage_km2" && !missing(X[g.key][i]))).length;
      const basinText = { all: "", ref: ", reference-quality basins", other: ", other basins" }[this.basins];
      this.summary =
        `${this.periodLabel}${this.where}${basinText}: ${count(withAny)} of ${plural(idx.length, "site")} have watershed factors` +
        (top && top.rho > 0 ? `; ${top.label.toLowerCase()} go${top.label.endsWith("s") ? "" : "es"} with it most (${signed(top.rho)})` : "") +
        (bottom && bottom.rho < 0 && bottom !== top ? `, ${bottom.label.toLowerCase()} against it most (${signed(bottom.rho)})` : "") +
        (!shown.length && withAny ? "; ranking them takes at least 10 sites with a value" : "") +
        ".";
      this.factorNote = `How consistently each factor rises (right) or falls (left) with ${inSentence(m.label)}, across the sites: Spearman's rank correlation, with its 95% interval. Click a factor to see it site by site.`;
      this.addFigure(mine, "ranked", "What goes with it", {
        kind: "ranked",
        name: slug("watershed", this.period, m.key, this.lagSlug(m), this.basins !== "all" && this.basins, this.region),
        title: `Watershed factors and ${inSentence(m.label)}${this.lagText(m)}, ${this.periodLabel}${this.where}${basinText}`,
        subtitle: this.summary,
        rows: rows.map((r) => ({ label: r.unit ? `${r.label} (${r.unit})` : r.label, rho: r.rho, lo: r.lo, hi: r.hi, n: r.n, selected: r.key === fx })),
        xlabel: `Spearman's rank correlation with ${m.sym ? figAxis(m, false) : inSentence(axisTitle(m, false))}`,
        gages3: true,
      });
      if (!f) return;

      // 2. The chosen factor against the measure, site by site.
      const XF = X[fx];
      const order = idx.filter((i) => !missing(XF[i]) && !missing(Y[i]));
      const xs = order.map((i) => XF[i]);
      const ys = order.map((i) => Y[i]);
      const logX = allPositive(xs) && wantsLog(xs);
      const logY = m.kind === "level" && allPositive(ys) && wantsLog(ys);
      const refColour = token("--viz-3");
      const color = T.site_id.map((_, i) => (ref[i] ? refColour : token("--viz-1")));
      const rankText = (i) => (rank[fx][i] ? ` (${rank[fx][i]} among streams its size in its ecoregion)` : "");
      const text = new Array(T.site_id.length);
      for (const i of order) {
        text[i] = [
          `<b>${esc(T.name[i])}</b>`,
          `${esc(f.label)}: <b>${esc(factorText(f, XF[i]))}</b>${esc(rankText(i))}`,
          `${esc(m.label)}: <b>${esc(withUnit(m, Y[i]))}</b>`,
          ref[i] ? "Reference-quality basin (GAGES 3)" : "",
          esc(this.place(i)),
          "<i>Click for the site's page</i>",
        ]
          .filter(Boolean)
          .join("<br>");
      }
      let panels = null;
      if (this.split && this.canSplit) {
        panels = this.regionChips
          .map((r) => {
            const set = new Set(order.filter((i) => T.huc2[i] === r.code));
            return { code: r.code, name: r.name, set, idx: order.filter((i) => set.has(i)) };
          })
          .filter((p) => p.idx.length);
      }
      const nRef = order.filter((i) => ref[i]).length;
      this.wscatter = {
        title: `${f.label} against ${inSentence(m.label)}`,
        note: `Each dot is a site: across, ${inSentence(f.label)} (${f.unit || "as GAGES 3 gives it"}); up, ${inSentence(m.label)}. ${count(order.length)} sites have both${nRef && this.basins === "all" ? `; ${count(nRef)} in green are reference-quality basins` : ""}.`,
      };
      const xTitle = `${f.label}${f.unit ? ` (${f.unit})` : ""}${logX ? ", log scale" : ""}`;
      this.addFigure(mine, "wscatter", `${f.label} against the measure`, {
        kind: "scatter",
        name: slug("watershed", fx, m.key, this.period, this.lagSlug(m), panels && "regions"),
        title: `${f.label} against ${inSentence(m.label)}${this.lagText(m)}, ${this.periodLabel}${this.where}${basinText}`,
        subtitle: `${count(order.length)} sites; rank correlation ${f.rho === null ? "–" : signed(f.rho)}${f.lo === null ? "" : ` (95% interval ${signed(f.lo)} to ${signed(f.hi)})`}.`,
        x: this.nums(idx, XF),
        y: this.nums(idx, Y),
        region: this.regionsOf(idx),
        xlabel: xTitle,
        ylabel: figAxis(m, logY),
        logx: logX,
        logy: logY,
        split: Boolean(panels),
        gages3: true,
      });

      // 3. The factor on the map, regions shaded (research figure 18).
      const has = idx.filter((i) => !missing(XF[i]));
      const none = idx.filter((i) => missing(XF[i]));
      const sorted = sortedValues(has.map((i) => XF[i]));
      const sc = colourScale(sorted, { title: xTitle.replace(/, log scale$/, "") });
      const mapColour = new Array(T.site_id.length).fill(null);
      for (const i of has) mapColour[i] = sc.at(XF[i]);
      this.wlegend = sorted.length
        ? {
            title: sc.title,
            gradient: `linear-gradient(90deg, ${sc.stops.join(", ")})`,
            low: `${sorted[0] < sc.lo ? "≤ " : ""}${value(sc.lo)}`,
            mid: value(sc.mid),
            high: `${sorted[sorted.length - 1] > sc.hi ? "≥ " : ""}${value(sc.hi)}`,
            none: none.length ? count(none.length) : "",
          }
        : null;
      if (sorted.length) {
        this.addFigure(mine, "wmap", `Map of ${inSentence(f.label)}`, {
          kind: "map",
          name: slug("watershed_map", fx, this.region),
          title: `${f.label}${f.unit ? ` (${f.unit})` : ""} upstream of each site${this.where}${basinText}`,
          subtitle: `${count(has.length)} of ${plural(idx.length, "site")} have a value. ${f.definition}`,
          lon: this.nums(idx, T.lon),
          lat: this.nums(idx, T.lat),
          value: this.nums(idx, XF),
          region: this.regionsOf(idx),
          scale: { lo: sc.lo, hi: sc.hi, log: sc.log, cmap: researchCmap({ factor: fx }), label: sc.title },
          shade: Object.keys(this.counts).filter(Boolean),
          focus: this.region || null,
          gages3: true,
        });
      }

      const el = await this.chart("explore-wscatter", mine);
      if (el) {
        await drawCompare(el, {
          x: XF,
          y: Y,
          ids: T.site_id,
          text,
          color: this.basins === "all" ? color : null,
          order: [...order.filter((i) => !ref[i]), ...order.filter((i) => ref[i])],
          xTitle,
          yTitle: axisTitle(m, logY),
          logX,
          logY,
          one: false,
          panels,
          onSite: (id) => this.openSite(id),
        });
      }
      const map = await this.chart("explore-wmap", mine);
      if (!map) return;
      const mapText = new Array(T.site_id.length);
      for (const i of idx) {
        mapText[i] = [
          `<b>${esc(factorText(f, XF[i]))}</b> · ${esc(inSentence(f.label))}${esc(rankText(i))}`,
          esc(T.name[i]),
          esc(this.place(i)),
          "<i>Click for the site's page</i>",
        ].join("<br>");
      }
      await drawMetricMap(map, {
        points: { lon: T.lon, lat: T.lat, ids: T.site_id, text: mapText },
        groups: [
          { idx: none, color: token("--viz-none"), empty: true },
          { idx: [...has].sort((a, b) => XF[a] - XF[b]), color: mapColour },
        ],
        outlines: OUT,
        shaded: Object.keys(this.counts),
        selected: this.region || null,
        bounds: this.frameFor(idx).bounds,
        onSite: (id) => this.openSite(id),
      });
    },

    get mapLabel() {
      return this.info ? `Map: ${this.info.label}, ${this.periodLabel}. ${this.summary}` : "Map";
    },

    // ---- table --------------------------------------------------------------------------
    buildTable(idx, m) {
      const cols = [{ key: "name", label: "Site", text: true }];
      cols.push({ key: "state", label: "State", text: true });
      cols.push({ key: "huc2", label: "Region", text: true });
      cols.push({ key: m.key, label: m.label, m, current: true });
      for (const x of this.mainMeasures) {
        if (x.key === m.key) continue;
        const label = x.driver ? `Explained by ${inSentence(this.variables.find((v) => v.key === x.driver)?.label || x.driver)}` : x.label;
        cols.push({ key: x.key, label: x.kind === "level" && x.unit ? `${label} (${x.unit})` : label, m: x });
      }
      const d0 = this.drivers[0];
      if (d0 && m.key !== `paired_days_${d0.key}` && T[`paired_days_${d0.key}`]) {
        cols.push({ key: `paired_days_${d0.key}`, label: "Days with both", m: { kind: "days" } });
      }
      for (const v of this.variables) {
        if (T[`codes_${v.key}`]) cols.push({ key: `codes_${v.key}`, label: `${v.label} codes`, text: true });
      }
      const show = cols.slice(1);
      this.tableCols = cols;
      this.tableRows = idx.map((i) =>
        Object.freeze({
          id: T.site_id[i],
          i,
          name: T.name[i] || T.site_id[i],
          number: T.site_number[i],
          find: `${T.name[i]} ${T.site_number[i]} ${T.state[i]} ${T.county?.[i] || ""}`.toLowerCase(),
          show: show.map((c) => {
            const v = T[c.key]?.[i];
            if (c.text) return v ? String(v).replace(/,(?=\S)/g, ", ") : "–";
            return formatValue(c.m, v);
          }),
        }),
      );
      this.showAll = false;
    },

    sortBy(key) {
      const current = this.sortKey || this.info?.key;
      if (current === key) this.sortDir = -this.sortDir;
      else {
        this.sortKey = key;
        this.sortDir = this.tableCols.find((c) => c.key === key)?.text ? 1 : -1;
      }
    },

    sortState(key) {
      const current = this.sortKey || this.info?.key;
      if (current !== key) return "none";
      return this.sortDir > 0 ? "ascending" : "descending";
    },

    get filteredRows() {
      const q = this.search.trim().toLowerCase();
      const list = q ? this.tableRows.filter((r) => r.find.includes(q)) : this.tableRows;
      const key = this.sortKey || this.info?.key;
      const col = this.tableCols.find((c) => c.key === key);
      if (!col || !T) return list;
      const data = key === "name" ? null : T[key];
      const dir = this.sortDir;
      const get = (r) => (data ? data[r.i] : r.name);
      return [...list].sort((a, b) => {
        const x = get(a);
        const y = get(b);
        if (missing(x) || x === "") return missing(y) || y === "" ? 0 : 1;
        if (missing(y) || y === "") return -1;
        return (col.text ? String(x).localeCompare(String(y)) : x - y) * dir;
      });
    },

    get visibleRows() {
      const rows = this.filteredRows;
      return this.showAll ? rows : rows.slice(0, MAX_ROWS);
    },

    get tableCount() {
      const n = this.filteredRows.length;
      const shown = Math.min(n, this.showAll ? n : MAX_ROWS);
      return shown < n ? `Showing ${count(shown)} of ${plural(n, "site")}` : plural(n, "site");
    },

    get tableCsv() {
      const q = new URLSearchParams({ period: this.period, response: this.response, lag: this.lag });
      return `/api/studies/${this.study.id}/export/table.csv?${q}`;
    },

    // ---- the site page ------------------------------------------------------------------
    async openSite(id) {
      const dialog = document.getElementById("site-drawer");
      const mine = ++siteSeq;
      this.siteId = id;
      this.site = null;
      this.siteError = "";
      this.siteLoading = true;
      if (dialog && !dialog.open) dialog.showModal();
      this.sync();
      try {
        const d = await api(`/api/studies/${this.study.id}/sites/${encodeURIComponent(id)}`);
        if (mine !== siteSeq) return;
        S = d;
        if (d.site.site_id !== id) {
          this.siteId = d.site.site_id; // a bare USGS number in the address becomes the full id
          this.sync();
        }
        this.cqDriver = this.drivers[0]?.key || "";
        this.site = this.siteSummary();
        await this.$nextTick();
        await this.drawSite();
      } catch (e) {
        if (mine === siteSeq) this.siteError = e.message;
      } finally {
        if (mine === siteSeq) this.siteLoading = false;
      }
    },

    closeSite() {
      siteSeq += 1;
      for (const id of ["site-periods", "site-series", "site-cq"]) purge(document.getElementById(id));
      S = null;
      this.site = null;
      this.siteId = "";
      this.sync();
    },

    closeDrawer() {
      document.getElementById("site-drawer")?.close();
    },

    // A click on the dimmed page around the drawer closes it.
    backdrop(e) {
      const box = e.currentTarget.getBoundingClientRect();
      const inside = e.clientX >= box.left && e.clientX <= box.right && e.clientY >= box.top && e.clientY <= box.bottom;
      if (e.target === e.currentTarget && !inside) e.currentTarget.close();
    },

    result(period, metric, response, driver = "", lag = 0) {
      const r = S?.results;
      if (!r) return null;
      for (let i = 0; i < r.period.length; i++) {
        if (r.period[i] === period && r.metric[i] === metric && r.response[i] === response && (r.driver[i] || "") === driver && r.lag[i] === lag) {
          return { value: r.value[i], n: r.n?.[i], reason: r.reason?.[i] };
        }
      }
      return null;
    },

    siteSummary() {
      const st = S.site;
      const R = this.responseVar;
      const region = st.huc2 ? `region ${st.huc2}${this.regionNames[st.huc2] ? ` ${this.regionNames[st.huc2]}` : ""}` : "";
      const line = [
        `USGS ${st.site_number}`,
        [st.county, st.state].filter(Boolean).join(", "),
        region,
        missing(st.drainage_area) ? "" : `${value(st.drainage_area)} mi² drainage area`,
        st.site_type,
      ]
        .filter(Boolean)
        .join(" · ");
      const tiles = [];
      for (const d of this.drivers) {
        const x = this.result(this.period, "nmi", R.key, d.key, this.lag);
        const days = this.result(this.period, "paired_days", R.key, d.key, this.lag);
        tiles.push({
          label: `How much ${inSentence(d.label)} explains ${inSentence(R.label)}`,
          value: formatValue({ kind: "nmi" }, x?.value),
          note: missing(x?.value) ? "no value" : `${count(days?.value)} days with both`,
        });
      }
      for (const v of this.variables) {
        const x = this.result(this.period, "median", v.key);
        const days = this.result(this.period, "days", v.key);
        tiles.push({
          label: `Median ${inSentence(v.label)}`,
          value: formatValue({ kind: "level" }, x?.value),
          note: missing(x?.value) ? "no value" : `${v.unit} · ${plural(days?.value, "day")}`,
        });
      }
      const q = S.quality;
      const quality = q.variable.map((key, i) => {
        const v = this.variables.find((x) => x.key === key);
        const dropped = Object.keys(q)
          .filter((c) => c.startsWith("dropped_") && q[c][i] > 0)
          .map((c) => `${count(q[c][i])} ${c.slice(8).replace(/_/g, " ")}`);
        const flagged = Object.keys(q)
          .filter((c) => c.startsWith("flagged_") && q[c][i] > 0)
          .map((c) => `${count(q[c][i])} ${c.slice(8)}`);
        return {
          key,
          label: v?.label || key,
          codes: (q.codes?.[i] || "").replace(/,/g, ", "),
          days: count(q.days?.[i]),
          range: q.first?.[i] ? `${date(q.first[i])} – ${date(q.last[i])}` : "–",
          flagged: flagged.join(", ") || "none",
          dropped: dropped.join(", ") || "none",
        };
      });
      const codeVars = [...new Set(S.codes?.variable || [])];
      const panels = codeVars.length + this.variables.length;
      const seriesNote =
        (codeVars.length ? "Each USGS code on its own first, then the combined series the results use. " : "") +
        `Shown over the ${inSentence(R.label)} record, after the study's data rules.`;
      return {
        seriesNote,
        name: st.name || st.site_id,
        line,
        tiles,
        quality,
        codeVars,
        usgsUrl: `https://waterdata.usgs.gov/monitoring-location/${encodeURIComponent(st.site_id)}/`,
        dailyCsv: `/api/studies/${this.study.id}/export/daily.csv?site=${encodeURIComponent(st.site_id)}`,
        seriesHeight: 40 + panels * 150,
        hasDaily: S.daily.date.length > 0,
      };
    },

    get cqTitle() {
      const d = this.variables.find((v) => v.key === this.cqDriver);
      const R = this.responseVar;
      return d && R ? `${R.label} against ${inSentence(d.label)}` : "";
    },

    setCqDriver(k) {
      this.cqDriver = k;
      this.drawSite();
    },

    async drawSite() {
      if (!S || !this.site) return;
      const R = this.responseVar;
      const m = this.info;
      const colors = seriesColors();
      try {
        // The measure across the 17 periods.
        const el1 = document.getElementById("site-periods");
        if (el1 && m && this.periods.length) {
          const resp = m.driver ? R.key : m.variable;
          const values = this.periods.map((p) => {
            const x = this.result(p.key, m.metric, resp, m.driver || "", m.driver ? this.lag : 0);
            return missing(x?.value) ? null : x.value;
          });
          await drawPeriods(el1, {
            keys: this.periods.map((p) => p.key),
            names: this.periods.map((p) => p.label),
            short: this.periods.map((p) => TICKS[p.key] || p.label),
            tiny: this.periods.map((p) => TINY[p.key] || p.label),
            values,
            current: this.period,
            format: (v) => withUnit(m, v),
            title: m.kind === "level" && m.unit ? m.unit : m.kind === "nmi" ? "0 to 1" : "",
          });
        }
        // Daily values: each code (where a variable combines several), then each variable.
        const el2 = document.getElementById("site-series");
        if (el2 && this.site.hasDaily) {
          const panels = [];
          const c = S.codes;
          // One scale per variable, so its codes and its combined series read alike.
          const logOf = (key) => seriesLog(S.daily[key] || []);
          for (const key of this.site.codeVars) {
            const v = this.variables.find((x) => x.key === key);
            const codes = [...new Set(c.code.filter((_, i) => c.variable[i] === key))].sort();
            panels.push({
              title: `${v?.label || key}, each USGS code`,
              unit: v?.unit || "",
              points: true,
              log: logOf(key),
              series: codes.map((code, k) => {
                const x = [];
                const y = [];
                for (let i = 0; i < c.code.length; i++) {
                  if (c.variable[i] === key && c.code[i] === code) {
                    x.push(c.time[i]);
                    y.push(c.value[i]);
                  }
                }
                return { name: code, x, y, color: colors[k % colors.length] };
              }),
            });
          }
          const order = [R, ...this.drivers];
          for (const v of order) {
            if (!S.daily[v.key]) continue;
            panels.push({
              title: this.site.codeVars.includes(v.key) ? `${v.label}, combined` : v.label,
              unit: v.unit,
              log: logOf(v.key),
              series: [{ name: v.label, x: S.daily.date, y: S.daily[v.key], color: v.key === R.key ? colors[0] : token("--text-2") }],
            });
          }
          // Shown over the response's record: the days the results can use.
          const y = S.daily[R.key] || [];
          const first = y.findIndex((v) => !missing(v));
          let last = y.length - 1;
          while (last > first && missing(y[last])) last -= 1;
          const range = first >= 0 ? pad(S.daily.date[first], S.daily.date[last]) : null;
          await drawSeries(el2, panels, { range });
        }
        // The response against one driver, on days with both.
        const el3 = document.getElementById("site-cq");
        const d = this.variables.find((v) => v.key === this.cqDriver);
        if (el3 && d && S.daily[R.key] && S.daily[d.key]) {
          const x = [];
          const y = [];
          const a = S.daily[d.key];
          const b = S.daily[R.key];
          for (let i = 0; i < a.length; i++) {
            if (!missing(a[i]) && !missing(b[i])) {
              x.push(a[i]);
              y.push(b[i]);
            }
          }
          await drawScatter(el3, { x, y, xTitle: d.label, yTitle: R.label, xUnit: d.unit, yUnit: R.unit });
        }
      } catch (e) {
        this.siteError = e.message;
      }
    },

    count,
    plural,
  };
}
