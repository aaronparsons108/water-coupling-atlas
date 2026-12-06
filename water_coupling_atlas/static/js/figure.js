// Figures for papers and posters. Each Explore view keeps a description of what it is
// showing (the numbers, the colour range, the labels); the server draws that in the
// research's matplotlib style (exports/figures.py) and the browser saves the file.

import { ApiError } from "./api.js";

// The research's colour maps: viridis for mutual information, plasma for concentrations,
// viridis for flow, and one per watershed factor (its huc_hdi_bubble_map.py presets).
const FACTOR_CMAPS = {
  pct_ag: "YlGn",
  art_path: "OrRd",
  mdam: "Blues",
  pct_urban: "Purples",
  npdes: "Reds",
  fw_with: "Blues",
  canals: "OrRd",
  delta_stg: "BuPu",
};

export function researchCmap(m) {
  if (!m) return "viridis";
  if (m.factor) return FACTOR_CMAPS[m.factor] || "YlOrBr";
  if (m.kind === "level") return /flow|discharge/i.test(`${m.variable} ${m.label}`) ? "viridis" : "plasma";
  if (m.kind === "days" || m.kind === "coverage") return "Blues";
  return "viridis";
}

// A file name piece: "full", "nmi_streamflow".
export function slug(...parts) {
  return parts
    .filter(Boolean)
    .join("_")
    .replace(/[^A-Za-z0-9_.-]+/g, "-")
    .slice(0, 80);
}

// Ask the server for the figure and save it. `format` is png or svg; `dpi` 150 or 300.
export async function downloadFigure(studyId, spec, { format = "png", dpi = 150 } = {}) {
  const q = new URLSearchParams({ format, dpi: String(dpi) });
  let response;
  try {
    response = await fetch(`/api/studies/${encodeURIComponent(studyId)}/figure?${q}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(spec),
    });
  } catch {
    throw new ApiError("The app's server isn't answering. Is it still running?", 0);
  }
  if (!response.ok) {
    let message = `The server answered ${response.status}.`;
    try {
      const d = (await response.json()).detail;
      message = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join(" ") : message;
    } catch {
      /* not JSON */
    }
    throw new ApiError(`Couldn't make the figure: ${message}`, response.status);
  }
  const blob = await response.blob();
  const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "")?.[1] || `figure.${format}`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  return name;
}
