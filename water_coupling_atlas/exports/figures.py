"""Figures for papers and posters: every Explore view, drawn the research's way.

The screens draw with Plotly. For a paper the page sends what it is showing (the numbers,
the colour range it chose, the labels, and the colour scale the person picked) and this
draws the same thing with matplotlib on a white page:

- colour scales: the app's own blues by default (the light theme's, so a figure looks
  like the screen), or the research's (viridis for mutual information and flow, plasma
  for concentrations, one per watershed factor), or another named scale;
- maps in plain longitude and latitude (the research's PlateCarree) over the lower 48:
  states in light grey, HUC-2 outlines, sites with thin black edges, colours from the 5th
  to the 95th percentile;
- scatters coloured by HUC-2 region in the research's colour-blind-safe palette, with the
  number of sites in each region in the legend;
- box plots, the year's profile, every pair in every period, coverage and the watershed
  factors' rank correlations in the same plain matplotlib look.

PNG at 150 dpi (300 for print) or SVG with editable text. Every figure carries its
summary and a footer saying where it came from: the app, the study, the build, and the
data sources. Rendering is serialized (matplotlib's settings are global).
"""

from __future__ import annotations

import io
import json
import math
import threading
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import matplotlib
import numpy as np
from matplotlib.collections import PolyCollection
from matplotlib.colors import LinearSegmentedColormap, ListedColormap, LogNorm, Normalize, to_rgb
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter, PercentFormatter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .. import __version__

STATIC = Path(__file__).resolve().parents[1] / "static"

# The research's HUC-2 colours (nitro/scatterplots.py, HUC2_COLORBLIND_PALETTE), fixed to
# each region so a region keeps its colour in every figure: the nine regions of the
# research's study take the colours its figures gave them, the others the rest in order.
PALETTE = [
    "#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#F0E442", "#882255",
    "#44AA99", "#999933", "#AA4499", "#117733", "#332288", "#88CCEE", "#661100", "#DDAA33",
    "#6699CC", "#AA4639", "#228833", "#DC0073", "#004488",
]  # fmt: skip
STUDY_REGIONS = ["02", "03", "04", "05", "07", "08", "10", "11", "12"]
OTHER_REGIONS = [f"{i:02d}" for i in range(1, 22) if f"{i:02d}" not in STUDY_REGIONS]
REGION_COLOURS = dict(zip(STUDY_REGIONS + OTHER_REGIONS, PALETTE, strict=False))
MISSING = "#5C5C5C"
HIGH = "#d62728"  # the research's threshold map: above
LOW = "#1f77b4"  # at or below
CONUS = (-130.0, -65.0, 24.0, 50.0)  # the research's map extent
MARKER = 45  # the research's bubble size (points squared)
EDGE = 0.35  # marker edge width
CMAPS = Literal["app", "viridis", "plasma", "cividis", "magma", "Greys", "YlGn", "OrRd",
                "Blues", "Purples", "Reds", "YlOrBr", "BuPu"]  # fmt: skip
# "app": the screens' blue ramp as the light theme draws it (static/js/map.js RAMP, steps
# 300 to 900), low values light and high values dark, as on a white page they should be.
APP_RAMP = [
    "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced", "#257de0", "#2370cd", "#1b64be",
    "#1757ac", "#0f4a96", "#0e3d7e",
]  # fmt: skip
# These start at white: begin them a little way in, so the smallest value still reads as a
# colour and not as the white of "no value".
LIGHT_START = {"YlGn", "OrRd", "Blues", "Purples", "Reds", "YlOrBr", "BuPu", "Greys"}
STYLE = {
    "font.size": 10,
    "axes.titlesize": 11,
    "axes.labelsize": 10,
    "legend.fontsize": 8,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "svg.fonttype": "none",  # text stays text in the SVG, editable
    "savefig.facecolor": "white",
}
_LOCK = threading.Lock()

Num = float | None
MAX_POINTS = 100_000


def region_colour(code: str | None) -> str:
    return REGION_COLOURS.get(code or "", MISSING)


