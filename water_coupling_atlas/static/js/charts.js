// The site page's charts: daily values (each code, the combined series, the drivers),
// one variable against another, and a metric across the 17 periods. Plotly draws them,
// with every colour taken from the stylesheet so they follow the theme.

import { esc, loadPlotly, token } from "./map.js";

export const CONFIG = { displayModeBar: false, responsive: true, scrollZoom: false };

// Series colours in a fixed order (never cycled past what the palette has).
export function seriesColors() {
  return [token("--viz-1"), token("--viz-2"), token("--viz-3")];
}

export function axis(extra = {}) {
  return {
    gridcolor: token("--viz-grid"),
    linecolor: token("--viz-axis"),
    zeroline: false,
    showline: true,
    ticks: "outside",
    tickcolor: token("--viz-axis"),
    ticklen: 4,
    tickfont: { size: 11, color: token("--text-3") },
    title: { font: { size: 12, color: token("--text-2") }, standoff: 8 },
    automargin: true,
    fixedrange: true,
    ...extra,
  };
}

// A log axis labelled at 1, 2 and 5 of each decade (only 1s when it spans many decades),
// written out in full: 0.5, not a bare "5".
export function scale(log, values = []) {
  if (!log) return { type: "linear" };
  let lo = Infinity;
  let hi = -Infinity;
  for (const v of values) {
    if (v > 0) {
      lo = Math.min(lo, v);
      hi = Math.max(hi, v);
    }
  }
  if (!(hi > lo)) return { type: "log" };
  const vals = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) {
    for (const m of [1, 2, 5]) {
      const v = Number((m * 10 ** e).toPrecision(3));
      if (v >= lo / 1.2 && v <= hi * 1.2) vals.push(v);
    }
  }
  const ticks = vals.length > 8 ? vals.filter((v) => /^1/.test(String(v).replace(/^0\.0*/, ""))) : vals;
  const text = ticks.map((v) => (v >= 1000 ? v.toLocaleString("en-US") : String(v)));
  return { type: "log", tickvals: ticks, ticktext: text };
}

export function base(extra = {}) {
  return {
    margin: { l: 8, r: 8, t: 8, b: 8 },
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: token("--font"), color: token("--text"), size: 12 },
    hoverlabel: {
      bgcolor: token("--surface"),
      bordercolor: token("--border-strong"),
      font: { family: token("--font"), color: token("--text"), size: 12 },
      align: "left",
    },
    showlegend: false,
    dragmode: false,
    ...extra,
  };
}

// Points for sparse series (grab samples), a line for near-daily ones.
function mode(y) {
  let have = 0;
  for (const v of y) if (v !== null && v !== undefined) have += 1;
  return have / Math.max(1, y.length) >= 0.9 ? "lines" : "markers";
}

// A time series reads better on a log axis when it is positive and spans more than ~10x
// (1st to 99th percentile), as concentrations and flows usually do.
export function seriesLog(values) {
  const v = values.filter((x) => x !== null && x !== undefined && !Number.isNaN(x)).sort((a, b) => a - b);
  if (v.length < 3 || v[0] <= 0) return false;
  const q = (p) => v[Math.min(v.length - 1, Math.floor(p * (v.length - 1)))];
  return q(0.99) / q(0.01) > 10;
}

