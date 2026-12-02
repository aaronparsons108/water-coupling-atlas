// Explore: a built study's results on a map or in a table, for any period, region and
// measure, and a page for each site. Everything chosen is kept in the address (after the
// "?"), so a view can be bookmarked or shared and comes back as it was.

import { api } from "./api.js";
import { drawPeriods, drawScatter, drawSeries, purge, seriesColors, seriesLog } from "./charts.js";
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

// Every measure the table has for one response, in plain words. `main` ones are chips;
// the rest sit under "More".
export function catalog(vars, response, columns = null) {
  const R = vars.find((v) => v.key === response) || vars[0];
  if (!R) return [];
  const r = inSentence(R.label);
  const drivers = vars.filter((v) => v.key !== R.key);
  const out = [];
  const pair = (d, metric, kind, label, name, formal, unit = "", main = false) =>
    out.push({ key: `${metric}_${d.key}`, metric, kind, driver: d.key, label, name, formal, unit, main });
  const single = (v, metric, kind, label, name, formal, unit, main = false) =>
    out.push({ key: `${metric}_${v.key}`, metric, kind, variable: v.key, label, name, formal, unit, main });

  for (const d of drivers) {
    const dl = inSentence(d.label);
    pair(d, "nmi", "nmi", `How much ${dl} explains ${r}`, `of ${r} explained by ${dl}`,
      `Normalized mutual information U(${R.label} | ${d.label}), bias-corrected: 0 means unrelated, 1 means ${dl} fully determines ${r}.`, "", true);
  }
  for (const v of vars) {
    single(v, "median", "level", `Median ${inSentence(v.label)}`, `median ${inSentence(v.label)}`,
      "The median of the daily values in the period.", v.unit, true);
  }
  for (const d of drivers) {
    const dl = inSentence(d.label);
    pair(d, "mi", "nmi", `Mutual information, ${dl} and ${r}`, "mutual information (nats)",
      "k-nearest-neighbour estimate of the mutual information, in nats: the research's I(Q;C).", "nats");
    pair(d, "nmi_fd", "nmi", `How much ${dl} explains ${r}, uncorrected`, "uncorrected normalized MI",
      "Freedman-Diaconis binned U(R|D) without the bias correction, for comparison.");
    pair(d, "nmi_p", "p", `Chance the ${dl} link is random`, "p-value",
      "Share of 100 shuffles of the days that explained as much: a permutation p-value.");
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

export function quantile(sorted, p) {
  if (!sorted.length) return null;
  const x = p * (sorted.length - 1);
  const i = Math.floor(x);
  const j = Math.min(i + 1, sorted.length - 1);
  return sorted[i] + (sorted[j] - sorted[i]) * (x - i);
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

function missing(v) {
  return v === null || v === undefined || Number.isNaN(v);
}

export function explore(getStudy) {
  // Kept out of Alpine's reactivity: tables and outlines can be large.
  let T = null; // the table being shown, column by column
  let S = null; // the open site's detail
  let OUT = []; // region outlines
  const tables = new Map();
  const pooled = new Map();
  let seq = 0;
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

    periods: [],
    regionNames: {},
    counts: {},
    total: 0,
    version: 0,
    loading: true,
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
      this.view = p.view === "table" ? "table" : "map";
      this.period = p.period || "full";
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

    check() {
      if (this.periods.length && !this.periods.some((p) => p.key === this.period)) this.period = "full";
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
      const old = this.info;
      const was = this.response;
      this.response = k;
      // Swapping keeps the same question the other way round: "how much streamflow
      // explains nitrate" becomes "how much nitrate explains streamflow".
      if (old?.driver === k) this.metric = `${old.metric}_${was}`;
      this.threshold = null;
      this.load();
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
      if (this.siteId) q.set("site", this.siteId);
      const tail = q.toString();
      const url = `#/study/${encodeURIComponent(s.id)}${tail ? `?${tail}` : ""}`;
      if (location.hash !== url) history.replaceState(null, "", url);
    },

    // ---- data ---------------------------------------------------------------------------
    async load() {
      const s = this.study;
      if (!s?.build) return;
      const key = `${this.period}|${this.response}|${this.lag}`;
      const mine = ++seq;
      this.loading = true;
      try {
        if (!tables.has(key)) {
          const q = new URLSearchParams({ period: this.period, response: this.response, lag: this.lag });
          tables.set(
            key,
            api(`/api/studies/${s.id}/table?${q}`).catch((e) => {
              tables.delete(key);
              throw e;
            }),
          );
        }
        const t = await tables.get(key);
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

    hover(m, i, v) {
      const head = missing(v)
        ? `<b>No value</b> · ${esc(this.reasonText(m, i))}`
        : `<b>${esc(withUnit(m, v))}</b> · ${esc(m.name)}`;
      const where = [`USGS ${T.site_number[i]}`, T.state[i], T.huc2[i] ? `region ${T.huc2[i]}` : ""]
        .filter(Boolean)
        .join(" · ");
      const days = m.driver ? T[`paired_days_${m.driver}`]?.[i] : T[`days_${m.variable}`]?.[i];
      const dayText = missing(days) ? "" : ` · ${count(days)} ${m.driver ? "days with both" : "days"}`;
      return `${head}<br>${esc(T.name[i])}<br>${esc(where + dayText)}<br><i>Click for the site's page</i>`;
    },

    async draw() {
      const m = this.info;
      if (!T || !m) return;
      const idx = this.rows();
      const vals = T[m.key] || [];
      const has = idx.filter((i) => !missing(vals[i]));
      const none = idx.filter((i) => missing(vals[i]));
      const sorted = has.map((i) => vals[i]).sort((a, b) => a - b);
      const med = quantile(sorted, 0.5);

      const where = this.region ? ` in region ${this.region} ${this.regionNames[this.region] || ""}`.trimEnd() : "";
      this.summary =
        `${this.periodLabel}${where}: ${count(has.length)} of ${plural(idx.length, "site")} ` +
        `${idx.length === 1 ? "has" : "have"} a value` +
        (med === null ? "." : `; the median is ${withUnit(m, med)}.`);

      if (this.view === "table") this.buildTable(idx, m);
      if (this.view !== "map") return;

      // Colours: a scale (5th to 95th percentile, log when the values span decades), or
      // two colours either side of a threshold. Sites without a value get their own mark.
      const color = new Array(T.site_id.length).fill(null);
      let groups;
      this.autoThreshold = niceRound(med);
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
      }

      // Frame: the region chosen; or the sites, when they sit in one part of the lower 48;
      // else the whole country (with Alaska and Hawaii as insets).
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
