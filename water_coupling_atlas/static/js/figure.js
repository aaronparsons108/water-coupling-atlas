// Figures for papers and posters. Each Explore view keeps a description of what it is
// showing (the numbers, the colour range, the labels); the server draws that with
// matplotlib on a white page (exports/figures.py) and the browser saves the file.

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

// The colour scales a figure can be drawn in. "screen" is the app's own blues as the light
// theme draws them (low light, high dark: on a white page that is the way round they read);
// "research" is the research's choice for each measure (researchCmap). The stops are only
// for the swatches in the Figure menu; the server has the scales themselves.
export const FIGURE_COLOURS = [
  {
    key: "screen",
    label: "As on screen",
    title: "The app's blues, light for low values and dark for high, as the light theme shows them",
    stops: ["#9dc8f7", "#519ced", "#257de0", "#1b64be", "#0e3d7e"],
  },
  {
    key: "research",
    label: "Research's",
    title: "The research's figures' colours: viridis for mutual information and flow, plasma for concentrations, one per watershed factor",
    stops: ["#440154", "#2a788e", "#7ad151", "#fde725"],
  },
  {
    key: "viridis",
    label: "Viridis",
    title: "Viridis: even steps, reads in colour-blind vision and in greyscale",
    stops: ["#440154", "#414487", "#2a788e", "#22a884", "#7ad151", "#fde725"],
  },
  {
    key: "cividis",
    label: "Cividis",
    title: "Cividis: made for colour-blind readers",
    stops: ["#00224e", "#35456c", "#666970", "#948e77", "#c8b866", "#fee838"],
  },
  {
    key: "plasma",
    label: "Plasma",
    title: "Plasma: even steps, purple to yellow",
    stops: ["#0d0887", "#6a00a8", "#b12a90", "#e16462", "#fca636", "#f0f921"],
  },
  {
    key: "magma",
    label: "Magma",
    title: "Magma: even steps, black to pale yellow",
    stops: ["#000004", "#3b0f70", "#8c2981", "#de4968", "#fe9f6d", "#fcfdbf"],
  },
  {
    key: "Greys",
    label: "Greys",
    title: "Greys: for printing in black and white",
    stops: ["#e6e6e6", "#c4c4c4", "#939393", "#666666", "#323232", "#000000"],
  },
];

// The spec with its colour scale swapped for the chosen one. Views store the research's
// scale in the spec (`scale.cmap`, or `cmap` for Coverage), so "research" keeps it.
export function withColours(spec, choice) {
  const pick = (research) => (choice === "screen" ? "app" : choice === "research" ? research : choice);
  const out = { ...spec };
  if (out.scale) out.scale = { ...out.scale, cmap: pick(out.scale.cmap) };
  if (out.kind === "coverage") out.cmap = pick(out.cmap || "Blues");
  return out;
}

// Does the figure have a colour scale the choice changes?
export function hasColourScale(spec) {
  return !!spec.scale || spec.kind === "coverage";
}

export function gradient(stops) {
  return `linear-gradient(90deg, ${stops.join(", ")})`;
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