// Daily values as small multiples sharing one time axis. Each panel is
// { title, unit, points, log, series: [{ name, x, y, color }] }: its title sits above it, a
// panel with several series gets a legend, and `points` draws dots even for daily data
// (so overlapping codes stay visible). `range` is the time span to show.
export async function drawSeries(el, panels, { range = null } = {}) {
  const Plotly = await loadPlotly();
  const H = el.offsetHeight || 400;
  const gap = 34 / H; // room for the next panel's title
  const h = (1 - 22 / H - gap * (panels.length - 1)) / panels.length;
  const layout = base({ margin: { l: 8, r: 8, t: 4, b: 8 }, hovermode: "closest", annotations: [] });
  const traces = [];
  let legend = false;
  panels.forEach((p, i) => {
    const top = 1 - 22 / H - i * (h + gap);
    const ax = i === 0 ? "" : String(i + 1);
    const all = p.series.flatMap((s) => s.y);
    layout[`yaxis${ax}`] = axis({
      domain: [top - h, top],
      ...scale(p.log ?? seriesLog(all), all),
      title: { text: esc(p.unit), font: { size: 11, color: token("--text-3") }, standoff: 6 },
    });
    layout[`xaxis${ax}`] = axis({
      anchor: `y${ax}`,
      matches: i === 0 ? undefined : "x",
      showticklabels: i === panels.length - 1,
      type: "date",
      range: range || undefined,
    });
    layout.annotations.push({
      text: `<b>${esc(p.title)}</b>`,
      xref: "paper",
      yref: "paper",
      x: 0,
      y: top,
      xanchor: "left",
      yanchor: "bottom",
      yshift: 3,
      showarrow: false,
      font: { size: 12, color: token("--text") },
    });
    for (const s of p.series) {
      const m = p.points ? "markers" : mode(s.y);
      if (p.series.length > 1) legend = true;
      traces.push({
        type: "scattergl",
        mode: m,
        name: s.name,
        x: s.x,
        y: s.y,
        xaxis: `x${ax}`,
        yaxis: `y${ax}`,
        showlegend: p.series.length > 1,
        hovertemplate: `%{x|%b %-d, %Y}: <b>%{y:.3~g}</b> ${esc(p.unit)}<extra>${esc(s.name)}</extra>`,
        line: { color: s.color, width: 1.3 },
        marker: { color: s.color, size: 4, opacity: p.series.length > 1 ? 0.6 : 0.85 },
      });
    }
  });
  if (legend) {
    layout.showlegend = true;
    layout.legend = {
      orientation: "h",
      x: 0,
      xanchor: "left",
      y: 1,
      yanchor: "bottom",
      font: { size: 11, color: token("--text-2") },
      bgcolor: "rgba(0,0,0,0)",
      itemsizing: "constant",
    };
    layout.margin.t = 28; // the legend sits above the first panel's title
  }
  await Plotly.react(el, traces, layout, CONFIG);
}

const positive = (a) => a.length > 0 && a.every((v) => v > 0);

// One variable against another, on the days both have a value: log-log when both are
// positive, as concentration-discharge (C-Q) plots usually are.
export async function drawScatter(el, { x, y, xTitle, yTitle, xUnit, yUnit }) {
  const Plotly = await loadPlotly();
  const trace = {
    type: "scattergl",
    mode: "markers",
    x,
    y,
    hovertemplate: `%{y:.3~g} ${esc(yUnit)} at %{x:.3~g} ${esc(xUnit)}<extra></extra>`,
    marker: { color: token("--viz-1"), size: 5, opacity: 0.55 },
  };
  const layout = base({
    xaxis: axis({ ...scale(positive(x), x), title: { text: `${esc(xTitle)} (${esc(xUnit)})` } }),
    yaxis: axis({ ...scale(positive(y), y), title: { text: `${esc(yTitle)} (${esc(yUnit)})` } }),
    hovermode: "closest",
  });
  await Plotly.react(el, [trace], layout, CONFIG);
}

// A metric across the periods: full record, the four seasons, then the twelve months.
// `current` is the period the page is showing; it is drawn larger, in the accent colour.
// `short` labels the axis ("Jan"), `tiny` does on a narrow screen ("J"), `names` hover.
export async function drawPeriods(el, { keys, names, short, tiny, values, current, format, title }) {
  const Plotly = await loadPlotly();
  const have = values.map((v) => v !== null && v !== undefined);
  const color = keys.map((k) => (k === current ? token("--accent") : token("--viz-1")));
  const size = keys.map((k) => (k === current ? 13 : 9));
  const trace = {
    type: "scatter",
    mode: "markers",
    x: keys,
    y: values,
    customdata: names,
    text: values.map((v, i) => (have[i] ? format(v) : "")),
    hovertemplate: "%{customdata}: <b>%{text}</b><extra></extra>",
    marker: { color, size, line: { color: token("--surface"), width: 1.5 } },
    cliponaxis: false,
  };
  const narrow = el.offsetWidth < 560;
  const layout = base({
    xaxis: axis({
      type: "category",
      tickangle: 0,
      showgrid: false,
      tickvals: keys,
      ticktext: narrow ? tiny : short,
      tickfont: { size: 10, color: token("--text-3") },
    }),
    yaxis: axis({ title: { text: esc(title) }, rangemode: "tozero" }),
    hovermode: "closest",
    shapes: [5, 1].map((x) => ({
      type: "line",
      xref: "x",
      yref: "paper",
      x0: x - 0.5,
      x1: x - 0.5,
      y0: 0,
      y1: 1,
      line: { color: token("--viz-grid"), width: 1, dash: "dot" },
    })),
  });
  await Plotly.react(el, [trace], layout, CONFIG);
}

export function purge(el) {
  if (window.Plotly && el) window.Plotly.purge(el);
}
