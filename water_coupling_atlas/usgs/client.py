"""Client for the USGS Water Data API (https://api.waterdata.usgs.gov).

Four facts about the API shape this module, all measured against the live service:

1. **CSV pages carry no next-page link.** A CSV response that comes back with exactly
   ``limit`` rows has been cut off, silently. :meth:`WaterDataClient.items_csv` therefore
   raises :class:`PageFull` instead of returning a truncated table.
2. **Sorted queries return only their first page**, and unsorted offset paging has no
   guaranteed order between requests. So large CSV pulls are split by **time window**
   instead (:meth:`~WaterDataClient.items_csv_by_time`): time ranges partition the rows
   exactly, so the union of the pieces is complete by construction.
3. **JSON pages carry a cursor ``next`` link** that keeps every filter. Catalog-sized pulls
   that cannot be split by time use it (:meth:`~WaterDataClient.items_json`).
4. **Rejected (HTTP 429) requests still count against the hourly limit**: 1,000 requests
   per hour per IP address without an API key. After a 429 the client sends nothing until
   ``retry-after`` has passed; retrying early only extends the lockout.

Long id lists go in the query string (``id=a,b,c``): POST bodies with more than a few dozen
ids are refused (HTTP 403), and URLs over about 8,000 characters are rejected (HTTP 414),
so :meth:`~WaterDataClient.items_csv_by_ids` sizes each batch by URL length.

One client is shared by the whole server, so a 429 seen by one user's request stops all of
them; the lockout and counters are guarded by a lock.
"""

from __future__ import annotations

import io
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote

import httpx
import pandas as pd

from .. import __version__

BASE_URL = "https://api.waterdata.usgs.gov/ogcapi/v1"
MAX_LIMIT = 50_000
USER_AGENT = (
    f"water-coupling-atlas/{__version__} (+https://github.com/aaronparsons108/water-coupling-atlas)"
)
# Used when a 429 arrives without a usable retry-after header.
DEFAULT_LOCKOUT_SECONDS = 3600.0
# Characters of encoded id list per request. USGS rejects URLs over ~8,000 characters;
# this leaves room for the rest of the query.
MAX_ID_CHARS = 6_000


class UsgsError(Exception):
    """A USGS request failed. The message is written to be shown to the user as is."""


class RateLimited(UsgsError):
    """USGS refused the request because the hourly limit is used up."""

    def __init__(self, retry_after_seconds: float, resume_at: datetime):
        self.retry_after_seconds = retry_after_seconds
        self.resume_at = resume_at
        minutes = max(1, round(retry_after_seconds / 60))
        super().__init__(
            f"USGS asked us to slow down: the hourly request limit is used up. Requests "
            f"resume in about {minutes} min (at {resume_at:%H:%M} UTC). A free API key from "
            f"https://api.waterdata.usgs.gov/signup/ raises the limit."
        )


class UsgsUnavailable(UsgsError):
    """USGS could not be reached, or kept failing, after retries."""


class PageFull(UsgsError):
    """A CSV page came back exactly full, so it may be missing rows. Narrow the request."""

    def __init__(self, collection: str, limit: int):
        self.collection = collection
        self.limit = limit
        super().__init__(
            f"USGS returned a full page of {limit:,} {collection} rows, so the result may be "
            "incomplete. Narrow the request (fewer sites or a shorter time window)."
        )


@dataclass
class RequestStats:
    """Counters for one client, shown to the user as the request budget."""

    requests: int = 0
    bytes: int = 0
    seconds: float = 0.0
    retries: int = 0
    # From the x-ratelimit-remaining header; None when USGS doesn't send it.
    remaining: int | None = None
    by_collection: dict[str, int] = field(default_factory=dict)


def _read_csv(text: str, *, geometry: bool = False) -> pd.DataFrame:
    """Parse a CSV page. Every column stays text, so site numbers keep their leading zeros.

    With ``geometry`` the point coordinates are kept as ``x`` (longitude) and ``y``
    (latitude); otherwise they are dropped (skipGeometry=true still emits empty columns).
    """
    if not text.strip():
        return pd.DataFrame()
    df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, na_values=[""])
    if geometry:
        return df
    return df.drop(columns=[c for c in ("x", "y") if c in df.columns])


