// The charts of Explore's other views: one measure against another (Compare), a measure's
// spread by group (Spread), through the year and every pair in every period (Seasons), and
// when the data overlap (Coverage). explore.js shapes the data; these only draw it, in the
// stylesheet's colours so they follow the theme. A click on a site's dot (or row) opens
// the site page.

import { CONFIG, axis, base, scale } from "./charts.js";
import { alpha, esc, loadPlotly, rampStops, token } from "./map.js";

const ring = (width = 1) => ({ color: token("--surface"), width });

// One click handler per chart element (charts are redrawn in place with Plotly.react).
function onClick(el, fn) {
  el._onClick = fn;
  if (el._clickBound || !el.on) return;
  el._clickBound = true;
  el.on("plotly_click", (e) => {
    const p = e?.points?.[0];
    if (p && el._onClick) el._onClick(p);
  });
}

// Plotly doesn't wrap axis titles, and a long measure name ("Mutual information, streamflow
// and nitrate + nitrite, log scale") runs off a short chart. Break it onto lines that fit
// `px` (about 6.8px a character at 12px), escaped and joined with <br>.
export function wrapTitle(text, px) {
  const max = Math.max(18, Math.floor(px / 6.8));
  const lines = [];
  let line = "";
  for (const word of String(text || "").split(" ")) {
    if (line && line.length + 1 + word.length > max) {
      lines.push(line);
      line = word;
    } else line = line ? `${line} ${word}` : word;
  }
  if (line) lines.push(line);
  return lines.map(esc).join("<br>");
}

// An axis title in the house style (axis() sets it, but a `title` passed over it replaces it).
const titled = (text, px) => ({ text: wrapTitle(text, px), font: { size: 12, color: token("--text-2") }, standoff: 8 });

function extent(values) {
  let lo = Infinity;
  let hi = -Infinity;
  for (const v of values) {
    if (v === null || v === undefined || Number.isNaN(v)) continue;
    if (v < lo) lo = v;
    if (v > hi) hi = v;
  }
  return lo <= hi ? [lo, hi] : null;
}

