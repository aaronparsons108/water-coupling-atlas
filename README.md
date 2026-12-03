# Water Coupling Atlas

*How strongly water variables move together, at every USGS site.*

Pick what you want to explain and what might explain it: nitrate and streamflow, water temperature and dissolved oxygen, conductance and turbidity, or any other USGS water variables. Water Coupling Atlas finds every USGS monitoring site that measures them, downloads the daily data, and shows how strongly they are linked, by season and by region. No code.

**Built with:** Python and [FastAPI](https://fastapi.tiangolo.com/) on the server (data download, analysis, figure export), with NumPy, pandas and scikit-learn for the statistics; plain HTML, CSS and JavaScript in the browser, with [Alpine.js](https://alpinejs.dev/) for the screens and [Plotly.js](https://plotly.com/javascript/) for maps (both included in the repository, so there is no build step and nothing loads from other sites); and the [USGS Water Data API](https://api.waterdata.usgs.gov/docs/) for data.

It grew out of research with Dr. Peishi Jiang (University of Alabama, Civil, Construction and Environmental Engineering) on the coupling of streamflow and nitrate across the conterminous US. There, every map and scatter plot took its own Python script. Water Coupling Atlas turns that workflow into a few clicks, and is checked against the published results.

> **Status: version 2 is being rebuilt** (and renamed from *USGS Water Explorer*). The first version (a Django app) is preserved at the git tag `v1-django`. Version 2 runs on the modern [USGS Water Data API](https://api.waterdata.usgs.gov/docs/), because the legacy WaterServices that v1 used shuts down on 22 February 2027. So far: the server, the USGS data client, parameter-code search (try <http://127.0.0.1:8765/api/parameters?q=nitrate>) live site discovery (`POST /api/discover`; try it from <http://127.0.0.1:8765/api/docs>), and the data layer behind building a study: a shared download cache, unit conversion and data-quality rules (try <http://127.0.0.1:8765/api/variables/presets>), and the analysis engine (medians, mutual information and bias-corrected normalized MI for the full record, every season and every month, with any variable as the response and an optional time lag). Studies now work in the browser, start to finish: start from a template (the published study is one) or from scratch, pick variables with one click or by search, narrow the sites by dates, region, state, site type and length of overlapping record while a live count and map show which sites qualify and how many USGS requests the build will take, then build it with live progress and download the results as CSV. Built studies now have **Explore**: a map of any measure (how much one variable explains another, medians, mutual information, days of data) for the full record, any season or month and any HUC-2 region, coloured on a scale or above/below a threshold, with the same colours across seasons if you like; a sortable, searchable site table with the USGS codes each site uses; and a page for every site with its daily values (each USGS code on its own where several are combined), the response against each driver, its numbers across the year and its data quality. Explore also has **Compare** (any measure against any other, one dot per site, with quick picks for the research's scatter plots, a 1:1 line, log scales, colour by a third measure and one chart per HUC-2 region), **Spread** (a box plot per region, subregion or state, with a table of the numbers), **Seasons** (any period against any other, a measure through the year, and every pair of variables in every period at a glance) and **Coverage** (site by site and month by month, when the variables overlap). Everything shown is kept in the address, so a view can be bookmarked or shared. Watershed factors and figure exports arrive in the next commit.

## What it does
- **Any variables.** Search USGS parameter codes by name or number, and group several codes into one variable (for example six nitrate + nitrite codes, with loads converted to mg/L as N).
- **Every site at once.** The sites that measure all your variables appear on a map as you choose, before anything downloads.
- **The analysis researchers actually run.** Per-site medians, mutual information, and bias-corrected normalized mutual information, for the full record, each season, each month, or a custom range. Results are grouped by HUC-2 region, and watershed factors from GAGES-III can be layered on.
- **Clear data rules.** Choose whether provisional, estimated and below-reporting-limit values count, and see for every site how many values each rule left out.
- **Gentle on USGS.** Daily data is downloaded once into a cache that every study shares; a whole study takes about 30 requests, and bringing it up to date fetches only the values USGS has changed since (a few requests).
- **Research-ready output.** Maps, scatter plots, box plots and tables, exported as PNG, SVG and CSV, with the study's rules and data provenance written into every file.

## Quick start

Requires Python 3.12 or newer.

**Windows (PowerShell)**
```powershell
git clone https://github.com/aaronparsons108/water-coupling-atlas
cd water-coupling-atlas
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m water_coupling_atlas
```

**macOS / Linux**
```bash
git clone https://github.com/aaronparsons108/water-coupling-atlas
cd water-coupling-atlas
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m water_coupling_atlas
```

The app opens at <http://127.0.0.1:8765/>. Interactive API documentation is at `/api/docs`.

Calling the venv's Python directly (rather than activating the venv) avoids two common problems: PowerShell's script policy, and accidentally installing into an Anaconda base environment.

### Recommended: a free USGS API key
Without a key, USGS allows only a limited number of requests per hour from your network (the number isn't published; we have been stopped after about 140). A key raises the limit to 1,000 per hour. Downloading a whole study takes about 50 requests, so a key is what lets you build several studies in an hour. Get one free at <https://api.waterdata.usgs.gov/signup/> (it arrives by email right away), then put it in a file named `.env` next to this README:

```
USGS_API_KEY=your-key
```

`.env` is ignored by git, so the key stays on your computer. Setting `USGS_API_KEY` in the shell works too, and wins over the file.

If USGS does say "slow down", the app stops asking until USGS allows it again and tells you when that will be. Asking again early would only extend the wait.

## How we know the numbers are right
Water Coupling Atlas is checked against the published nitrate study it grew out of. Given that study's own April 2026 downloads, it reproduces **all 16,091 published numbers** to within floating-point rounding: median streamflow, median nitrate, day counts, paired days and mutual information for 169 sites in the full record, every season and every month; dissolved oxygen; and normalized mutual information, both bias-corrected and uncorrected.

- Every commit runs this check on twelve representative sites (`tests/test_research_parity.py`).
- The full check needs the study's files: `.venv\Scripts\python.exe scripts\research_parity.py offline --nitro-research <path>`.
- `... research_parity.py live --nitro-research <path>` rebuilds the study from today's USGS data through the app itself and reports how close it comes; the differences are USGS revisions since April.

The study made two choices the app reproduces only in its "published study" settings: seasons and months needed 15 paired days for mutual information (the full record 30), and a series that never changes scored a mutual information of 0. By default the app asks for 30 paired days everywhere and leaves a constant series without a value, saying why.

## Development
```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
.venv\Scripts\python.exe -m water_coupling_atlas --reload
```

`water_coupling_atlas/resources/` holds two snapshots of USGS reference data: every parameter code, and the name, location, state, HUC and site type of every site with daily data (about 43,000). They make code search and site discovery instant and gentle on USGS. Refresh them now and then with `.venv\Scripts\python.exe scripts\build_catalog.py` (about 130 requests; if USGS stops it, run it again later and it continues where it left off). Sites added after a snapshot are looked up automatically.

The browser app is `water_coupling_atlas/static/`: `index.html` (the three screens), `css/app.css` (the design system: colour tokens for light and dark, controls, layout) and `js/` (one module per screen, plus helpers). Edit and reload; there is nothing to compile. The server tells the browser to check for changed files on every load, so a reload always shows the latest version. The vendored libraries, their versions and how to update them are listed in `static/vendor/README.md`.

## License and data
MIT, see [LICENSE](LICENSE). Data comes from the U.S. Geological Survey's Water Data API. This project is not affiliated with or endorsed by USGS.
