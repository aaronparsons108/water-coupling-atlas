"""Prove that Water Coupling Atlas reproduces the published nitrate study.

    python scripts/research_parity.py offline --nitro-research PATH [--report FILE]
    python scripts/research_parity.py live --nitro-research PATH [--report FILE]
    python scripts/research_parity.py fixture --nitro-research PATH

``offline`` reads the study's own April 2026 downloads (``nitro-research/sitedata``), runs
them through v2's daily-variable builder and analysis engine with the study's rules, and
compares every published number:

- 169 sites x 17 periods (full record, 4 seasons, 12 months): median streamflow, median
  nitrate, nitrate days, paired days, MI(Q;C)
- dissolved oxygen: median, days, MI with nitrate
- normalized MI, bias-corrected and uncorrected, nitrate|streamflow and nitrate|DO

The inputs are the same files, so every number must match (relative difference < 1e-9).
The report (markdown) goes to ``--report`` or the console.

``live`` builds the same study from today's USGS data through the app's own pipeline
(discovery, cache, downloads, daily variables, engine; ~35 requests the first time, a few
afterwards) and reports how close it comes. USGS has revised data since April, so the
report separates sites whose day counts are unchanged. Nitrate and streamflow only.

``fixture`` writes the small Tier-1 fixture (``tests/fixtures/research/``) that the test
suite checks on every commit: a dozen representative sites, same comparisons.

The logic, including exactly how the legacy files are read (the research's own column
rules) and the two study quirks reproduced on purpose, is in
``water_coupling_atlas/parity.py``.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from water_coupling_atlas.parity import (  # noqa: E402
    FLOW,
    NITRATE,
    WINDOW,
    comparisons,
    live_report,
    published,
    read_sitedata,
    report,
    run,
)

FIXTURE_DIR = ROOT / "tests" / "fixtures" / "research"
# Representative sites for the Tier-1 fixture (research site numbers, zeros stripped):
FIXTURE_SITES = {
    "6796500": "00630 only (unfiltered samples); dissolved oxygen site",
    "7055814": "00631 only, short record; MI in seasons/months needs only 15 paired days",
    "3245500": "00631 + 91061 load (lb/day), converted with flow",
    "3159500": "00631 + 91061; USGS added days after April",
    "5465500": "99133 sensor + 83554 load (tons/day)",
    "5418400": "two labelled 99133 sensors averaged + 83554 load + dissolved oxygen",
    "3339000": "labelled 99133 sensors + 91049 load",
    "2248380": "nitrate pinned at 0.04: constant series, MI 0 in the study",
    "4191058": "negative flows (Lake Erie backwater): loads dropped on those days",
    "2358795": "no day with both nitrate and flow: no MI",
    "1408500": "dissolved oxygen site",
    "5420500": "labelled sensors + dissolved oxygen, long record",
}


# -- commands ---------------------------------------------------------------------------------
def offline(nitro: Path, report_path: Path | None, workers: int | None) -> int:
    t0 = time.perf_counter()
    pub = published(nitro)
    sites = set(pub["full"]["key"])
    print(f"Reading {nitro / 'sitedata'} for {len(sites)} published sites ...", flush=True)
    rows = read_sitedata(nitro / "sitedata", sites)
    print(f"  {len(rows):,} values; building and analysing ...", flush=True)
    main, do_results, _ = run(rows, workers=workers, do_sites=set(pub["do_median"]["key"]))
    cmp = comparisons(main, do_results, pub)
    text = report(cmp, "Research parity — offline (April 2026 files)", time.perf_counter() - t0)
    if report_path:
        report_path.write_text(text, encoding="utf-8")
        print(f"Report: {report_path}")
    print(text.split("## Differences")[0])
    return 0 if cmp["match"].all() else 1


def live(nitro: Path, report_path: Path | None, workers: int | None) -> int:
    from water_coupling_atlas.analysis.engine import STUDY_SETTINGS, compute
    from water_coupling_atlas.data.cache import DailyCache
    from water_coupling_atlas.data.download import download, plan_download, select_series
    from water_coupling_atlas.data.units import plan_units
    from water_coupling_atlas.data.variables import CleaningRules, build_daily
    from water_coupling_atlas.settings import settings
    from water_coupling_atlas.usgs.catalog import get_catalog
    from water_coupling_atlas.usgs.client import WaterDataClient
    from water_coupling_atlas.usgs.discovery import discover, published_study_query
    from water_coupling_atlas.usgs.locations import LocationStore
    from water_coupling_atlas.usgs.series import SeriesCatalog

    t0 = time.perf_counter()
    cache_dir = settings.data_dir / "cache"
    with WaterDataClient(api_key=settings.usgs_api_key) as client:
        series = SeriesCatalog(client, cache_dir / "series-metadata")
        found = discover(
            published_study_query(), series, LocationStore(client, cache_dir / "locations.parquet")
        )
        codes = [*NITRATE.codes, *FLOW.codes]
        table, _ = series.for_codes(codes)
        selected = select_series(
            table, found.sites["site_id"], codes, primary_only=False, start=WINDOW[0], end=WINDOW[1]
        )
        cache = DailyCache(cache_dir / "daily")
        plan = plan_download(selected, cache, mode="changes")
        print(
            f"{found.count} sites ({time.perf_counter() - t0:.0f} s); "
            f"download: {plan.requests} requests",
            flush=True,
        )
        t1 = time.perf_counter()
        download(plan, client, cache)
        requests = client.stats.requests
        print(f"  downloaded in {time.perf_counter() - t1:.0f} s", flush=True)
    variables = [NITRATE, FLOW]
    plans = {v.key: plan_units(list(v.codes), get_catalog()) for v in variables}
    t1 = time.perf_counter()
    data = build_daily(
        cache, selected, variables, plans, CleaningRules(), start=WINDOW[0], end=WINDOW[1]
    )
    print(f"  daily variables in {time.perf_counter() - t1:.0f} s", flush=True)
    main = compute(
        data.daily, ["nitrate", "streamflow"], WINDOW, settings=STUDY_SETTINGS, workers=workers
    )
    print(f"  engine in {main.seconds:.0f} s ({main.workers} workers)", flush=True)
    cmp = comparisons(main, None, published(nitro))
    text = live_report(
        cmp,
        f"Research parity — live (USGS data as of {time.strftime('%Y-%m-%d')}, "
        f"{requests} requests)",
        time.perf_counter() - t0,
    )
    if report_path:
        report_path.write_text(text, encoding="utf-8")
        print(f"Report: {report_path}")
    print(text)
    return 0


def fixture(nitro: Path) -> int:
    """Rows + expected values for FIXTURE_SITES, for tests/test_research_parity.py."""
    pub = published(nitro)
    rows = read_sitedata(nitro / "sitedata", set(FIXTURE_SITES))
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    rows.to_parquet(
        FIXTURE_DIR / "sitedata_rows.parquet", index=False, compression="zstd", compression_level=19
    )
    wanted = set(FIXTURE_SITES)
    expected = {name: df[df["key"].isin(wanted)] for name, df in pub.items()}
    for name, df in expected.items():
        df.drop(columns=["key"]).to_csv(FIXTURE_DIR / f"published_{name}.csv", index=False)
    (FIXTURE_DIR / "README.md").write_text(
        "# Research parity fixture\n\nBuilt by `python scripts/research_parity.py fixture "
        "--nitro-research <path>` from the study's April 2026 `sitedata/` files and its "
        "published tables. Sites:\n\n"
        + "".join(f"- {s}: {why}\n" for s, why in FIXTURE_SITES.items()),
        encoding="utf-8",
    )
    size = sum(f.stat().st_size for f in FIXTURE_DIR.iterdir()) / 1024
    print(f"Wrote {FIXTURE_DIR.relative_to(ROOT)}: {len(rows):,} values, {size:.0f} KB")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("offline", "live", "fixture"):
        p = sub.add_parser(name)
        p.add_argument("--nitro-research", type=Path, required=True)
        if name != "fixture":
            p.add_argument("--report", type=Path)
            p.add_argument("--workers", type=int)
    args = parser.parse_args()
    if args.command == "offline":
        return offline(args.nitro_research, args.report, args.workers)
    if args.command == "live":
        return live(args.nitro_research, args.report, args.workers)
    return fixture(args.nitro_research)


if __name__ == "__main__":
    sys.exit(main())
