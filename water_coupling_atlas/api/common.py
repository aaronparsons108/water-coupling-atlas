"""Shared helpers for the JSON API."""

from __future__ import annotations

import math

import pandas as pd


def column(values: pd.Series) -> list:
    """A column as JSON-ready values: missing -> null, dates -> YYYY-MM-DD, numbers to 7
    significant digits (plenty for display and plotting; exports keep full precision)."""
    if pd.api.types.is_datetime64_any_dtype(values):
        return [None if pd.isna(v) else v.strftime("%Y-%m-%d") for v in values]
    if pd.api.types.is_bool_dtype(values):
        return [None if pd.isna(v) else bool(v) for v in values]
    if pd.api.types.is_integer_dtype(values):
        return [None if pd.isna(v) else int(v) for v in values]
    if pd.api.types.is_float_dtype(values):
        return [None if not math.isfinite(v) else float(f"{v:.7g}") for v in values]
    return [None if pd.isna(v) else str(v) if not isinstance(v, str) else v for v in values]


def columns(df: pd.DataFrame) -> dict[str, list]:
    """A table column by column: ``{"site_id": [...], "lat": [...]}``. Compact, and it
    plots directly (``x = data.lon``)."""
    return {str(c): column(df[c]) for c in df.columns}