// ---- Compare ----------------------------------------------------------------------------
// One dot per site: x against y. `order` lists the sites to draw (low colour first, so the
// prominent end sits on top). `panels` splits them into small multiples, one per region,
// each drawn over every other site in grey so it reads in context. `one` adds a 1:1 line.
export async function drawCompare(el, spec) {
  const Plotly = await loadPlotly();
  const { x, y, ids, text, color, order, xTitle, yTitle, logX, logY, one, panels, onSite } = spec;
  const c1 = token("--viz-1");
  const xs = order.map((i) => x[i]);
  const ys = order.map((i) => y[i]);
  const both = extent([...xs, ...ys]);

  const dots = (idx, ax, size = 9) => ({
    type: "scatter",
    mode: "markers",
    x: idx.map((i) => x[i]),
    y: idx.map((i) => y[i]),
    customdata: idx.map((i) => ids[i]),
    text: idx.map((i) => text[i]),
    hovertemplate: "%{text}<extra></extra>",
    xaxis: `x${ax}`,
    yaxis: `y${ax}`,
    marker: { size, color: color ? idx.map((i) => color[i]) : c1, opacity: 0.9, line: ring() },
  });
  const line = (ax) =>
    one && both
      ? [
          {
            type: "scatter",
            mode: "lines",
            x: both,
            y: both,
            xaxis: `x${ax}`,
            yaxis: `y${ax}`,
            line: { color: token("--text-3"), width: 1, dash: "dash" },
            hoverinfo: "skip",
          },
        ]
      : [];

  let layout;
  let traces;
  if (!panels) {
    el.style.height = "";
    traces = [...line(""), dots(order, "")];
    layout = base({
      xaxis: axis({ ...scale(logX, xs), title: titled(xTitle, (el.offsetWidth || 600) - 90) }),
      yaxis: axis({ ...scale(logY, ys), title: titled(yTitle, (el.offsetHeight || 400) - 70) }),
      margin: { l: 8, r: 12, t: 8, b: 8 },
      hovermode: "closest",
    });
  } else {
    const width = el.offsetWidth || 600;
    const cols = width >= 760 ? 3 : 2;
    const rows = Math.ceil(panels.length / cols);
    const ph = width >= 760 ? 190 : 150; // each panel's plot height, px
    const head = 20; // its title
    const gap = 24; // room for tick labels between rows
    const M = { l: 64, r: 8, t: 6, b: 46 };
    const H = rows * (head + ph) + (rows - 1) * gap + M.t + M.b;
    el.style.height = `${H}px`;
    const P = H - M.t - M.b;
    const W = width - M.l - M.r;
    const gx = 16 / W;
    const w = (1 - gx * (cols - 1)) / cols;
    traces = [];
    layout = base({ margin: M, hovermode: "closest", annotations: [] });
    const narrow = width < 560;
    const sx = scale(logX, xs);
    const sy = scale(logY, ys);
    panels.forEach((p, k) => {
      const r = Math.floor(k / cols);
      const c = k % cols;
      const ax = k === 0 ? "" : String(k + 1);
      const top = 1 - (r * (head + ph + gap) + head) / P;
      const x0 = c * (w + gx);
      layout[`xaxis${ax}`] = axis({
        ...sx,
        domain: [x0, x0 + w],
        anchor: `y${ax}`,
        matches: k ? "x" : undefined,
        showticklabels: k + cols >= panels.length,
      });
      layout[`yaxis${ax}`] = axis({
        ...sy,
        domain: [top - ph / P, top],
        anchor: `x${ax}`,
        matches: k ? "y" : undefined,
        showticklabels: c === 0,
      });
      layout.annotations.push({
        text: narrow ? `<b>${esc(p.code)}</b> · ${p.idx.length}` : `<b>${esc(p.code)}</b> ${esc(p.name)} · ${p.idx.length}`,
        xref: "paper",
        yref: "paper",
        x: x0,
        y: top,
        xanchor: "left",
        yanchor: "bottom",
        yshift: 2,
        showarrow: false,
        font: { size: 11, color: token("--text") },
      });
      const rest = order.filter((i) => !p.set.has(i));
      traces.push({
        type: "scatter",
        mode: "markers",
        x: rest.map((i) => x[i]),
        y: rest.map((i) => y[i]),
        xaxis: `x${ax}`,
        yaxis: `y${ax}`,
        marker: { size: 5, color: alpha(token("--viz-none"), 0.28) },
        hoverinfo: "skip",
      });
      traces.push(...line(ax), dots(p.idx, ax, 7));
    });
    const title = (text, px, more) => ({
      text: wrapTitle(text, px),
      xref: "paper",
      yref: "paper",
      showarrow: false,
      font: { size: 12, color: token("--text-2") },
      ...more,
    });
    layout.annotations.push(title(xTitle, W, { x: 0.5, y: 0, yanchor: "top", yshift: -24 }));
    layout.annotations.push(title(yTitle, P, { x: 0, y: 0.5, xanchor: "center", xshift: -52, textangle: -90 }));
  }
  await Plotly.react(el, traces, layout, CONFIG);
  onClick(el, (p) => p.customdata && onSite(p.customdata));
}

