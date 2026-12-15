<p align="center">
  <img src="docs/brand/logo.svg" width="128" alt="Water Coupling Atlas logo: two water drops that overlap">
</p>

<h1 align="center">Water Coupling Atlas</h1>

<p align="center"><em>How strongly water variables move together, at every USGS site.</em></p>

<p align="center">
  <a href="https://github.com/aaronparsons108/water-coupling-atlas/actions/workflows/ci.yml"><img src="https://github.com/aaronparsons108/water-coupling-atlas/actions/workflows/ci.yml/badge.svg?branch=main" alt="Tests"></a>
  <a href="https://github.com/aaronparsons108/water-coupling-atlas/releases"><img src="https://img.shields.io/github/v/tag/aaronparsons108/water-coupling-atlas?sort=semver&label=version&color=1673c9" alt="Latest version"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-1673c9" alt="Python 3.12 and 3.13">
  <a href="#how-we-know-the-numbers-are-right"><img src="https://img.shields.io/badge/research%20parity-16%2C091%20%2F%2016%2C091-0a7a8c" alt="Research parity: 16,091 of 16,091 numbers reproduced"></a>
  <a href="https://doi.org/10.5281/zenodo.25216869"><img src="https://zenodo.org/badge/DOI/10.5281/zenodo.25216869.svg" alt="DOI 10.5281/zenodo.25216869"></a>
  <a href="CITATION.cff"><img src="https://img.shields.io/badge/cite-CITATION.cff-0a7a8c" alt="How to cite"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2b7a3d" alt="MIT license"></a>
</p>

Pick what you want to explain and what might explain it: nitrate and streamflow, water temperature and dissolved oxygen, conductance and turbidity, or any other USGS water variables. Water Coupling Atlas finds every USGS monitoring site that measures them, downloads the daily data, and shows how strongly they are linked, by season and by region, next to the land and water use upstream of each site. No code.

![Explore: how much streamflow explains nitrate + nitrite at 171 USGS sites](docs/img/explore-map.png)

