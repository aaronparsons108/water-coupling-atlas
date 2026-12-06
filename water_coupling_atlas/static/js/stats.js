// Small statistics for the Explore views: quartiles, box-plot numbers, rank correlation,
// and when an axis reads better on a log scale. Pure functions (no page, no Plotly), so
// tests/test_js.py runs them in Node.

export function missing(v) {
  return v === null || v === undefined || Number.isNaN(v);
}

// The p-th quantile of sorted numbers, interpolating between neighbours (as numpy and
// pandas do by default).
export function quantile(sorted, p) {
  if (!sorted.length) return null;
  const x = p * (sorted.length - 1);
  const i = Math.floor(x);
  const j = Math.min(i + 1, sorted.length - 1);
  return sorted[i] + (sorted[j] - sorted[i]) * (x - i);
}

export function sortedValues(values) {
  return values.filter((v) => !missing(v)).sort((a, b) => a - b);
}

// What a box plot draws: the quartiles, the median, and whiskers to the furthest values
// within 1.5 times the box's height (Tukey), as matplotlib's boxplot does.
export function boxStats(values) {
  const v = sortedValues(values);
  if (!v.length) return { n: 0 };
  const q1 = quantile(v, 0.25);
  const q3 = quantile(v, 0.75);
  const iqr = q3 - q1;
  const lo = v.find((x) => x >= q1 - 1.5 * iqr);
  const hi = [...v].reverse().find((x) => x <= q3 + 1.5 * iqr);
  return { n: v.length, min: v[0], q1, median: quantile(v, 0.5), q3, max: v[v.length - 1], lo, hi };
}

// Ranks from 1, ties sharing the mean of their ranks.
export function ranks(values) {
  const order = values.map((v, i) => [v, i]).sort((a, b) => a[0] - b[0]);
  const r = new Array(values.length);
  for (let i = 0; i < order.length; ) {
    let j = i;
    while (j + 1 < order.length && order[j + 1][0] === order[i][0]) j += 1;
    const mean = (i + j) / 2 + 1;
    for (let k = i; k <= j; k++) r[order[k][1]] = mean;
    i = j + 1;
  }
  return r;
}

function pearson(x, y) {
  const n = x.length;
  const mx = x.reduce((a, b) => a + b, 0) / n;
  const my = y.reduce((a, b) => a + b, 0) / n;
  let sxy = 0;
  let sxx = 0;
  let syy = 0;
  for (let i = 0; i < n; i++) {
    sxy += (x[i] - mx) * (y[i] - my);
    sxx += (x[i] - mx) ** 2;
    syy += (y[i] - my) ** 2;
  }
  return sxx > 0 && syy > 0 ? sxy / Math.sqrt(sxx * syy) : null;
}

// Spearman's rank correlation of the pairs where both values exist: how consistently one
// rises with the other, whatever the scale (log or not). Null with fewer than 3 pairs.
export function spearman(xs, ys) {
  const x = [];
  const y = [];
  for (let i = 0; i < xs.length; i++) {
    if (!missing(xs[i]) && !missing(ys[i])) {
      x.push(xs[i]);
      y.push(ys[i]);
    }
  }
  if (x.length < 3) return null;
  return pearson(ranks(x), ranks(y));
}

// Spearman's rho with its number of pairs and a 95% interval: Fisher's z with the variance
// 1.06 / (n − 3) that suits rank correlations (Fieller, Hartley and Pearson, 1957). The
// interval is null below 10 pairs, where it would say little.
export function spearmanInterval(xs, ys) {
  let n = 0;
  for (let i = 0; i < xs.length; i++) if (!missing(xs[i]) && !missing(ys[i])) n += 1;
  const rho = spearman(xs, ys);
  if (rho === null || n < 10) return { n, rho, lo: null, hi: null };
  if (Math.abs(rho) >= 1) return { n, rho, lo: rho, hi: rho };
  const z = Math.atanh(rho);
  const half = 1.96 * Math.sqrt(1.06 / (n - 3));
  return { n, rho, lo: Math.tanh(z - half), hi: Math.tanh(z + half) };
}

// A level (a concentration, a flow) reads better on a log axis when every value is
// positive and the middle 90% spans more than 20 times (the map uses the same rule).
export function wantsLog(values) {
  const v = sortedValues(values);
  if (v.length < 3 || v[0] <= 0) return false;
  return quantile(v, 0.95) / quantile(v, 0.05) > 20;
}

export function allPositive(values) {
  const v = values.filter((x) => !missing(x));
  return v.length > 0 && v.every((x) => x > 0);
}

// For a "this against that" chart with a 1:1 line: how many points sit above it.
export function aboveLine(xs, ys) {
  let above = 0;
  let below = 0;
  let same = 0;
  for (let i = 0; i < xs.length; i++) {
    if (missing(xs[i]) || missing(ys[i])) continue;
    if (ys[i] > xs[i]) above += 1;
    else if (ys[i] < xs[i]) below += 1;
    else same += 1;
  }
  return { above, below, same };
}
