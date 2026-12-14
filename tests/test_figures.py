"""The figure drawings themselves: details the API test (tests/test_studies.py) can't see."""

from __future__ import annotations

from matplotlib.colors import to_rgb
from pydantic import TypeAdapter

from water_coupling_atlas.exports import figures


def svg(spec: dict) -> str:
    model = TypeAdapter(figures.FigureSpec).validate_python(spec)
    return figures.render(model, fmt="svg", dpi=72, credit="test").decode()


def test_light_colour_maps_never_reach_white():
    # The smallest value must not look like a site with no value (drawn white).
    for name in figures.LIGHT_START:
        r, g, b = to_rgb(figures._cmap(name)(0.0))
        assert 0.299 * r + 0.587 * g + 0.114 * b < 0.93, name
    assert figures._cmap("viridis")(0.0) == figures.matplotlib.colormaps["viridis"](0.0)


def test_coverage_shares_a_label_between_thin_bands():
    rows = 60
    spec = {
        "kind": "coverage",
        "name": "coverage",
        "title": "Coverage",
        "months": ["2020-01", "2020-02", "2020-03"],
        "z": [[1.0, 0.5, None]] * rows,
        "counts": [rows, rows, 0],
        "bands": [
            {"label": "07", "start": 0, "stop": 55},
            {"label": "11", "start": 55, "stop": 57},
            {"label": "12", "start": 57, "stop": 59},
            {"label": "", "start": 59, "stop": 60},
        ],
        "label": "Days in the month with both",
    }
    text = svg(spec)
    assert "HUC 07" in text
    assert "HUC 11, 12" in text  # two rows each: one label
    assert "No region" in text  # far enough below for its own
    assert "100%" in text  # the colour bar reads as a share
    assert "Sites by HUC-2 region (one row per site)" in text  # the axis says what rows are


def test_the_screen_colours_are_the_default_and_run_light_to_dark():
    # "app" is the light theme's blue ramp: low values light, high values dark, on white.
    app = figures._cmap("app")
    lum = [
        0.299 * r + 0.587 * g + 0.114 * b for r, g, b in (to_rgb(app(t)) for t in (0.0, 0.5, 1.0))
    ]
    assert lum[0] > lum[1] > lum[2]
    assert to_rgb(app(0.0)) == to_rgb(figures.APP_RAMP[0])
    assert to_rgb(app(1.0)) == to_rgb(figures.APP_RAMP[-1])
    assert figures.CoverageSpec.model_fields["cmap"].default == "app"
    m = {"kind": "map", "name": "m", "title": "Map", "lon": [-90.0], "lat": [40.0]}
    spec = {**m, "value": [1.0], "region": ["07"], "scale": {"lo": 0.0, "hi": 2.0}}
    for cmap in ("app", "Greys", "cividis"):
        spec["scale"]["cmap"] = cmap
        assert "<svg" in svg(spec)


def test_the_footer_names_the_app_that_drew_the_figure():
    study = {"name": "Nitrate and streamflow"}
    same = figures.footer(study, {"app_version": figures.__version__, "build_id": "b1"})
    assert f"Water Coupling Atlas {figures.__version__} ·" in same and "computed with" not in same
    old = figures.footer(study, {"app_version": "2.0.0.dev0", "build_id": "b1"}, gages3=True)
    assert f"Water Coupling Atlas {figures.__version__} ·" in old
    assert "(build b1, computed with 2.0.0.dev0)" in old and "GAGES 3" in old