def _retry_after_seconds(response: httpx.Response) -> float:
    raw = response.headers.get("retry-after", "")
    try:
        seconds = float(raw)
    except ValueError:
        return DEFAULT_LOCKOUT_SECONDS
    return seconds if seconds > 0 else DEFAULT_LOCKOUT_SECONDS


def _plain_error(response: httpx.Response) -> str:
    """The API's own error description, without the JSON wrapping."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(body, dict):
        inner = body.get("error", body)
        if isinstance(inner, dict):
            return str(inner.get("description") or inner.get("message") or inner)[:200]
    return str(body)[:200]


class WaterDataClient:
    """A polite, budget-aware client for the USGS Water Data API.

    ``transport``, ``sleep`` and ``clock`` exist so tests can run without the network or
    real waiting; everything else should use the defaults.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = BASE_URL,
        timeout: float = 180.0,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        headers = {"User-Agent": USER_AGENT}
        if api_key:
            headers["X-Api-Key"] = api_key
        self._http = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers=headers,
            transport=transport,
            follow_redirects=True,
        )
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock = clock
        self._blocked_until = 0.0
        self._lock = threading.Lock()
        self.stats = RequestStats()

    # -- lifecycle ---------------------------------------------------------------------
    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> WaterDataClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- the one place requests are sent ----------------------------------------------
    def request(self, url: str, params: dict | None = None) -> httpx.Response:
        """GET ``url`` with retries for transient failures and a hard stop on 429."""
        collection = url.split("/collections/")[-1].split("/")[0] if "/collections/" in url else url
        for attempt in range(self._max_retries + 1):
            self.check_not_blocked()
            started = time.perf_counter()
            try:
                response = self._http.get(url, params=params)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt == self._max_retries:
                    raise UsgsUnavailable(
                        f"Could not reach USGS ({type(exc).__name__}). Check the internet "
                        "connection and try again."
                    ) from exc
                with self._lock:
                    self.stats.retries += 1
                self._sleep(2.0**attempt)
                continue

            self._count(response, collection, time.perf_counter() - started)
            if response.status_code == 429:
                wait = _retry_after_seconds(response)
                with self._lock:
                    self._blocked_until = max(self._blocked_until, self._clock() + wait)
                raise RateLimited(wait, self._resume_at(wait))
            if response.status_code >= 500:
                if attempt == self._max_retries:
                    raise UsgsUnavailable(
                        f"USGS returned HTTP {response.status_code} after "
                        f"{self._max_retries + 1} tries. The service may be down; try later."
                    )
                with self._lock:
                    self.stats.retries += 1
                self._sleep(2.0**attempt)
                continue
            if response.status_code >= 400:
                raise UsgsError(
                    f"USGS rejected the request (HTTP {response.status_code}): "
                    f"{_plain_error(response)}"
                )
            return response
        raise AssertionError("unreachable")  # pragma: no cover

    def check_not_blocked(self) -> None:
        """Raise :class:`RateLimited` while a 429 lockout is in force, without a request."""
        with self._lock:
            remaining_lockout = self._blocked_until - self._clock()
        if remaining_lockout > 0:
            raise RateLimited(remaining_lockout, self._resume_at(remaining_lockout))

    def _count(self, response: httpx.Response, collection: str, seconds: float) -> None:
        with self._lock:
            s = self.stats
            s.requests += 1
            s.bytes += len(response.content)
            s.seconds += seconds
            s.by_collection[collection] = s.by_collection.get(collection, 0) + 1
            remaining = response.headers.get("x-ratelimit-remaining")
            if remaining is not None and remaining.isdigit():
                s.remaining = int(remaining)

    def _resume_at(self, seconds: float) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=seconds)

    # -- CSV: compact, one page per request -------------------------------------------
    def items_csv(
        self,
        collection: str,
        params: dict | None = None,
        *,
        limit: int = MAX_LIMIT,
        geometry: bool = False,
    ) -> pd.DataFrame:
        """All items matching ``params`` from one CSV request.

        Raises :class:`PageFull` if the page is exactly full: CSV has no next link, so a
        full page means rows may be missing, and returning it would be silently wrong.
        With ``geometry``, point coordinates come back as columns ``x`` and ``y``.
        """
        query = {
            **(params or {}),
            "f": "csv",
            "skipGeometry": "false" if geometry else "true",
            "limit": limit,
        }
        response = self.request(f"/collections/{collection}/items", query)
        df = _read_csv(response.text, geometry=geometry)
        if len(df) >= limit:
            raise PageFull(collection, limit)
        return df

    def items_csv_by_ids(
        self,
        collection: str,
        ids: Iterable[str],
        params: dict | None = None,
        *,
        id_param: str = "id",
        max_id_chars: int = MAX_ID_CHARS,
        geometry: bool = False,
    ) -> pd.DataFrame:
        """Items for a long list of ids, as many ids per request as the URL allows."""
        frames = []
        for batch in chunked_by_length(list(dict.fromkeys(ids)), max_id_chars):
            query = {**(params or {}), id_param: ",".join(batch)}
            df = self.items_csv(collection, query, geometry=geometry)
            if not df.empty:
                frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    def items_csv_by_time(
        self,
        collection: str,
        params: dict,
        start: date,
        end: date,
        *,
        limit: int = MAX_LIMIT,
    ) -> pd.DataFrame:
        """Like :meth:`items_csv` over ``start``..``end`` (inclusive), splitting the window
        in half whenever a page comes back full, until every piece fits."""
        query = {**params, "time": f"{start.isoformat()}/{end.isoformat()}"}
        try:
            return self.items_csv(collection, query, limit=limit)
        except PageFull:
            if start >= end:
                raise  # a single day still overflows: the caller must send fewer sites
        middle = start + (end - start) // 2
        left = self.items_csv_by_time(collection, params, start, middle, limit=limit)
        right = self.items_csv_by_time(
            collection, params, middle + timedelta(days=1), end, limit=limit
        )
        frames = [f for f in (left, right) if not f.empty]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    def items_csv_for_sites(
        self,
        collection: str,
        site_ids: Iterable[str],
        params: dict,
        start: date,
        end: date,
        *,
        sites_per_request: int = 25,
        limit: int = MAX_LIMIT,
    ) -> pd.DataFrame:
        """Rows for many monitoring locations, a batch of sites per request."""
        frames = []
        for batch in chunked(list(site_ids), sites_per_request):
            query = {**params, "monitoring_location_id": ",".join(batch)}
            df = self.items_csv_by_time(collection, query, start, end, limit=limit)
            if not df.empty:
                frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    # -- JSON: cursor paging, for catalog-sized pulls ---------------------------------
    def items_json(
        self, collection: str, params: dict | None = None, *, limit: int = MAX_LIMIT
    ) -> list[dict]:
        """Every matching item's properties (plus ``id``), following cursor next links."""
        query = {**(params or {}), "f": "json", "skipGeometry": "true", "limit": limit}
        url: str | None = f"/collections/{collection}/items"
        out: list[dict] = []
        first = True
        while url:
            response = self.request(url, query if first else None)
            first = False
            body = response.json()
            features = body.get("features") or []
            for feature in features:
                props = dict(feature.get("properties") or {})
                props.setdefault("id", feature.get("id"))
                out.append(props)
            if not features:
                break
            url = next(
                (link.get("href") for link in body.get("links", []) if link.get("rel") == "next"),
                None,
            )
        return out


def chunked(items: list[str], size: int) -> Iterator[list[str]]:
    """Split ``items`` into consecutive lists of at most ``size``."""
    if size < 1:
        raise ValueError("size must be at least 1")
    for i in range(0, len(items), size):
        yield items[i : i + size]


def chunked_by_length(items: list[str], max_chars: int) -> Iterator[list[str]]:
    """Split ``items`` into lists whose comma-joined, URL-encoded form fits ``max_chars``.

    Commas are encoded as ``%2C`` (3 characters), which the budget accounts for.
    """
    batch: list[str] = []
    used = 0
    for item in items:
        cost = len(quote(item, safe="")) + (3 if batch else 0)
        if batch and used + cost > max_chars:
            yield batch
            batch, used = [], 0
            cost = len(quote(item, safe=""))
        batch.append(item)
        used += cost
    if batch:
        yield batch


def site_id(site_number: str, agency: str = "USGS") -> str:
    """``01408500`` → ``USGS-01408500``, the form the Water Data API uses."""
    s = str(site_number).strip()
    return s if "-" in s else f"{agency}-{s}"
