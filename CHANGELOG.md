# Changelog

All notable changes to Water Coupling Atlas. Versions follow [semantic versioning](https://semver.org/).

## Unreleased
- A logo: two water drops that overlap, for two variables and what they share. It is the app's icon and header mark, and heads the README with badges for tests, version, Python, research parity, citation and license.
- Brand files in `docs/brand/`: the logo as SVG and PNG, a GitHub social preview card and a square card for posts.
- This changelog, `CONTRIBUTING.md`, and issue forms for problems and ideas.
- Keywords, classifiers and project links in `pyproject.toml`.
- A DOI: releases are archived on Zenodo, 10.5281/zenodo.25216869 for all versions (10.5281/zenodo.25216870 for 2.1.0), with a badge in the README and the DOI in `CITATION.cff`.

## 2.1.0 (2026-12-14)
### Figures
- Saved figures use the app's own blues by default, so a downloaded map or heatmap looks like the screen. The Figure menu offers the research's colours, viridis, cividis, plasma, magma and greys as swatches, and remembers the choice.
- Axes and colour bars use formal names, such as "Normalized MI, U(Nitrate + nitrite | Streamflow)"; mutual information axes say nats.
- Titles and file names name the lag when a study uses one.
- The footer names the app version that drew the figure, and the one that computed the numbers when that was another.
- Map captions state the projection; box and band captions say what the boxes and bands show.

### Explore
- Coverage rows are labelled by HUC-2 region, on screen and in the figure.
- Watershed lists drainage area beside the eight GAGES 3 factors, so a big-river effect shows up as one.

### Statistics wording
- "Chance the link is random" is now "Permutation p-value", with what it does not account for: autocorrelation, many tests, and a floor of 0.0099 with 100 shuffles.
- U's description says it still rises with the number of paired days (measured: 0.007 from 30 days, 0.075 from 250, 0.104 from the full record at 12 long-record sites).
- The README writes out how U and its p-value are computed, adds lags and a "Limits to keep in mind" section, and cites Theil (1970) and Ruddell and Kumar (2009).

### Launcher
- Starting the app when it is already running says the port is in use and how to start another copy.

## 2.0.0 (2026-12-05)
A rebuild on the modern USGS Water Data API, replacing the Django app.
- Search USGS parameter codes by name or number, and group codes into variables with unit conversion.
- Live site discovery on a map, with a count, before anything downloads.
- A shared download cache that is gentle on USGS, with data rules for provisional, estimated and below-reporting-limit values.
- The analysis: medians, k-nearest-neighbour mutual information and bias-corrected normalized mutual information by full record, season, month or custom range, with any variable as the one explained and an optional lag.
- Research parity: all 16,091 published numbers of the nitrate and streamflow study reproduced from its April 2026 downloads.
- Studies, with templates for the published research.
- Explore with seven views (map, compare, spread, seasons, coverage, watershed, table), the GAGES 3 watershed factors, and figures as PNG, 300 dpi PNG or SVG.

## 1.x: USGS Water Explorer
The first version, a Django app on the legacy USGS WaterServices, kept at the git tag `v1-django`.
