#!/usr/bin/env python3
"""Smart split-tunnel proxy router & offline SQLite cache for archival portals.

Routes fast direct Ukrainian/international archives (FamilySearch, DAViO, CDIAK,
Wikimedia, Archium) directly at full local speed while routing geo-blocked Russian
archives (Pamyat Naroda, OBD Memorial, Podvig Naroda, Yandex Archive, VGD, GARF,
RGIA, RGADA) through an optional user-configured HTTP/SOCKS5 proxy (e.g. Cloudflare
WARP ``socks5h://127.0.0.1:40000`` or local VPN proxy) — and caches fetched
responses locally in SQLite WAL so slow endpoints are hit only once.
"""

from __future__ import annotations

import argparse
import contextlib
import email.utils
import hashlib
import json
import os
import random
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from curl_cffi import requests as curl_requests  # type: ignore[import-not-found]
    HAS_CURL_CFFI = True
except ImportError:
    curl_requests = None
    HAS_CURL_CFFI = False

# Domains accessible directly at full speed (never route through slow proxy)
DIRECT_ARCHIVE_DOMAINS: tuple[str, ...] = (
    "familysearch.org",
    "wikimedia.org",
    "wikipedia.org",
    "wikidata.org",
    "wiktionary.org",
    "archives.gov.ua",
    "cdiak.archives.gov.ua",
    "davio.gov.ua",
    "dako.gov.ua",
    "archium.archives.gov.ua",
    "babyn-yar.org",
    "pra.in.ua",
    "ridni.org",
    "szukajwarchiwach.gov.pl",
    "geneteka.genealodzy.pl",
    "agadd.home.net.pl",
)

# Wikimedia / polite-API domains that require a compliant bot User-Agent (no browser impersonation)
WIKIMEDIA_DOMAINS: tuple[str, ...] = (
    "wikimedia.org",
    "wikipedia.org",
    "wikidata.org",
    "wiktionary.org",
)

# Geo-blocked or throttled Russian/Belarusian archive portals requiring VPN/proxy
PROXY_ARCHIVE_DOMAINS: tuple[str, ...] = (
    "pamyat-naroda.ru",
    "obd-memorial.ru",
    "podvignaroda.ru",
    "yandex.ru",
    "ya.ru",
    "cgamos.ru",
    "garf.ru",
    "rgia.su",
    "rgada.info",
    "vgd.ru",
    "forum.vgd.ru",
    "gwar.mil.ru",
    "rusneb.ru",
)

MAX_CACHE_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap per cached response
RETRYABLE_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})
HARD_STOP_STATUSES: frozenset[int] = frozenset({403})
POLITE_USER_AGENT = "LineageRepo-ArchivalResearch/1.0 (Personal Genealogy; local-first cache)"
CAPTCHA_MARKERS: tuple[bytes, ...] = (
    b"cf-challenge",
    b"cf_chl_opt",
    b"challenges.cloudflare.com",
    b"captcha-delivery",
    b"smartcaptcha",
    b"checkcaptcha",
    b"showcaptcha",
)


def _match_domain(host: str, domain: str) -> bool:
    h = host.lower().strip(".")
    d = domain.lower().strip(".")
    return h == d or h.endswith("." + d)


def is_wikimedia_host(url: str) -> bool:
    """Return True if URL targets Wikimedia properties requiring a polite bot UA."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if not host:
        return False
    return any(_match_domain(host, d) for d in WIKIMEDIA_DOMAINS)


def classify_url_route(url: str) -> str:
    """Return 'PROXY' for blocked RU archive domains, else 'DIRECT'."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return "DIRECT"
    for d in PROXY_ARCHIVE_DOMAINS:
        if _match_domain(host, d):
            return "PROXY"
    for d in DIRECT_ARCHIVE_DOMAINS:
        if _match_domain(host, d):
            return "DIRECT"
    return "DIRECT"


def generate_pac_script(
    proxy_directive: str = "SOCKS5 127.0.0.1:1080; PROXY 127.0.0.1:8080; DIRECT",
    extra_proxy_domains: list[str] | None = None,
) -> str:
    """Generate a browser PAC (Proxy Auto-Config) file for split-tunneling.

    Only blocked Russian archive domains use the VPN/proxy; all Ukrainian archives,
    FamilySearch, Google Drive, Antigravity, and local services stay 100% DIRECT.
    """
    domains = list(PROXY_ARCHIVE_DOMAINS)
    for d in extra_proxy_domains or []:
        clean = d.strip().lower().lstrip(".")
        if clean and clean not in domains:
            domains.append(clean)

    checks = "\n".join(
        f'    if (dnsDomainIs(host, "{d}") || host === "{d}") return PROXY;'
        for d in domains
    )
    return (
        "// Lineage Kit Split-Tunnel PAC — routes ONLY blocked RU archives via proxy\n"
        "// All Ukrainian archives, FamilySearch, Drive, and general traffic stay DIRECT.\n"
        "function FindProxyForURL(url, host) {\n"
        "    host = host.toLowerCase();\n"
        f'    var PROXY = "{proxy_directive}";\n'
        '    if (isPlainHostName(host) || shExpMatch(host, "127.*") || host === "localhost") {\n'
        '        return "DIRECT";\n'
        "    }\n"
        f"{checks}\n"
        '    return "DIRECT";\n'
        "}\n"
    )