**Built with:** Python and [FastAPI](https://fastapi.tiangolo.com/) on the server (data download, analysis, figure export), with NumPy, pandas, scikit-learn and matplotlib; plain HTML, CSS and JavaScript in the browser, with [Alpine.js](https://alpinejs.dev/) for the screens and [Plotly.js](https://plotly.com/javascript/) for the charts (both included in the repository, so there is no build step and nothing loads from other sites); and the [USGS Water Data API](https://api.waterdata.usgs.gov/docs/) for data.

It grew out of research with Dr. Peishi Jiang (University of Alabama, Civil, Construction and Environmental Engineering) on the coupling of streamflow and nitrate across the conterminous US. There, every map and scatter plot took its own Python script. Water Coupling Atlas turns that workflow into a few clicks, and is checked against the study's results (see [How we know the numbers are right](#how-we-know-the-numbers-are-right)).

> **Status:** version 2.1.0 (December 2026). It replaces the first version, *USGS Water Explorer* (a Django app, kept at the git tag `v1-django`), and runs on the modern USGS Water Data API, because the legacy WaterServices that v1 used shuts down on 22 February 2027.

## What it does
- **Any variables.** Search USGS parameter codes by name or number, and group several codes into one variable (for example six nitrate + nitrite codes, with loads converted to mg/L as N).
- **Every site at once.** The sites that measure all your variables appear on a map as you choose dates, regions, states and site types, with a live count, before anything downloads.
- **The analysis researchers actually run.** Per-site medians, mutual information, and bias-corrected normalized mutual information, for the full record, each season, each month, or a custom range, with any variable as the one being explained and an optional time lag.
- **Seven ways to look.** A map; any measure against any other (one chart per HUC-2 region if you like); the spread in each region or state; season against season and through the year; when each site has data; the land and water use upstream (GAGES 3); and a table. Everything is kept in the address, so a view can be bookmarked or shared.
- **Clear data rules.** Choose whether provisional, estimated and below-reporting-limit values count, and see for every site how many values each rule left out.
- **Gentle on USGS.** Daily data is downloaded once into a cache that every study shares; a whole study takes about 30 to 50 requests, and bringing it up to date fetches only what USGS has changed since (a few requests).
- **Ready for a paper.** Every chart saves as a PNG (150 or 300 dpi) or an SVG with editable text, drawn with matplotlib in the style of the research's figures, with the study, its build and its data sources written underneath. Tables save as CSV with the same provenance.

![Start a study: pick the variables and see which sites qualify before anything downloads](docs/img/new-study.png)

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

The app opens at <http://127.0.0.1:8765/>. Start from a template (the research's study is one) or from scratch, build it, and explore. Interactive API documentation is at `/api/docs`; everything the screens do, the API does too.

Calling the venv's Python directly (rather than activating the venv) avoids two common problems: PowerShell's script policy, and accidentally installing into an Anaconda base environment.

### Recommended: a free USGS API key
Without a key, USGS allows only a limited number of requests per hour from your network (the number isn't published; we have been stopped after about 140). A key raises the limit to 1,000 per hour, which is what lets you build several studies in an hour. Get one free at <https://api.waterdata.usgs.gov/signup/> (it arrives by email right away), then put it in a file named `.env` next to this README:

```
USGS_API_KEY=your-key
```

`.env` is ignored by git, so the key stays on your computer. Setting `USGS_API_KEY` in the shell works too, and wins over the file.

If USGS does say "slow down", the app stops asking until USGS allows it again and tells you when that will be. Asking again early would only extend the wait.

## Watershed factors and figures
The **Watershed** view sets each study's sites beside eight measures of the land and water use upstream of them, from the USGS [GAGES 3](https://doi.org/10.5066/P138XCM3) data release (bundled with the app): row crops, urban land, major permitted discharges, freshwater withdrawals, canals, artificial flow paths, major dams and the change in reservoir storage, with drainage area listed beside them so a big-river effect shows up as one. It ranks them by how consistently each goes with the measure you are looking at, shows any one site by site and on a map, and can keep to reference-quality basins.

![Watershed: what goes with how much streamflow explains nitrate](docs/img/watershed.png)

The **Figure** button on every view saves what is on screen as a figure for a paper or poster (PNG, 300 dpi PNG or SVG with editable text), drawn with matplotlib on a white page with the study and its data sources written underneath. Colour scales are the app's own blues by default, so the figure looks like the screen; the research's (viridis, plasma), cividis for colour-blind readers, and greys for black-and-white printing are one click away:

![A saved figure: row crops upstream of each site, research style](docs/img/figure-row-crops.png)

## Methods
- **Data.** Daily means (statistic `00003`) from the USGS Water Data API. Several codes for one variable are converted to one unit and averaged per day; loads become concentrations with that day's streamflow. Provisional, estimated and censored (below reporting limit) values are kept or dropped by the study's rules; every value left out is counted per site and rule.
- **Periods.** The full record, the four meteorological seasons (spring March to May, summer June to August, fall September to November, winter December to February), the twelve months, or a custom range. A season means every day of those months across the study window.
- **Medians, means and coverage** per variable, and the days on which each pair of variables both have a value.
- **Lags.** A study can pair the response on day t with the driver on day t − L (the driver leads by L days). Periods pick days by the response's date. Figures name the lag in their title.
- **Mutual information** I(D; R) between a driver D and the response R, in nats, by the k-nearest-neighbour estimator of Kraskov et al. (2004) as implemented in scikit-learn's `mutual_info_regression` (k = 3, fixed random state). It needs 30 paired days by default (the research's study used 15 for seasons and months; its template does too).
- **Normalized mutual information** U(R | D) = I(R; D) / H(R), Theil's uncertainty coefficient (1970): the share of the response's uncertainty the driver explains. It is computed from its own histogram, not from the k-nearest-neighbour value above. Each variable is cut into 16 equal-count bins (tied values can merge bins), and I is the plug-in MI of the 16 × 16 table. The driver is shuffled across the days 100 times (seeded by site number, so results repeat); the mean MI of the shuffles is subtracted, I<sub>c</sub> = max(I − mean null, 0), and U = I<sub>c</sub> / H(R), kept within 0 to 1. So 0 means no more shared information than shuffled days, and 1 means the driver fully determines the response at 16-bin resolution. The shuffles also give a permutation p-value, (b + 1) / 101, where b is the number of shuffles with at least the observed MI. An uncorrected version with Freedman–Diaconis bins is available for comparison, but it partly measures how long a site has been monitored.
- **Regions** are HUC-2 regions from each site's USGS hydrologic unit code; the outlines are drawn from the USGS Watershed Boundary Dataset.
- **Watershed factors.** Spearman's rank correlation across sites between each GAGES 3 factor and the measure shown, with a 95% interval from Fisher's z and variance 1.06 / (n − 3) (Fieller, Hartley and Pearson, 1957), shown for 10 or more sites. GAGES 3 describes each basin in the decade its flow record ends (2001 land cover for records running past 2000); its ranks compare a basin with streams of the same size in the same ecoregion, not nationally. Reference quality is GAGES 3's own status. Several factors grow with basin size (discharges, dams, reservoir storage), so drainage area is ranked beside them; gages on the same river share most of their basin and are not independent; and the intervals are not adjusted for ranking nine variables at once. Read a correlation as a lead, not a cause.

### Limits to keep in mind
- **U still rises with the number of paired days.** Subtracting the shuffle null removes most of the bias but not all. At 12 long-record sites in the nitrate study, U from 30 random days averaged 0.007, from 250 days 0.075, and from the full record (about 4,800 days) 0.104. Compare U between sites and periods with similar numbers of paired days; a month has roughly a twelfth of a full record's days.
- **The p-value overstates significance.** Shuffling single days ignores that each day is like the one before (autocorrelation), and nothing is adjusted for testing many sites and periods. With 100 shuffles it cannot go below 0.0099, and 166 of the nitrate study's 171 sites sit there for the full record.
- **Estimated and below-reporting-limit values are kept by default** (below-limit values at the limit; "half the limit" and "leave out" are options). In the nitrate study, estimated values are about 6% of the nitrate values kept (29,767 of 516,626). Gap-filled estimates can smooth a series, so it is worth rebuilding a copy with "leave out" to check a result.

## How we know the numbers are right
Water Coupling Atlas is checked against the study it grew out of. Given that study's own April 2026 downloads, it reproduces **all 16,091 of the study's numbers** to within floating-point rounding: median streamflow, median nitrate, day counts, paired days and mutual information for 169 sites in the full record, every season and every month; dissolved oxygen; and normalized mutual information, both bias-corrected and uncorrected.

- Every commit runs this check on twelve representative sites (`tests/test_research_parity.py`).
- The full check needs the study's files: `.venv\Scripts\python.exe scripts\research_parity.py offline --nitro-research <path>`.
- `... research_parity.py live --nitro-research <path>` rebuilds the study from today's USGS data through the app itself and reports how close it comes; the differences are USGS revisions since April.
- The watershed correlations match the study's: row crops against median nitrate +0.63 (study +0.62) and against mutual information +0.38 (+0.34), major permitted discharges against mutual information −0.35 (−0.33), with 149 sites against the study's 152.

The study made two choices the app reproduces only in its template's settings: seasons and months needed 15 paired days for mutual information (the full record 30), and a series that never changes scored a mutual information of 0. By default the app asks for 30 paired days everywhere and leaves a constant series without a value, saying why.

## Citing
If you use Water Coupling Atlas in your work, please cite it (GitHub's "Cite this repository" uses [CITATION.cff](CITATION.cff)) and the data behind it. Every release is archived on Zenodo: https://doi.org/10.5281/zenodo.25216869 always points to the latest version, and each version has its own DOI there (2.1.0 is https://doi.org/10.5281/zenodo.25216870).

- Parsons, A., 2026, Water Coupling Atlas (version 2.1.0): Zenodo, https://doi.org/10.5281/zenodo.25216870.
- U.S. Geological Survey. USGS Water Data API. https://api.waterdata.usgs.gov/ (daily values; retrieval dates are written into every export).
- Carlisle, D.M., 2026, GAGES 3: Environmental Setting of USGS Stream Gage Locations in the Conterminous United States: U.S. Geological Survey data release, https://doi.org/10.5066/P138XCM3.
- U.S. Geological Survey. Watershed Boundary Dataset (HUC-2 regions). https://www.usgs.gov/national-hydrography/watershed-boundary-dataset

Methods:

- Kraskov, A., Stögbauer, H., and Grassberger, P., 2004, Estimating mutual information: Physical Review E, v. 69, 066138, https://doi.org/10.1103/PhysRevE.69.066138.
- Pedregosa, F., and others, 2011, Scikit-learn: Machine learning in Python: Journal of Machine Learning Research, v. 12, p. 2825–2830.
- Theil, H., 1970, On the estimation of relationships involving qualitative variables: American Journal of Sociology, v. 76, no. 1, p. 103–154, https://doi.org/10.1086/224909.
- Fieller, E.C., Hartley, H.O., and Pearson, E.S., 1957, Tests for rank correlation coefficients. I: Biometrika, v. 44, p. 470–481, https://doi.org/10.1093/biomet/44.3-4.470.
- Ruddell, B.L., and Kumar, P., 2009, Ecohydrologic process networks: 1. Identification: Water Resources Research, v. 45 (information-theoretic measures with shuffled surrogates, in ecohydrology).

The research it grew out of: Parsons, A., 2026, Investigating the coupled dynamics of streamflow and nitrate-nitrite concentrations at the CONUS scale: poster (mentor Dr. Peishi Jiang), Undergraduate Research and Creative Activity Conference (URCA), University of Alabama, April 2026.

## Development
```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
.venv\Scripts\python.exe -m water_coupling_atlas --reload
```

`water_coupling_atlas/resources/` holds snapshots of reference data: every USGS parameter code; the name, location, state, HUC and site type of every site with daily data (about 43,000); and the GAGES 3 factors for all 23,649 gages. They make code search, site discovery and the Watershed view instant and gentle on USGS. Refresh the USGS ones now and then with `.venv\Scripts\python.exe scripts\build_catalog.py` (about 130 requests; if USGS stops it, run it again later and it continues where it left off; sites added after a snapshot are looked up automatically). Rebuild the GAGES 3 table from the release's CSV with `scripts\build_gages.py <Gages3_Data_2026_01.csv>`.

The browser app is `water_coupling_atlas/static/`: `index.html` (the screens), `css/app.css` (the design system: colour tokens for light and dark, controls, layout) and `js/` (one module per screen, plus helpers). Edit and reload; there is nothing to compile. The server tells the browser to check for changed files on every load, so a reload always shows the latest version. The vendored libraries, their versions and how to update them are listed in `static/vendor/README.md`. Figures are drawn by `water_coupling_atlas/exports/figures.py` from a description the browser sends of what it shows.

Changes between versions are listed in [CHANGELOG.md](CHANGELOG.md), and [CONTRIBUTING.md](CONTRIBUTING.md) says how to report a problem or suggest an idea.

## License and data
The logo is two water drops, one for each variable. Where they overlap is what the two share, which is what mutual information measures.

The code is MIT licensed, see [LICENSE](LICENSE). Data comes from the U.S. Geological Survey's Water Data API (public domain). GAGES 3 is a USGS data release under CC0 1.0. This project is not affiliated with or endorsed by USGS.
