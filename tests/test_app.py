import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from water_coupling_atlas import __version__
from water_coupling_atlas.app import create_app
from water_coupling_atlas.settings import Settings

client = TestClient(create_app())


def test_health_reports_version():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__


def test_health_reports_whether_an_api_key_is_set():
    keyed = TestClient(create_app(Settings(usgs_api_key="test-key")))
    assert keyed.get("/api/health").json()["usgs_api_key"] is True
    unkeyed = TestClient(create_app(Settings(usgs_api_key=None)))
    assert unkeyed.get("/api/health").json()["usgs_api_key"] is False


def test_home_page_is_served():
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "<title>Water Coupling Atlas</title>" in r.text


class _Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ("href", "src"):
            if a.get(key, "").startswith("/static/"):
                self.paths.append(a[key])


def test_every_asset_the_home_page_references_exists():
    parser = _Assets()
    parser.feed(client.get("/").text)
    assert parser.paths, "home page references no static assets"
    for path in parser.paths:
        assert client.get(path).status_code == 200, path


STATIC = Path(__file__).resolve().parents[1] / "water_coupling_atlas" / "static"


def test_every_file_the_scripts_load_exists():
    # Module imports ("./api.js") and absolute paths ("/static/vendor/...") in the scripts.
    for js in (STATIC / "js").glob("*.js"):
        text = js.read_text(encoding="utf-8")
        for name in re.findall(r'from "\./([\w-]+\.js)"', text):
            assert (STATIC / "js" / name).is_file(), f"{js.name} imports {name}"
        for path in re.findall(r'"(/static/[^"?#]+)"', text):
            # Plotly's topojson folder: it adds usa_50m.json (the US map) or
            # north-america_50m.json (a map framed on one region).
            files = [path + f for f in ("usa_50m.json", "north-america_50m.json")]
            for f in files if path.endswith("/") else [path]:
                assert client.get(f).status_code == 200, f"{js.name} loads {f}"


def test_region_outlines_cover_the_huc2_regions_the_maps_draw():
    data = client.get("/static/data/huc2.json").json()
    regions = {r["huc2"]: r for r in data["regions"]}
    assert sorted(regions) == [f"{i:02d}" for i in range(1, 21)]  # lower 48, Alaska, Hawaii
    assert regions["05"]["name"] == "Ohio"
    for code, r in regions.items():
        assert r["rings"], code
        for ring in r["rings"]:
            assert len(ring) >= 4, code
            for lon, lat in ring:
                assert -180 <= lon <= 180 and 15 <= lat <= 72, code
        lon, lat = r["label"]
        lons = [x for ring in r["rings"] for x, _ in ring]
        lats = [y for ring in r["rings"] for _, y in ring]
        assert min(lons) <= lon <= max(lons) and min(lats) <= lat <= max(lats), code


def test_app_files_are_revalidated_so_updates_show_at_once():
    for path in ("/", "/static/js/app.js", "/static/css/app.css"):
        r = client.get(path)
        assert r.headers["cache-control"] == "no-cache", path
    first = client.get("/static/js/app.js")
    again = client.get("/static/js/app.js", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def test_api_docs_are_available():
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/openapi.json").json()["info"]["title"] == "Water Coupling Atlas"
