"""Per-site metric computation for the explorer.

Every metric (per-group medians, mutual information and normalized MI between
each pair of groups) is an aggregate over a small set of per-day, per-site
tables. The download step writes those tables once (``cache``); medians and MI
are then recomputed over any date, season or month slice in memory
(``metrics``), which is what lets a filter change return without touching disk.
"""