def _parse_retry_after(val: str | None) -> float | None:
    if not val:
        return None
    s = val.strip()
    if s.isdigit():
        return max(0.0, float(s))
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _has_captcha_marker(body: bytes) -> bool:
    if not body:
        return False
    head = body[:16384].lower()
    return any(marker in head for marker in CAPTCHA_MARKERS)


def _read_stream_capped(resp: Any, max_bytes: int) -> bytes:
    """Read response chunks incrementally and enforce a strict byte cap before caching."""
    headers = getattr(resp, "headers", None) or {}
    cl = headers.get("Content-Length") or headers.get("content-length")
    if cl is not None and str(cl).strip().isdigit() and int(str(cl).strip()) > max_bytes:
        raise ValueError(f"Response Content-Length ({cl}) exceeded {max_bytes} byte safety cap")

    iter_fn = getattr(resp, "iter_content", None)
    if callable(iter_fn):
        buf = bytearray()
        for chunk in iter_fn(chunk_size=65536):
            if not chunk:
                continue
            if len(buf) + len(chunk) > max_bytes:
                raise ValueError(f"Response exceeded {max_bytes} byte safety cap")
            buf.extend(chunk)
        return bytes(buf)

    # Compatibility fallback for mock objects without iter_content()
    body = bytes(getattr(resp, "content", b""))
    if len(body) > max_bytes:
        raise ValueError(f"Response exceeded {max_bytes} byte safety cap")
    return body


