// Numbers, dates and words for people.

const integer = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

export function count(n) {
  return n === null || n === undefined ? "–" : integer.format(n);
}

// 1 site / 2 sites
export function plural(n, one, many = `${one}s`) {
  return `${count(n)} ${n === 1 ? one : many}`;
}

// A measured value: 3 significant digits, never scientific for everyday sizes.
export function value(v, digits = 3) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (v === 0) return "0";
  const abs = Math.abs(v);
  if (abs >= 1000) return integer.format(v);
  return Number(v.toPrecision(digits)).toString();
}

export function years(days) {
  if (days === null || days === undefined) return "–";
  if (days < 60) return plural(days, "day");
  const y = days / 365.25;
  return y < 1.95 ? `${Math.round(days / 30.44)} months` : `${y.toFixed(y < 10 ? 1 : 0)} years`;
}

export function date(iso) {
  if (!iso) return "–";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
  return d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}

export function ago(iso) {
  if (!iso) return "never";
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 60) return "just now";
  const units = [
    [60, "minute"],
    [24, "hour"],
    [30, "day"],
    [12, "month"],
    [Infinity, "year"],
  ];
  let n = seconds / 60;
  for (const [size, unit] of units) {
    if (n < size) return `${plural(Math.floor(n), unit)} ago`;
    n /= size;
  }
  return date(iso);
}

export function clock(iso) {
  return iso ? new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }) : "";
}

// A label inside a sentence: "Nitrate + nitrite" -> "nitrate + nitrite"; "pH" and "DO"
// keep their capitals (their second letter is one).
export function inSentence(label) {
  if (!label) return "";
  return /^.[A-Z]/.test(label) ? label : label.charAt(0).toLowerCase() + label.slice(1);
}

// "Nitrate + nitrite", "Streamflow" -> "Nitrate + nitrite and streamflow"
// (lower = true when the list sits mid-sentence: "nitrate + nitrite and streamflow")
export function joinLabels(labels, lower = false) {
  const l = labels.map((x, i) => (i === 0 && !lower ? x : inSentence(x)));
  if (l.length <= 1) return l.join("");
  return `${l.slice(0, -1).join(", ")} and ${l[l.length - 1]}`;
}

export function isoDate(d) {
  return d.toISOString().slice(0, 10);
}
