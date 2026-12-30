#!/usr/bin/env python3
"""Rate-limited local-cached client for Duck Inspector Ukrainian Archival API.

API reference: https://inspector.duckarchive.com/reference (7M+ records across 46 archives).
Design constraints:
- Strict sliding-window rate limiter: <= 5 requests per 10 seconds (enforced locally).
- Persistent SQLite response cache (WAL mode, default TTL 7 days) so repeated lookups
  cost 0 network calls and work in `--offline` mode.
- Zero external dependencies (Python 3.10+ stdlib only).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from contextlib import closing
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import quote

DEFAULT_BASE_URL = "https://inspector.duckarchive.com"
DEFAULT_USER_AGENT = os.environ.get("LINEAGE_USER_AGENT", "LineageKit/1.0 (+https://github.com/Basiliksys/lineage-kit)")
MAX_REQUESTS_PER_WINDOW = 5
WINDOW_SECONDS = 10.0
DEFAULT_TTL_SECONDS = 7 * 24 * 3600



DUCK_BASE_URL = "https://inspector.duckarchive.com"
DUCK_SEARCH_ALLOWED_KEYS: frozenset[str] = frozenset({
    "title", "fuzziness", "author", "place", "lat", "lng", "radius_m",
    "year_from", "year_to", "tags", "archive", "fond", "inventory", "file", "is_online",
})
DUCK_SEARCH_MAX_ROWS = 50
_RE_LATIN = re.compile(r"[A-Za-z]")


def build_duck_search_payload(**kwargs: Any) -> dict[str, Any]:
    """Validate and normalize a POST /api/search payload per Duck Inspector OpenAPI v2.0.0.

    - Whitelists only documented keys (drops None / empty strings).
    - Rejects Latin characters in Cyrillic catalog text fields (API returns HTTP 400).
    - Enforces mutual exclusion of `place` and `lat`/`lng`/`radius_m`.
    - Clamps `fuzziness` to 0 or [0.3, 1.0]; casts years and coordinates to strings.
    """
    payload: dict[str, Any] = {}
    for k, v in kwargs.items():
        if k not in DUCK_SEARCH_ALLOWED_KEYS:
            raise ValueError(f"Unsupported Duck Inspector search field: {k}")
        if v is None or v == "":
            continue
        payload[k] = v

    if "place" in payload and any(k in payload for k in ("lat", "lng", "radius_m")):
        raise ValueError("`place` is mutually exclusive with `lat`/`lng`/`radius_m`")

    for text_field in ("title", "author", "place"):
        if text_field in payload and _RE_LATIN.search(str(payload[text_field])):
            raise ValueError(f"Duck Inspector rejects Latin letters in `{text_field}`: {payload[text_field]!r}")

    if "fuzziness" in payload:
        fz = float(payload["fuzziness"])
        if fz <= 0.0:
            payload["fuzziness"] = 0
        else:
            payload["fuzziness"] = round(max(0.3, min(1.0, fz)), 3)

    for str_num in ("year_from", "year_to", "lat", "lng"):
        if str_num in payload:
            payload[str_num] = str(payload[str_num])
    if "radius_m" in payload:
        payload["radius_m"] = int(payload["radius_m"])
    return payload


def build_duck_catalog_url(
    archive: str,
    fond: str | None = None,
    inventory: str | None = None,
    file_code: str | None = None,
    page: int | None = None,
    base_url: str = DUCK_BASE_URL,
) -> str:
    """Build percent-encoded Duck Inspector /api/catalog/... URL for Cyrillic archive codes."""
    segs = [quote(str(archive), safe="")]
    if fond is not None:
        segs.append(quote(str(fond), safe=""))
    if inventory is not None:
        segs.append(quote(str(inventory), safe=""))
    if file_code is not None:
        segs.append(quote(str(file_code), safe=""))
    url = f"{base_url.rstrip('/')}/api/catalog/" + "/".join(segs)
    if page is not None and inventory is not None and file_code is None:
        url += f"?page={max(0, int(page))}"
    return url


class SlidingWindowRateLimiter:
    """Thread-safe/deterministic sliding-window rate limiter (<= max_calls per window_sec)."""

    def __init__(
        self,
        max_calls: int = MAX_REQUESTS_PER_WINDOW,
        window_sec: float = WINDOW_SECONDS,
        clock_fn: Any = time.monotonic,
        sleep_fn: Any = time.sleep,
    ) -> None:
        self.max_calls = max(1, int(max_calls))
        self.window_sec = max(0.01, float(window_sec))
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._timestamps: deque[float] = deque()

    def acquire(self) -> float:
        """Block if needed to stay within rate limit; returns seconds waited."""
        waited = 0.0
        now = self._clock()
        while self._timestamps and (now - self._timestamps[0]) >= self.window_sec:
            self._timestamps.popleft()
        if len(self._timestamps) >= self.max_calls:
            wait = self.window_sec - (now - self._timestamps[0]) + 0.05
            if wait > 0:
                self._sleep(wait)
                waited = wait
            now = self._clock()
            while self._timestamps and (now - self._timestamps[0]) >= self.window_sec:
                self._timestamps.popleft()
        self._timestamps.append(self._clock())
        return waited


class DuckInspectorClient:
    def __init__(
        self,
        cache_db: Path = Path("data/cache/duck_inspector_cache.db"),
        base_url: str = DEFAULT_BASE_URL,
        ttl_sec: int = DEFAULT_TTL_SECONDS,
        offline: bool = False,
        timeout: int = 30,
        rate_limiter: SlidingWindowRateLimiter | None = None,
        http_opener: Any = None,
    ) -> None:
        self.cache_db = Path(cache_db)
        self.base_url = base_url.rstrip("/")
        self.ttl_sec = int(ttl_sec)
        self.offline = bool(offline)
        self.timeout = int(timeout)
        self.limiter = rate_limiter or SlidingWindowRateLimiter()
        self._opener = http_opener
        self._init_db()

    def _init_db(self) -> None:
        self.cache_db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(str(self.cache_db), timeout=15.0)) as con, con:
            con.execute("PRAGMA journal_mode=WAL;")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS http_cache (
                    cache_key TEXT PRIMARY KEY,
                    method TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    fetched_at REAL NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            con.commit()

    @staticmethod
    def _make_key(method: str, endpoint: str, body: dict[str, Any] | None = None) -> str:
        raw = json.dumps({"m": method.upper(), "e": endpoint, "b": body or {}}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _get_cached(self, key: str) -> dict[str, Any] | None:
        now = time.time()
        with closing(sqlite3.connect(str(self.cache_db), timeout=15.0)) as con:
            row = con.execute(
                "SELECT fetched_at, payload_json FROM http_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        fetched_at, payload_json = row
        if not self.offline and self.ttl_sec > 0 and (now - float(fetched_at)) > self.ttl_sec:
            return None
        return json.loads(payload_json)

    def _put_cached(self, key: str, method: str, endpoint: str, payload: dict[str, Any]) -> None:
        with closing(sqlite3.connect(str(self.cache_db), timeout=15.0)) as con, con:
            con.execute(
                """
                INSERT OR REPLACE INTO http_cache (cache_key, method, endpoint, fetched_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (key, method.upper(), endpoint, time.time(), json.dumps(payload, ensure_ascii=False)),
            )
            con.commit()

    def _request_json(self, method: str, endpoint: str, body: dict[str, Any] | None = None, force: bool = False) -> dict[str, Any]:
        key = self._make_key(method, endpoint, body)
        if not force:
            cached = self._get_cached(key)
            if cached is not None:
                return {"source": "cache", "data": cached}

        if self.offline:
            return {"source": "offline_miss", "error": f"Cache miss in offline mode for {method} {endpoint}", "data": None}

        url = f"{self.base_url}{endpoint}"
        parsed_u = urllib.parse.urlsplit(url)
        if parsed_u.scheme not in ("http", "https") or not parsed_u.netloc:
            raise ValueError(f"Unsupported URL scheme for DuckInspectorClient: {url!r}")
        self.limiter.acquire()
        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
        data_bytes = None
        if body is not None:
            data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
        opener = self._opener or urllib.request.urlopen
        max_json_bytes = 10 * 1024 * 1024
        with opener(req, timeout=self.timeout) as resp:
            raw_bytes = resp.read(max_json_bytes + 1) if self._opener is None else resp.read()
        if len(raw_bytes) > max_json_bytes:
            raise ValueError(f"Duck Inspector response exceeded {max_json_bytes} bytes")
        raw = raw_bytes.decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip() else {}
        self._put_cached(key, method, endpoint, parsed)
        return {"source": "network", "data": parsed}

    def get_catalog(self, archive: str, fond: str, inventory: str, page: int = 0, force: bool = False) -> dict[str, Any]:
        a = urllib.parse.quote(archive.strip())
        f = urllib.parse.quote(fond.strip())
        i = urllib.parse.quote(inventory.strip())
        endpoint = f"/api/catalog/{a}/{f}/{i}?page={max(0, int(page))}"
        return self._request_json("GET", endpoint, force=force)

    def search_records(
        self,
        query: str,
        archive: str | None = None,
        is_online: bool = True,
        page: int = 0,
        force: bool = False,
    ) -> dict[str, Any]:
        payload = build_duck_search_payload(
            title=query.strip(),
            archive=archive.strip() if archive else None,
            is_online=bool(is_online),
        )
        payload["page"] = max(0, int(page))
        return self._request_json("POST", "/api/search", body=payload, force=force)

    def cache_stats(self) -> dict[str, Any]:
        with closing(sqlite3.connect(str(self.cache_db), timeout=15.0)) as con:
            count = con.execute("SELECT COUNT(*) FROM http_cache").fetchone()[0]
        return {"cache_db": str(self.cache_db), "entries": int(count), "offline": self.offline}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache-db", type=Path, default=Path("data/cache/duck_inspector_cache.db"))
    p.add_argument("--offline", action="store_true", help="Serve strictly from local SQLite cache (0 network calls)")
    p.add_argument("--force", action="store_true", help="Bypass local cache TTL")
    sub = p.add_subparsers(dest="cmd", required=True)

    pc = sub.add_parser("catalog", help="Fetch archive/fond/inventory catalog page")
    pc.add_argument("archive", help="Archive code (e.g. DAViO, CDIAK)")
    pc.add_argument("fond", help="Fond number (e.g. 904)")
    pc.add_argument("inventory", help="Inventory/Opys number (e.g. 27)")
    pc.add_argument("--page", type=int, default=0)

    ps = sub.add_parser("search", help="Search digitized archival descriptions")
    ps.add_argument("query", help="Search query (village, parish, surname)")
    ps.add_argument("--archive", help="Optional archive filter")
    ps.add_argument("--all", dest="all_records", action="store_true", help="Include non-digitized records")
    ps.add_argument("--page", type=int, default=0)

    sub.add_parser("cache-stats", help="Show local SQLite cache statistics")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    client = DuckInspectorClient(cache_db=args.cache_db, offline=args.offline)
    if args.cmd == "cache-stats":
        print(json.dumps(client.cache_stats(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "catalog":
        res = client.get_catalog(args.archive, args.fond, args.inventory, page=args.page, force=args.force)
    else:
        res = client.search_records(args.query, archive=args.archive, is_online=not args.all_records, page=args.page, force=args.force)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("source") != "offline_miss" else 1


if __name__ == "__main__":
    raise SystemExit(main())