# -- what the page sends -----------------------------------------------------------------
class Scale(BaseModel):
    """A colour scale as the page chose it: from `lo` to `hi` (its 5th and 95th
    percentiles), on a log scale or not."""

    model_config = ConfigDict(extra="forbid")
    lo: float
    hi: float
    log: bool = False
    cmap: CMAPS = "viridis"
    label: str = Field("", max_length=200)

    @model_validator(mode="after")
    def _ordered(self):
        if not (math.isfinite(self.lo) and math.isfinite(self.hi)) or self.hi < self.lo:
            raise ValueError("the colour range needs lo <= hi")
        if self.log and self.lo <= 0:
            raise ValueError("a log colour scale needs positive values")
        return self


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=300)
    subtitle: str = Field("", max_length=800)
    name: str = Field(max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    gages3: bool = False  # the figure shows GAGES 3 values: credit the data release
    region_names: dict[str, str] = {}

    def _same_length(self, *names: str) -> None:
        sizes = {n: len(getattr(self, n)) for n in names if getattr(self, n) is not None}
        if len(set(sizes.values())) > 1:
            raise ValueError(f"these lists need the same length: {sizes}")
        if any(s > MAX_POINTS for s in sizes.values()):
            raise ValueError(f"at most {MAX_POINTS:,} points")


class MapSpec(Spec):
    kind: Literal["map"]
    lon: list[Num]
    lat: list[Num]
    value: list[Num]
    region: list[str | None]
    scale: Scale | None = None
    threshold: float | None = None
    threshold_labels: tuple[str, str] = ("Above", "At or below")
    shade: list[str] = []
    focus: str | None = None

    @model_validator(mode="after")
    def _check(self):
        self._same_length("lon", "lat", "value", "region")
        if self.scale is None and self.threshold is None:
            raise ValueError("a map needs a colour scale or a threshold")
        return self


class ScatterSpec(Spec):
    kind: Literal["scatter"]
    x: list[Num]
    y: list[Num]
    region: list[str | None]
    colour: list[Num] | None = None
    scale: Scale | None = None
    xlabel: str = Field(max_length=200)
    ylabel: str = Field(max_length=200)
    logx: bool = False
    logy: bool = False
    one: bool = False
    split: bool = False

    @model_validator(mode="after")
    def _check(self):
        self._same_length("x", "y", "region", "colour")
        if self.colour is not None and self.scale is None:
            raise ValueError("colour values need a colour scale")
        return self


class Group(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=40)
    label: str = Field("", max_length=120)
    values: list[float] = Field(max_length=MAX_POINTS)


class BoxSpec(Spec):
    kind: Literal["box"]
    groups: list[Group] = Field(min_length=1, max_length=400)
    ylabel: str = Field(max_length=200)
    log: bool = False
    by_region: bool = True


class ProfileSpec(Spec):
    kind: Literal["profile"]
    ticks: list[str] = Field(min_length=1, max_length=24)
    median: list[Num]
    p25: list[Num]
    p75: list[Num]
    context: list[Num] | None = None
    full: float | None = None
    ylabel: str = Field(max_length=200)
    log: bool = False

    @model_validator(mode="after")
    def _check(self):
        self._same_length("ticks", "median", "p25", "p75", "context")
        return self


class PairsSpec(Spec):
    kind: Literal["pairs"]
    rows: list[str] = Field(min_length=1, max_length=60)
    cols: list[str] = Field(min_length=1, max_length=40)
    z: list[list[Num]]
    text: list[list[str]]
    scale: Scale

    @model_validator(mode="after")
    def _check(self):
        for name in ("z", "text"):
            grid = getattr(self, name)
            if len(grid) != len(self.rows) or any(len(r) != len(self.cols) for r in grid):
                raise ValueError(f"{name} needs one row per pair and one column per period")
        return self


class Band(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(max_length=40)
    start: int = Field(ge=0)  # first row
    stop: int = Field(ge=0)  # last row


class CoverageSpec(Spec):
    kind: Literal["coverage"]
    months: list[str] = Field(min_length=1, max_length=2400)
    z: list[list[Num]] = Field(max_length=5000)
    counts: list[int]
    bands: list[Band] = []
    label: str = Field(max_length=200)
    cmap: CMAPS = "app"

    @model_validator(mode="after")
    def _check(self):
        if len(self.counts) != len(self.months) or any(len(r) != len(self.months) for r in self.z):
            raise ValueError("coverage needs one column per month")
        if len(self.z) * len(self.months) > 2_000_000:
            raise ValueError("too many cells")
        return self


class Ranked(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(max_length=120)
    rho: float | None
    lo: float | None = None
    hi: float | None = None
    n: int = Field(ge=0)
    selected: bool = False


class RankedSpec(Spec):
    kind: Literal["ranked"]
    rows: list[Ranked] = Field(min_length=1, max_length=40)
    xlabel: str = Field(max_length=200)


FigureSpec = Annotated[
    MapSpec | ScatterSpec | BoxSpec | ProfileSpec | PairsSpec | CoverageSpec | RankedSpec,
    Field(discriminator="kind"),
]


# -- shapes ----------------------------------------------------------------------------------
def _topo_rings(topo: dict, geometry: dict) -> list[np.ndarray]:
    """A TopoJSON (multi)polygon's rings as arrays of longitude, latitude."""
    sx, sy = topo["transform"]["scale"]
    tx, ty = topo["transform"]["translate"]

    def arc(i: int) -> np.ndarray:
        a = np.cumsum(np.asarray(topo["arcs"][i if i >= 0 else ~i], dtype=float), axis=0)
        a = np.column_stack([a[:, 0] * sx + tx, a[:, 1] * sy + ty])
        return a if i >= 0 else a[::-1]

    def ring(ids: list[int]) -> np.ndarray:
        parts = [arc(i) for i in ids]
        return np.concatenate([parts[0], *(p[1:] for p in parts[1:])])

    if geometry["type"] == "Polygon":
        polygons = [geometry["arcs"]]
    elif geometry["type"] == "MultiPolygon":
        polygons = geometry["arcs"]
    else:
        return []
    return [ring(r) for p in polygons for r in p]


@lru_cache(maxsize=1)
def states() -> list[np.ndarray]:
    """US state outlines (Natural Earth 1:50m, as the screens' maps use)."""
    topo = json.loads((STATIC / "vendor/topojson/usa_50m.json").read_text(encoding="utf-8"))
    out = []
    for g in topo["objects"]["subunits"]["geometries"]:
        if (g.get("properties") or {}).get("gu") == "USA":
            out += _topo_rings(topo, g)
    return out


@lru_cache(maxsize=1)
def regions() -> dict[str, dict]:
    """HUC-2 regions (static/data/huc2.json): code -> name and rings."""
    data = json.loads((STATIC / "data/huc2.json").read_text(encoding="utf-8"))
    return {
        r["huc2"]: {"name": r["name"], "rings": [np.asarray(x) for x in r["rings"]]}
        for r in data["regions"]
    }


# -- pieces ------------------------------------------------------------------------------
def _arr(values) -> np.ndarray:
    return np.array([np.nan if v is None else v for v in values], dtype=float)


def _cmap(name: str):
    if name == "app":
        return LinearSegmentedColormap.from_list("app", APP_RAMP).with_extremes(bad="white")
    cmap = matplotlib.colormaps[name]
    if name in LIGHT_START:
        cmap = ListedColormap(cmap(np.linspace(0.18, 1.0, 256)), name=name)
    return cmap.with_extremes(bad="white")


def _norm(scale: Scale):
    lo, hi = scale.lo, scale.hi
    if hi == lo:
        hi = lo * 1.0001 if lo else 1.0
    return LogNorm(lo, hi) if scale.log else Normalize(lo, hi)


def _extend(values: np.ndarray, scale: Scale) -> str:
    v = values[np.isfinite(values)]
    low = v.size and v.min() < scale.lo
    high = v.size and v.max() > scale.hi
    return "both" if low and high else "min" if low else "max" if high else "neither"


def _plain_log(cb) -> None:
    """Plain numbers (0.5, 2, 10) on a log colour bar, not 5x10^-1."""
    fmt = FuncFormatter(lambda v, _: f"{v:g}")
    cb.ax.yaxis.set_major_formatter(fmt)
    cb.ax.yaxis.set_minor_formatter(
        FuncFormatter(lambda v, _: f"{v:g}" if f"{v:g}"[0] in "25" else "")
    )


def _log(axis) -> None:
    """A log axis labelled 0.1, 1, 10 rather than 10^-1, 10^0, 10^1."""
    axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))


def _region_label(code: str | None, names: dict[str, str], n: int | None = None) -> str:
    text = f"HUC {code}" if code else "No region"
    if code and names.get(code):
        text += f" {names[code]}"
    return text + (f" (n={n})" if n is not None else "")


def _grid(ax) -> None:
    ax.grid(True, linestyle=":", alpha=0.45)
    ax.set_axisbelow(True)


def _caption(fig: Figure, subtitle: str, footer: str) -> None:
    """The summary and the footer, under everything (savefig's tight box takes them in)."""
    text = "\n".join(x for x in (subtitle, footer) if x)
    if text:
        fig.text(0.0, -0.01, text, ha="left", va="top", fontsize=7.5, color="0.35", wrap=True)


def _shapes(ax, rings, **kw) -> None:
    ax.add_collection(PolyCollection([r for r in rings if len(r) >= 3], **kw))


def _map_frame(ax, focus: str | None) -> tuple[float, float, float, float]:
    x0, x1, y0, y1 = CONUS
    if focus and focus in regions():
        pts = np.concatenate(regions()[focus]["rings"])
        pad = 1.0
        x0, x1 = pts[:, 0].min() - pad, pts[:, 0].max() + pad
        y0, y1 = pts[:, 1].min() - pad, pts[:, 1].max() + pad
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("equal")  # degrees as degrees: the research's PlateCarree
    ax.set_xticks([])
    ax.set_yticks([])
    return x0, x1, y0, y1


# -- the figures ---------------------------------------------------------------------------
def draw_map(fig: Figure, s: MapSpec) -> str:
    ax = fig.add_subplot()
    x0, x1, y0, y1 = _map_frame(ax, s.focus)
    # As tall as the map is: degrees across and up are drawn the same size.
    fig.set_size_inches(12, min(10, max(4.5, 10.2 * (y1 - y0) / (x1 - x0) + 1.1)))
    st = states()
    _shapes(ax, st, facecolor="lightgray", edgecolor="gray", linewidths=0.35, alpha=0.45, zorder=0)
    _shapes(ax, st, facecolor="none", edgecolor="dimgray", linewidths=0.5, zorder=1)
    regs = regions()
    for code in s.shade:
        if code in regs:
            _shapes(
                ax,
                regs[code]["rings"],
                facecolor=region_colour(code),
                edgecolor="white",
                linewidths=0.45,
                alpha=0.5,
                zorder=2,
            )
    for r in regs.values():
        _shapes(
            ax, r["rings"], facecolor="none", edgecolor="0.25", linewidths=0.35, alpha=0.9, zorder=3
        )

    lon, lat, v = _arr(s.lon), _arr(s.lat), _arr(s.value)
    placed = np.isfinite(lon) & np.isfinite(lat)
    inside = placed & (lon >= x0) & (lon <= x1) & (lat >= y0) & (lat <= y1)
    has = inside & np.isfinite(v)
    none = inside & ~np.isfinite(v)
    handles = []
    if none.any():
        ax.scatter(
            lon[none],
            lat[none],
            s=MARKER * 0.6,
            facecolors="white",
            edgecolors="0.35",
            linewidths=0.6,
            zorder=4,
        )
        handles.append(
            Line2D(
                [0],
                [0],
                marker="o",
                color="w",
                markerfacecolor="white",
                markeredgecolor="0.35",
                label=f"No value (n={int(none.sum())})",
            )
        )
    if s.threshold is not None:
        t = s.threshold
        for mask, colour, label in (
            (has & (v <= t), LOW, s.threshold_labels[1]),
            (has & (v > t), HIGH, s.threshold_labels[0]),
        ):
            ax.scatter(
                lon[mask],
                lat[mask],
                s=MARKER,
                c=colour,
                edgecolors="black",
                linewidths=EDGE,
                alpha=0.9,
                zorder=5,
            )
            handles.insert(
                0,
                Line2D(
                    [0],
                    [0],
                    marker="o",
                    color="w",
                    markerfacecolor=colour,
                    markeredgecolor="black",
                    markeredgewidth=EDGE,
                    label=f"{label} (n={int(mask.sum())})",
                ),
            )
    else:
        order = np.argsort(np.where(has, v, -np.inf), kind="stable")
        order = order[has[order]]  # low first, so the high values sit on top
        sc = ax.scatter(
            lon[order],
            lat[order],
            c=v[order],
            s=MARKER,
            cmap=_cmap(s.scale.cmap),
            norm=_norm(s.scale),
            alpha=0.85,
            edgecolors="black",
            linewidths=EDGE,
            zorder=5,
        )
        cb = fig.colorbar(sc, ax=ax, shrink=0.8, pad=0.02, extend=_extend(v[has], s.scale))
        cb.set_label(s.scale.label)
        if s.scale.log:
            _plain_log(cb)
    if s.shade:
        handles += [
            Patch(
                facecolor=region_colour(c), edgecolor="0.35", alpha=0.5, label=_region_label(c, {})
            )
            for c in sorted(s.shade)
        ]
    if handles:
        ax.legend(handles=handles, loc="lower left", framealpha=0.94, fontsize=8)
    ax.set_title(s.title)
    off = int((placed & ~inside).sum())
    note = "Longitude-latitude (plate carrée) map, as the research drew them."
    if off:
        note += f" {off} site{'s' if off != 1 else ''} outside this map not shown."
    return note


def _scatter_axes(ax, s: ScatterSpec, x, y, both) -> None:
    if s.logx:
        ax.set_xscale("log")
        _log(ax.xaxis)
    if s.logy:
        ax.set_yscale("log")
        _log(ax.yaxis)
    if s.one and both is not None:
        ax.plot(both, both, linestyle="--", color="0.4", linewidth=1, zorder=2, label="_1:1")
    _grid(ax)


def draw_scatter(fig: Figure, s: ScatterSpec) -> str:
    x, y = _arr(s.x), _arr(s.y)
    ok = np.isfinite(x) & np.isfinite(y)
    if s.logx:
        ok &= x > 0
    if s.logy:
        ok &= y > 0
    reg = np.array([r or "" for r in s.region], dtype=object)
    c = _arr(s.colour) if s.colour is not None else None
    both = None
    if ok.any():
        lo = float(min(x[ok].min(), y[ok].min()))
        hi = float(max(x[ok].max(), y[ok].max()))
        both = [lo, hi]
    codes = sorted({r for r in reg[ok]}, key=lambda r: (r == "", r))
    norm = _norm(s.scale) if c is not None else None

    def dots(ax, mask, size=52):
        if c is None:
            for code in codes:
                m = mask & (reg == code)
                if m.any():
                    ax.scatter(
                        x[m],
                        y[m],
                        s=size,
                        c=region_colour(code),
                        alpha=0.88,
                        edgecolors="black",
                        linewidths=EDGE,
                        zorder=3,
                        label=_region_label(code, s.region_names, int(m.sum())),
                    )
            return None
        grey = mask & ~np.isfinite(c)
        if grey.any():
            ax.scatter(
                x[grey],
                y[grey],
                s=size * 0.5,
                c="0.7",
                edgecolors="0.4",
                linewidths=EDGE,
                zorder=2,
                label=f"No colour value (n={int(grey.sum())})",
            )
        m = mask & np.isfinite(c)
        order = np.flatnonzero(m)[np.argsort(c[m], kind="stable")]
        return ax.scatter(
            x[order],
            y[order],
            c=c[order],
            s=size,
            cmap=_cmap(s.scale.cmap),
            norm=norm,
            alpha=0.88,
            edgecolors="black",
            linewidths=EDGE,
            zorder=3,
        )

    if not s.split:
        fig.set_size_inches(9.5, 7)
        ax = fig.add_subplot()
        _scatter_axes(ax, s, x, y, both)
        sc = dots(ax, ok)
        ax.set_xlabel(s.xlabel)
        ax.set_ylabel(s.ylabel)
        ax.set_title(s.title)
        if sc is not None:
            cb = fig.colorbar(sc, ax=ax, shrink=0.8, pad=0.02, extend=_extend(c[ok], s.scale))
            cb.set_label(s.scale.label)
            if s.scale.log:
                _plain_log(cb)
        if ax.get_legend_handles_labels()[0]:
            fig.legend(loc="outside right center", framealpha=0.95, fontsize=8)
        return ""

    panels = [code for code in codes if code]
    cols = 3 if len(panels) > 4 else 2 if len(panels) > 1 else 1
    rows = math.ceil(len(panels) / cols) or 1
    fig.set_size_inches(4.0 * cols + (1.2 if c is not None else 0), 3.3 * rows + 0.8)
    axes = np.atleast_1d(fig.subplots(rows, cols, sharex=True, sharey=True, squeeze=False)).ravel()
    sc = None
    for ax, code in zip(axes, panels, strict=False):
        mine = ok & (reg == code)
        rest = ok & ~mine
        ax.scatter(x[rest], y[rest], s=10, c="0.75", alpha=0.5, linewidths=0, zorder=1)
        _scatter_axes(ax, s, x, y, both)
        got = dots(ax, mine, size=36)
        sc = got if got is not None else sc
        ax.set_title(_region_label(code, s.region_names, int(mine.sum())), fontsize=9)
    for ax in axes[len(panels) :]:
        ax.set_visible(False)
    fig.supxlabel(s.xlabel)
    fig.supylabel(s.ylabel)
    fig.suptitle(s.title)
    if sc is not None:
        cb = fig.colorbar(
            sc,
            ax=axes[: len(panels)].tolist(),
            shrink=0.6,
            pad=0.02,
            extend=_extend(c[ok], s.scale),
        )
        cb.set_label(s.scale.label)
        if s.scale.log:
            _plain_log(cb)
    return "Each panel: one region's sites; the others in grey."


def draw_box(fig: Figure, s: BoxSpec) -> str:
    groups = [g for g in s.groups if g.values]
    flat = len(groups) > 12  # many groups lie on their side, one row each
    if flat:
        fig.set_size_inches(8, max(4, 0.32 * len(groups) + 1.5))
    else:
        fig.set_size_inches(max(6, 0.75 * len(groups) + 2), 6)
    ax = fig.add_subplot()
    data = [np.asarray(g.values, dtype=float) for g in groups]
    if s.log:
        data = [d[d > 0] for d in data]
    pos = np.arange(1, len(groups) + 1)
    ax.boxplot(
        data,
        positions=pos,
        whis=1.5,
        showfliers=False,
        widths=0.55,
        orientation="horizontal" if flat else "vertical",
        patch_artist=True,
        boxprops={"facecolor": "white", "linewidth": 0.9},
        medianprops={"color": "black", "linewidth": 1.4},
    )
    rng = np.random.default_rng(0)  # the same spread every time
    for p, g, d in zip(pos, groups, data, strict=True):
        jitter = p + rng.uniform(-0.18, 0.18, d.size)
        colour = region_colour(g.key) if s.by_region else "#0072B2"
        xy = (d, jitter) if flat else (jitter, d)
        ax.scatter(*xy, s=16, c=colour, alpha=0.8, edgecolors="black", linewidths=0.25, zorder=3)
    labels = [
        f"{g.key}\n(n={len(d)})" if not flat else f"{g.key} (n={len(d)})"
        for g, d in zip(groups, data, strict=True)
    ]
    if flat:
        ax.set_yticks(pos, labels)
        ax.invert_yaxis()
        ax.set_xlabel(s.ylabel)
        if s.log:
            ax.set_xscale("log")
            _log(ax.xaxis)
    else:
        ax.set_xticks(pos, labels)
        ax.set_ylabel(s.ylabel)
        if s.log:
            ax.set_yscale("log")
            _log(ax.yaxis)
    _grid(ax)
    ax.set_title(s.title)
    return (
        "Boxes: median and quartiles across the sites; whiskers reach the furthest sites within "
        "1.5 × IQR of the box; dots: one per site."
    )


def draw_profile(fig: Figure, s: ProfileSpec) -> str:
    fig.set_size_inches(10, 4.5)
    ax = fig.add_subplot()
    k = np.arange(len(s.ticks))
    med, lo, hi = _arr(s.median), _arr(s.p25), _arr(s.p75)
    ax.fill_between(
        k, lo, hi, color="#0072B2", alpha=0.2, linewidth=0, label="Interquartile range across sites"
    )
    ax.plot(
        k,
        med,
        marker="o",
        color="#0072B2",
        linewidth=2,
        markersize=5,
        label="Median across the sites",
    )
    if s.context is not None:
        ax.plot(
            k,
            _arr(s.context),
            linestyle=":",
            color="0.35",
            linewidth=1.5,
            label="Every site in the study",
        )
    if s.full is not None:
        ax.axhline(s.full, linestyle="--", color="0.45", linewidth=1, label="Full record")
    ax.set_xticks(k, s.ticks)
    ax.set_xlim(-0.4, len(k) - 0.6)
    if s.log:
        ax.set_yscale("log")
        _log(ax.yaxis)
    ax.set_ylabel(s.ylabel)
    _grid(ax)
    ax.legend(loc="best", framealpha=0.94)
    ax.set_title(s.title)
    return ""


def draw_pairs(fig: Figure, s: PairsSpec) -> str:
    fig.set_size_inches(max(8, 0.62 * len(s.cols) + 4), 0.55 * len(s.rows) + 2.6)
    ax = fig.add_subplot()
    z = np.array([_arr(r) for r in s.z])
    cmap = _cmap(s.scale.cmap)
    norm = _norm(s.scale)
    im = ax.imshow(np.ma.masked_invalid(z), cmap=cmap, norm=norm, aspect="auto")
    for i in range(z.shape[0]):
        for j in range(z.shape[1]):
            if np.isfinite(z[i, j]) and s.text[i][j]:
                r, g, b = to_rgb(cmap(norm(z[i, j])))
                ink = "black" if 0.299 * r + 0.587 * g + 0.114 * b > 0.55 else "white"
                ax.text(j, i, s.text[i][j], ha="center", va="center", fontsize=7.5, color=ink)
    ax.set_xticks(range(len(s.cols)), s.cols, rotation=45, ha="right")
    ax.set_yticks(range(len(s.rows)), s.rows)
    ax.tick_params(length=0)
    # Under the grid, not beside it: a long label fits across, and not up a short bar.
    cb = fig.colorbar(im, ax=ax, location="bottom", shrink=0.45, aspect=40, pad=0.02)
    cb.set_label(s.scale.label)
    ax.set_title(s.title)
    return ""


def draw_coverage(fig: Figure, s: CoverageSpec) -> str:
    rows = len(s.z)
    fig.set_size_inches(12, min(18, max(5, 0.045 * rows + 3)))
    top, ax = fig.subplots(2, 1, sharex=True, height_ratios=[1, 4])
    k = np.arange(len(s.months))
    top.fill_between(k, s.counts, step="mid", color="#0072B2", alpha=0.25, linewidth=0)
    top.step(k, s.counts, where="mid", color="#0072B2", linewidth=1.2)
    top.set_ylabel("Sites")
    top.set_ylim(0, max([*s.counts, 1]) * 1.1)
    _grid(top)
    z = np.array([_arr(r) for r in s.z]) if rows else np.zeros((0, len(k)))
    cmap = _cmap(s.cmap)
    im = ax.imshow(
        np.ma.masked_invalid(z), cmap=cmap, vmin=0, vmax=1, aspect="auto", interpolation="nearest"
    )
    # One label per band; bands too thin for their own line share one ("HUC 11, 12, 17").
    line = max(1.0, rows * 10 / (fig.get_size_inches()[1] * 72 * 0.7))  # rows a label needs
    labels: list[list] = []
    for b in s.bands:
        if b.start > 0:
            ax.axhline(b.start - 0.5, color="0.3", linewidth=0.6)
        if labels and (b.start + b.stop) / 2 - (labels[-1][0] + labels[-1][1]) / 2 < line:
            labels[-1][1] = b.stop
            labels[-1][2].append(b.label)
        else:
            labels.append([b.start, b.stop, [b.label]])
    ticks, texts = [], []
    for start, stop, codes in labels:
        named = [c for c in codes if c]
        text = ("HUC " + ", ".join(named)) if named else ""
        if len(named) < len(codes):
            text = f"{text}, no region" if text else "No region"
        ticks.append((start + stop) / 2)
        texts.append(text)
    # The region labels are the axis's tick labels, so its title sits clear of them.
    ax.set_yticks(ticks, texts, fontsize=7.5)
    ax.tick_params(axis="y", length=0)
    years = [i for i, m in enumerate(s.months) if m.endswith("-01")]
    step = max(1, math.ceil(len(years) / 14))
    ax.set_xticks(years[::step], [s.months[i][:4] for i in years[::step]])
    ax.set_ylabel(
        "Sites by HUC-2 region (one row per site)" if s.bands else "Sites (one row per site)"
    )
    cb = fig.colorbar(im, ax=[top, ax], shrink=0.6, pad=0.01)
    cb.set_label(s.label)
    cb.ax.yaxis.set_major_formatter(PercentFormatter(1.0))
    fig.suptitle(s.title)
    return ""


def draw_ranked(fig: Figure, s: RankedSpec) -> str:
    rows = s.rows
    fig.set_size_inches(8.5, 0.42 * len(rows) + 1.6)
    ax = fig.add_subplot()
    y = np.arange(len(rows))
    span = max([0.5, *(abs(v) for r in rows for v in (r.rho, r.lo, r.hi) if v is not None)])
    span = math.ceil(span * 4) / 4
    for i, r in enumerate(rows):
        if r.rho is None:
            ax.text(
                0,
                i,
                f"too few sites (n={r.n})",
                ha="center",
                va="center",
                fontsize=8,
                color="0.45",
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 1},
            )
            continue
        colour = HIGH if r.rho > 0 else LOW
        if r.lo is not None:
            ax.plot([r.lo, r.hi], [i, i], color=colour, linewidth=1.6, alpha=0.6, zorder=2)
        ax.scatter(
            [r.rho],
            [i],
            s=70 if r.selected else 45,
            c=colour,
            edgecolors="black",
            linewidths=1.2 if r.selected else EDGE,
            zorder=3,
        )
        ax.text(
            span * 1.04,
            i,
            f"{r.rho:+.2f}   n={r.n}",
            va="center",
            fontsize=8.5,
            fontweight="bold" if r.selected else "normal",
        )
    ax.axvline(0, color="0.3", linewidth=0.8)
    ax.set_yticks(y, [r.label for r in rows])
    for tick, r in zip(ax.get_yticklabels(), rows, strict=True):
        if r.selected:
            tick.set_fontweight("bold")
    ax.set_ylim(len(rows) - 0.5, -0.5)  # first row on top
    ax.set_xlim(-span, span)
    ax.set_xlabel(s.xlabel)
    ax.grid(True, axis="x", linestyle=":", alpha=0.45)
    ax.set_title(s.title)
    return "Dots: Spearman's rank correlation across the sites; lines: its 95% interval."


