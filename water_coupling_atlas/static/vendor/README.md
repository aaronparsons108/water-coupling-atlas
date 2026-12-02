# Vendored front-end libraries

Served from the app itself, so it works offline and loads nothing from other sites.
All three are MIT licensed. Fetched from the npm registry with `npm pack` on 2026-12-02.

| File | Package | Version | Released | License |
|---|---|---|---|---|
| `alpine-3.17.5.min.js` | [alpinejs](https://www.npmjs.com/package/alpinejs) (`dist/cdn.min.js`) | 3.17.5 | 2026-10-20 | MIT, © Caleb Porzio and contributors |
| `plotly-4.3.0.min.js` | [plotly.js-dist-min](https://www.npmjs.com/package/plotly.js-dist-min) (`plotly.min.js`) | 4.3.0 | 2026-11-10 | MIT, © Plotly Technologies Inc. |
| `topojson/usa_50m.json`, `topojson/usa_110m.json`, `topojson/north-america_50m.json` | [sane-topojson](https://www.npmjs.com/package/sane-topojson) (`dist/`) | 4.0.0 | 2019-07-15 | MIT, © Plotly; boundaries from Natural Earth (public domain) |

To update one: `npm pack <package>@<version> --ignore-scripts`, extract, copy the file
above, change the version in the file name and where it is loaded (Alpine: `index.html`;
Plotly: `js/map.js`), and update this table. `tests/test_app.py` fails if a path is missed.

The US map uses `usa_50m.json`; a map framed on one region (Explore, with a region
chosen) uses `north-america_50m.json`. The HUC-2 region outlines drawn over both are not
vendored: they are built from the USGS Watershed Boundary Dataset by
`scripts/build_regions.py` into `static/data/huc2.json`.