class CachedArchiveFetcher:
    """SQLite-backed HTTP fetcher with automatic DIRECT vs PROXY routing.

    Fixes:
      - Proper SQLite WAL transaction commit + connection closing on Windows 11.
      - Preserves Chrome TLS/JA3/User-Agent parity when impersonating via curl_cffi
        (only sends polite bot User-Agent to Wikimedia hosts without impersonation).
      - Streams responses with a strict 10 MiB byte cap to prevent OOM on large files.
      - Retries transient 429/502/503/504 with Retry-After + jitter; stops immediately
        on HTTP 403 or CAPTCHA interstitials.
    """

    def __init__(
        self,
        cache_db: Path,
        proxy_url: str | None = None,
        timeout_s: float = 20.0,
        impersonate: str = "chrome",
        use_curl_cffi: bool = True,
        max_retries: int = 2,
        base_delay_s: float = 1.0,
    ) -> None:
        self.cache_db = cache_db
        self.proxy_url = (proxy_url or os.environ.get("ARCHIVE_PROXY_URL") or "").strip() or None
        self.timeout_s = float(timeout_s)
        self.impersonate = impersonate
        self.use_curl_cffi = bool(use_curl_cffi)
        self.max_retries = max(0, int(max_retries))
        self.base_delay_s = max(0.0, float(base_delay_s))
        self.cache_db.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.cache_db), timeout=5.0)
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS http_cache (
                        url_hash TEXT PRIMARY KEY,
                        url TEXT NOT NULL,
                        status INTEGER NOT NULL,
                        content_type TEXT,
                        body BLOB NOT NULL,
                        fetched_at INTEGER NOT NULL
                    )
                    """
                )

    @staticmethod
    def _url_hash(url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()

    def get_cached(self, url: str, max_age_s: int = 86400 * 30) -> dict[str, Any] | None:
        uh = self._url_hash(url)
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT url, status, content_type, body, fetched_at FROM http_cache WHERE url_hash = ?",
                (uh,),
            ).fetchone()
        if not row:
            return None
        fetched_at = int(row[4])
        if (time.time() - fetched_at) > max_age_s:
            return None
        return {
            "url": row[0],
            "status": int(row[1]),
            "content_type": row[2] or "",
            "body": bytes(row[3]),
            "fetched_at": fetched_at,
            "from_cache": True,
            "route": classify_url_route(url),
        }

    def put_cached(self, url: str, status: int, content_type: str, body: bytes) -> None:
        uh = self._url_hash(url)
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO http_cache (url_hash, url, status, content_type, body, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (uh, url, int(status), content_type, sqlite3.Binary(body), int(time.time())),
                )

    def _fetch_curl_cffi(self, url: str, route: str) -> tuple[int, str, bytes]:
        wikimedia = is_wikimedia_host(url)
        proxies = (
            {"http": self.proxy_url, "https": self.proxy_url}
            if route == "PROXY" and self.proxy_url
            else {"http": None, "https": None}
        )
        req_kwargs: dict[str, Any] = {
            "proxies": proxies,
            "timeout": self.timeout_s,
            "stream": True,
        }
        if wikimedia:
            req_kwargs["headers"] = {"User-Agent": POLITE_USER_AGENT}
        else:
            # Preserve Chrome TLS/JA3 + default User-Agent parity (do not override UA)
            req_kwargs["impersonate"] = self.impersonate

        for attempt in range(self.max_retries + 1):
            resp = curl_requests.get(url, **req_kwargs)
            try:
                status = int(getattr(resp, "status_code", 200))
                if status in HARD_STOP_STATUSES:
                    raise PermissionError(f"HTTP {status} hard-stop for {url}")
                if status in RETRYABLE_STATUSES:
                    if attempt >= self.max_retries:
                        resp.raise_for_status()
                    ra = _parse_retry_after((getattr(resp, "headers", None) or {}).get("Retry-After"))
                    delay = ra if ra is not None else min(30.0, self.base_delay_s * (2 ** attempt))
                    time.sleep(delay * random.uniform(0.8, 1.2))
                    continue
                resp.raise_for_status()
                ctype = str((getattr(resp, "headers", None) or {}).get("Content-Type", "application/octet-stream"))
                body = _read_stream_capped(resp, MAX_CACHE_RESPONSE_BYTES)
                if _has_captcha_marker(body):
                    raise PermissionError(f"CAPTCHA challenge detected for {url}")
                return status, ctype, body
            finally:
                close_fn = getattr(resp, "close", None)
                if callable(close_fn):
                    close_fn()

        raise RuntimeError(f"Exhausted retries for {url}")

    def fetch(self, url: str, *, force_refresh: bool = False, max_age_s: int = 86400 * 30) -> dict[str, Any]:
        scheme = urllib.parse.urlparse(url).scheme.lower()
        if scheme not in ("http", "https"):
            raise ValueError(f"Unsupported URL scheme {scheme!r}: only http/https allowed")
        if not force_refresh:
            hit = self.get_cached(url, max_age_s=max_age_s)
            if hit is not None:
                return hit

        route = classify_url_route(url)
        if self.use_curl_cffi and HAS_CURL_CFFI and curl_requests is not None:
            status, ctype, body = self._fetch_curl_cffi(url, route)
            self.put_cached(url, status, ctype, body)
            return {
                "url": url,
                "status": status,
                "content_type": ctype,
                "body": body,
                "fetched_at": int(time.time()),
                "from_cache": False,
                "route": route,
                "transport": "curl_cffi",
            }

        headers_dict = {
            "User-Agent": POLITE_USER_AGENT,
            "Accept-Encoding": "identity",
        }
        handlers: list[urllib.request.BaseHandler] = []
        if route == "PROXY" and self.proxy_url:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy_url, "https": self.proxy_url}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))

        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, headers=headers_dict)
        with opener.open(req, timeout=self.timeout_s) as resp:
            status = getattr(resp, "status", 200)
            if int(status) in HARD_STOP_STATUSES:
                raise PermissionError(f"HTTP {status} hard-stop for {url}")
            ctype = resp.headers.get("Content-Type", "application/octet-stream")
            body = resp.read(MAX_CACHE_RESPONSE_BYTES + 1)
            if len(body) > MAX_CACHE_RESPONSE_BYTES:
                raise ValueError(f"Response exceeded {MAX_CACHE_RESPONSE_BYTES} byte safety cap")
            if _has_captcha_marker(body):
                raise PermissionError(f"CAPTCHA challenge detected for {url}")
            self.put_cached(url, status, ctype, body)
            return {
                "url": url,
                "status": status,
                "content_type": ctype,
                "body": body,
                "fetched_at": int(time.time()),
                "from_cache": False,
                "route": route,
                "transport": "urllib",
            }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Split-tunnel archive proxy router & offline cache.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_cls = sub.add_parser("classify", help="Classify URL as DIRECT or PROXY")
    p_cls.add_argument("url")

    p_pac = sub.add_parser("generate-pac", help="Generate split-tunnel .pac file for Windows/browser")
    p_pac.add_argument("--proxy", default="SOCKS5 127.0.0.1:40000; SOCKS5 127.0.0.1:1080; DIRECT")
    p_pac.add_argument("--output", type=Path, required=True)

    p_fetch = sub.add_parser("fetch", help="Fetch URL through smart router with SQLite offline cache")
    p_fetch.add_argument("url")
    p_fetch.add_argument("--cache-db", type=Path, default=Path("temp/archive_http_cache.sqlite"))
    p_fetch.add_argument("--proxy-url", default=None)
    p_fetch.add_argument("--force", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "classify":
        print(json.dumps({"url": args.url, "route": classify_url_route(args.url)}, ensure_ascii=False))
        return 0
    if args.cmd == "generate-pac":
        pac = generate_pac_script(args.proxy)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(pac, encoding="utf-8", newline="\n")
        print(json.dumps({"ok": True, "output": str(args.output), "proxy_domains": len(PROXY_ARCHIVE_DOMAINS)}))
        return 0
    if args.cmd == "fetch":
        fetcher = CachedArchiveFetcher(args.cache_db, proxy_url=args.proxy_url)
        res = fetcher.fetch(args.url, force_refresh=args.force)
        print(
            json.dumps(
                {
                    "url": res["url"],
                    "status": res["status"],
                    "route": res["route"],
                    "from_cache": res["from_cache"],
                    "transport": res.get("transport", "cache"),
                    "bytes": len(res["body"]),
                },
                ensure_ascii=False,
            )
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
