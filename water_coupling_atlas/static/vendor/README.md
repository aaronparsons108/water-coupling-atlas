# Vendored front-end libraries

Served from the app itself, so it works offline and loads nothing from other sites.
All three are MIT licensed. Fetched from the npm registry with `npm pack` on 2026-12-02.

| File | Package | Version | Released | License |
|---|---|---|---|---|
| `alpine-3.17.5.min.js` | [alpinejs](https://www.npmjs.com/package/alpinejs) (`dist/cdn.min.js`) | 3.17.5 | 2026-10-20 | MIT, © Caleb Porzio and contributors |
| `plotly-4.3.0.min.js` | [plotly.js-dist-min](https://www.npmjs.com/package/plotly.js-dist-min) (`plotly.min.js`) | 4.3.0 | 2026-11-10 | MIT, © Plotly Technologies Inc. |
| `topojson/usa_50m.json`, `topojson/usa_110m.json` | [sane-topojson](https://www.npmjs.com/package/sane-topojson) (`dist/`) | 4.0.0 | 2019-07-15 | MIT, © Plotly; boundaries from Natural Earth (public domain) |

To update one: `npm pack <package>@<version> --ignore-scripts`, extract, copy the file
above, change the version in the file name and where it is loaded (Alpine: `index.html`;
Plotly: `js/map.js`), and update this table. `tests/test_app.py` fails if a path is missed.
