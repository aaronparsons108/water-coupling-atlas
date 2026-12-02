# Water Coupling Atlas

*How strongly water variables move together, at every USGS site.*

Pick what you want to explain and what might explain it: nitrate and streamflow, water temperature and dissolved oxygen, conductance and turbidity, or any other USGS water variables. Water Coupling Atlas finds every USGS monitoring site that measures them, downloads the daily data, and shows how strongly they are linked, by season and by region. No code.

**Built with:** Python and [FastAPI](https://fastapi.tiangolo.com/) on the server (data download, analysis, figure export), plain HTML, CSS and JavaScript in the browser, and the [USGS Water Data API](https://api.waterdata.usgs.gov/docs/) for data.

It grew out of research with Dr. Peishi Jiang (University of Alabama, Civil, Construction and Environmental Engineering) on the coupling of streamflow and nitrate across the conterminous US. There, every map and scatter plot took its own Python script. Water Coupling Atlas turns that workflow into a few clicks, and is checked against the published results.

> **Status: version 2 is being rebuilt** (and renamed from *USGS Water Explorer*). The first version (a Django app) is preserved at the git tag `v1-django`. Version 2 runs on the modern [USGS Water Data API](https://api.waterdata.usgs.gov/docs/), because the legacy WaterServices that v1 used shuts down on 22 February 2027. So far: the server, the USGS data client, and parameter-code search (try <http://127.0.0.1:8765/api/parameters?q=nitrate>). Site discovery, downloads and the analysis arrive over the next commits.

## What it does
- **Any variables.** Search USGS parameter codes by name or number, and group several codes into one variable (for example six nitrate + nitrite codes, with loads converted to mg/L as N).
- **Every site at once.** The sites that measure all your variables appear on a map as you choose, before anything downloads.
- **The analysis researchers actually run.** Per-site medians, mutual information, and bias-corrected normalized mutual information, for the full record, each season, each month, or a custom range. Results are grouped by HUC-2 region, and watershed factors from GAGES-III can be layered on.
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

### Optional: a USGS API key
Without a key, USGS allows 1,000 requests per hour from your network. A full study needs a few dozen, so a key is optional, but it raises that limit. Get a free key at <https://api.waterdata.usgs.gov/signup/>, then set it before starting the app:

```powershell
$env:USGS_API_KEY = "your-key"
```
```bash
export USGS_API_KEY="your-key"
```

## Development
```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
.venv\Scripts\python.exe -m water_coupling_atlas --reload
```

The parameter-code catalog in `water_coupling_atlas/resources/` is a snapshot of the USGS catalog. Refresh it with `.venv\Scripts\python.exe scripts\build_catalog.py` (about four requests).

## License and data
MIT, see [LICENSE](LICENSE). Data comes from the U.S. Geological Survey's Water Data API. This project is not affiliated with or endorsed by USGS.