// ---- Spread -----------------------------------------------------------------------------
// A measure in each group: a box from the lower to the upper quartile with the median,
// whiskers to the furthest sites within 1.5 box heights (as the research's matplotlib box
// plots), and every site as a dot, spread sideways a little (the same way every time).
// More than 12 groups lie on their side, one row each.
export async function drawSpread(el, { groups, values, ids, text, log, title, onSite }) {
  const Plotly = await loadPlotly();
  const c1 = token("--viz-1");
  const flat = groups.length > 12;
  const pos = (k) => k;
  const boxed = groups.map((g, k) => [g, k]).filter(([g]) => g.stats.n >= 2);
  const P = flat ? "y" : "x";
  const V = flat ? "x" : "y";
  const box = {
    type: "box",
    orientation: flat ? "h" : "v",
    [P]: boxed.map(([, k]) => pos(k)),
    q1: boxed.map(([g]) => g.stats.q1),
    median: boxed.map(([g]) => g.stats.median),
    q3: boxed.map(([g]) => g.stats.q3),
    lowerfence: boxed.map(([g]) => g.stats.lo),
    upperfence: boxed.map(([g]) => g.stats.hi),
    width: 0.56,
    fillcolor: alpha(c1, 0.12),
    line: { color: c1, width: 1.5 },
    hoverinfo: "skip",
  };
  const jitter = (id) => {
    let h = 0;
    for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) | 0;
    return (((h >>> 0) % 1000) / 1000 - 0.5) * 0.42;
  };
  const px = [];
  const pv = [];
  const pid = [];
  const ptext = [];
  groups.forEach((g, k) => {
    for (const i of g.idx) {
      px.push(pos(k) + jitter(ids[i]));
      pv.push(values[i]);
      pid.push(ids[i]);
      ptext.push(text[i]);
    }
  });
  const dots = {
    type: "scatter",
    mode: "markers",
    [P]: px,
    [V]: pv,
    customdata: pid,
    text: ptext,
    hovertemplate: "%{text}<extra></extra>",
    marker: { size: 6, color: c1, opacity: 0.6, line: ring(0.6) },
  };
  const narrow = (el.offsetWidth || 600) < 560;
  const ticks = {
    tickvals: groups.map((_, k) => pos(k)),
    ticktext: groups.map((g) => (flat ? `${esc(g.tick)}  <span style="font-size:10px">${g.stats.n}</span>` : `${esc(g.tick)}<br><span style="font-size:10px">${g.stats.n}</span>`)),
    range: [-0.6, groups.length - 0.4],
    showgrid: false,
    tickfont: { size: narrow && !flat && groups.length > 8 ? 9 : 11, color: token("--text-2") },
  };
  if (flat) el.style.height = `${Math.max(300, 60 + groups.length * 26)}px`;
  else el.style.height = "";
  const room = flat ? (el.offsetWidth || 600) - 90 : (el.offsetHeight || 400) - 70;
  const valueAxis = axis({ ...scale(log, pv), title: titled(title, room) });
  const placeAxis = axis({ ...ticks, ...(flat ? { autorange: false, range: [groups.length - 0.4, -0.6] } : {}) });
  const layout = base({
    [`${P}axis`]: placeAxis,
    [`${V}axis`]: valueAxis,
    margin: { l: 8, r: 12, t: 8, b: 8 },
    hovermode: "closest",
  });
  await Plotly.react(el, [box, dots], layout, CONFIG);
  onClick(el, (p) => p.customdata && onSite(p.customdata));
}