DRAW = {
    "map": draw_map,
    "scatter": draw_scatter,
    "box": draw_box,
    "profile": draw_profile,
    "pairs": draw_pairs,
    "coverage": draw_coverage,
    "ranked": draw_ranked,
}
MEDIA = {"png": "image/png", "svg": "image/svg+xml"}


def footer(study: dict, info: dict, *, gages3: bool = False) -> str:
    """Where the figure came from: the app that drew it, the study and its build (and the
    app version that computed the numbers, when that was another one), the data sources."""
    built = str(info.get("built_at") or "")[:10]
    made = info.get("app_version") or ""
    sources = "USGS Water Data API (api.waterdata.usgs.gov)"
    if gages3:
        sources += "; watershed factors: GAGES 3 (Carlisle, 2026, doi:10.5066/P138XCM3)"
    build = f"build {info.get('build_id', '')}"
    if made and made != __version__:
        build += f", computed with {made}"
    return (
        f"Water Coupling Atlas {__version__} · {study['name']} · built {built} ({build}) · "
        f"data: {sources}"
    )


def render(
    spec: MapSpec | ScatterSpec | BoxSpec | ProfileSpec | PairsSpec | CoverageSpec | RankedSpec,
    *,
    fmt: str = "png",
    dpi: int = 150,
    credit: str = "",
) -> bytes:
    """The figure as PNG or SVG bytes."""
    if fmt not in MEDIA:
        raise ValueError(f"format is png or svg, not {fmt!r}")
    with _LOCK, matplotlib.rc_context(STYLE):
        fig = Figure(layout="constrained")
        note = DRAW[spec.kind](fig, spec)
        _caption(fig, " ".join(x for x in (spec.subtitle, note) if x), credit)
        buf = io.BytesIO()
        meta = {"Title": spec.title}
        if fmt == "svg":
            meta["Date"] = None  # the same figure gives the same file
        fig.savefig(buf, format=fmt, dpi=dpi, bbox_inches="tight", pad_inches=0.15, metadata=meta)
    return buf.getvalue()