// ---- Seasons ----------------------------------------------------------------------------
// A measure through the year: the sites' median in each month as a line, the middle half of
// the sites as a band, and the full record's median as a dashed line. `context` (when one
// region is shown) is every site's median, dotted, for comparison.
export async function drawProfile(el, { keys, ticks, tiny, median, p25, p75, text, full, fullText, context, title, log }) {
  const Plotly = await loadPlotly();
  const c1 = token("--viz-1");
  const muted = token("--text-3");
  const traces = [
    { type: "scatter", mode: "lines", x: keys, y: p75, line: { width: 0 }, hoverinfo: "skip", connectgaps: false },
    {
      type: "scatter",
      mode: "lines",
      x: keys,
      y: p25,
      line: { width: 0 },
      fill: "tonexty",
      fillcolor: alpha(c1, 0.16),
      hoverinfo: "skip",
      connectgaps: false,
    },
  ];
  if (full !== null && full !== undefined) {
    traces.push({
      type: "scatter",
      mode: "lines",
      x: [keys[0], keys[keys.length - 1]],
      y: [full, full],
      line: { color: muted, width: 1.2, dash: "dash" },
      hovertemplate: `${esc(fullText)}<extra></extra>`,
    });
  }
  if (context) {
    traces.push({
      type: "scatter",
      mode: "lines",
      x: keys,
      y: context.median,
      line: { color: muted, width: 1.5, dash: "dot" },
      text: context.text,
      hovertemplate: "%{text}<extra></extra>",
    });
  }
  traces.push({
    type: "scatter",
    mode: "lines+markers",
    x: keys,
    y: median,
    text,
    hovertemplate: "%{text}<extra></extra>",
    line: { color: c1, width: 2.5 },
    marker: { size: 9, color: c1, line: ring(1.5) },
  });
  const narrow = (el.offsetWidth || 600) < 560;
  const all = [...median, ...p25, ...p75, full].filter((v) => v !== null && v !== undefined);
  const layout = base({
    xaxis: axis({ type: "category", tickvals: keys, ticktext: narrow ? tiny : ticks, showgrid: false }),
    yaxis: axis({ ...scale(log, all), title: titled(title, (el.offsetHeight || 300) - 50), rangemode: log ? undefined : "tozero" }),
    margin: { l: 8, r: 12, t: 8, b: 8 },
    hovermode: "closest",
  });
  await Plotly.react(el, traces, layout, CONFIG);
}

// Every ordered pair (rows) in every period (columns): the median across the sites, darker
// for more. Values are written in the cells when they fit. On a phone each row's label sits
// in a gap above the row, so the cells get the whole width.
export async function drawPairs(el, { rows, keys, ticks, tiny, z, text, hover, onCell }) {
  const Plotly = await loadPlotly();
  const stops = rampStops();
  const colorscale = stops.map((c, i) => [i / (stops.length - 1), c]);
  const flat = z.flat().filter((v) => v !== null && v !== undefined);
  const [lo, hi] = extent(flat) || [0, 1];
  const width = el.offsetWidth || 600;
  const narrow = width < 560;
  const gap = narrow ? 22 : 2; // between rows; on a phone, room for the label above each
  const fits = (width - (narrow ? 16 : 170)) / keys.length >= 34;
  el.style.height = narrow ? `${32 + rows.length * (34 + gap)}px` : `${48 + rows.length * 38}px`;
  const trace = {
    type: "heatmap",
    x: keys,
    y: rows.map((_, i) => i),
    z,
    zmin: lo,
    zmax: hi > lo ? hi : lo + 1e-9,
    colorscale,
    showscale: false,
    xgap: 2,
    ygap: gap,
    text,
    texttemplate: fits ? "%{text}" : "",
    textfont: { size: 11 },
    customdata: hover,
    hovertemplate: "%{customdata}<extra></extra>",
  };
  const layout = base({
    xaxis: axis({
      type: "category",
      tickvals: keys,
      ticktext: narrow ? tiny : ticks,
      tickangle: 0,
      tickfont: { size: narrow ? 10 : 11, color: token("--text-3") },
      showgrid: false,
      showline: false,
      ticks: "",
    }),
    yaxis: axis({
      tickvals: rows.map((_, i) => i),
      ticktext: rows.map((r) => r.label),
      showticklabels: !narrow,
      autorange: "reversed",
      showgrid: false,
      showline: false,
      ticks: "",
      tickfont: { size: 11, color: token("--text-2") },
    }),
    margin: { l: 8, r: 8, t: narrow ? 6 : 4, b: 8 },
    hovermode: "closest",
    // Just above each row's cells (the row spans i ± 0.5, its cells start gap/2 inside).
    annotations: narrow
      ? rows.map((r, i) => ({
          text: r.label.replace(/<br>/g, " "),
          xref: "paper",
          yref: "y",
          x: 0,
          y: i - 0.5,
          xanchor: "left",
          yanchor: "bottom",
          yshift: -(gap / 2 - 1),
          showarrow: false,
          font: { size: 11, color: token("--text-2") },
        }))
      : [],
  });
  await Plotly.react(el, [trace], layout, CONFIG);
  onClick(el, (p) => onCell(p.y, keys.indexOf(p.x)));
}

// ---- Coverage ---------------------------------------------------------------------------
// One row per site, one column per month, darker for more of the month's days with data;
// above it, how many sites have data each month. `groups` labels runs of rows (regions).
export async function drawCoverage(el, { x, z, hover, counts, groups, onRow }) {
  const Plotly = await loadPlotly();
  const n = z.length;
  const c1 = token("--viz-1");
  const stops = rampStops();
  const colorscale = stops.map((c, i) => [i / (stops.length - 1), c]);
  const rowPx = n <= 60 ? 8 : n <= 200 ? 5 : n <= 600 ? 2 : 1;
  const top = 84;
  const gap = 26; // the count panel's own year labels, so a tall chart reads from the top
  const M = { l: 8, r: 8, t: 6, b: 34 };
  const heat = Math.max(160, n * rowPx);
  const H = top + gap + heat + M.t + M.b;
  el.style.height = `${H}px`;
  const P = H - M.t - M.b;
  const split = 1 - top / P;
  // Region codes down the side, only where a run of rows is tall enough to hold one.
  const labelled = groups.filter((g) => (g.to - g.from + 1) * rowPx >= 9);
  const traces = [
    {
      type: "heatmap",
      x,
      y: z.map((_, i) => i),
      z,
      zmin: 0,
      zmax: 1,
      colorscale,
      showscale: false,
      ygap: n <= 60 ? 1 : 0,
      text: hover,
      hovertemplate: "%{text}<extra></extra>",
      hoverongaps: false,
    },
    {
      type: "scatter",
      mode: "lines",
      x,
      y: counts,
      xaxis: "x2",
      yaxis: "y2",
      line: { color: c1, width: 1.5, shape: "hv" },
      fill: "tozeroy",
      fillcolor: alpha(c1, 0.15),
      hovertemplate: "%{x|%b %Y}: <b>%{y}</b> sites<extra></extra>",
    },
  ];
  const grid = token("--viz-grid");
  const layout = base({
    xaxis: axis({ type: "date", anchor: "y", showgrid: false }),
    xaxis2: axis({ type: "date", anchor: "y2", matches: "x", showgrid: false, tickfont: { size: 10, color: token("--text-3") } }),
    yaxis: axis({
      domain: [0, split - gap / P],
      range: [n - 0.5, -0.5],
      tickvals: labelled.map((g) => (g.from + g.to) / 2),
      ticktext: labelled.map((g) => (g.label ? `HUC ${esc(g.label)}` : "No region")),
      showticklabels: groups.length > 0,
      tickfont: { size: 10, color: token("--text-3") },
      showgrid: false,
      showline: false,
      ticks: "",
      zeroline: false,
      title: { text: groups.length ? "Sites by HUC-2 region" : "Sites", font: { size: 11, color: token("--text-3") }, standoff: 6 },
    }),
    yaxis2: axis({
      domain: [split, 1],
      anchor: "x2",
      rangemode: "tozero",
      title: { text: "Sites", font: { size: 11, color: token("--text-3") } },
      nticks: 3,
    }),
    margin: M,
    hovermode: "closest",
    shapes: groups.slice(1).map((g) => ({
      type: "line",
      xref: "paper",
      yref: "y",
      x0: 0,
      x1: 1,
      y0: g.from - 0.5,
      y1: g.from - 0.5,
      line: { color: grid, width: 1 },
    })),
  });
  await Plotly.react(el, traces, layout, CONFIG);
  onClick(el, (p) => {
    if (p.data.type === "heatmap" && Number.isInteger(p.y)) onRow(p.y);
  });
}
