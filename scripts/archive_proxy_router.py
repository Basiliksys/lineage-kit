#!/usr/bin/env python3
"""
archive_proxy_router.py — Domain-aware Split-Tunnel Proxy Router, PAC Generator,
and Offline SQLite HTTP Cache for Archival Genealogy Research.

Routes open Ukrainian & international archives (FamilySearch, Arolsen, Wikimedia,
ДАВіО, ЦДІАК) directly at full local speed, while routing geo-blocked/ISP-blocked
archive domains selectively through a configured proxy (ARCHIVE_PROXY_URL) and
caching fetched responses locally in SQLite so slow endpoints are hit only once.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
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
    "archives.gov.ua",
    "davio.gov.ua",
    "cdiak.archives.gov.ua",
    "archium.archives.gov.ua",
    "genealogia.com.ua",
    "pra.in.ua",
    "ridni.org",
    "wikimedia.org",
    "wikipedia.org",
    "arolsen-archives.org",
    "dokst.de",
    "szukajwarchiwach.gov.pl",
    "openlist.wiki",
)

# Domains typically requiring selective split-tunnel routing from Ukraine
PROXIED_ARCHIVE_DOMAINS: tuple[str, ...] = (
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

# Fast non-VPN international alternatives mapped by research category
FAST_ALTERNATIVES: dict[str, list[dict[str, str]]] = {
    "ww2": [
        {"name": "Arolsen Archives", "url": "https://collections.arolsen-archives.org/", "note": "Остарбайтери, полонені, переміщені особи (без VPN)"},
        {"name": "Саксонські меморіали (DokSt)", "url": "https://www.dokst.de/", "note": "Радянські військовополонені у Німеччині (без VPN)"},
        {"name": "FamilySearch Historical Records", "url": "https://www.familysearch.org/", "note": "Індекси та оцифровані колекції (без VPN)"},
    ],
    "imperial_metrics": [
        {"name": "FamilySearch (Повнотекстовий пошук)", "url": "https://www.familysearch.org/", "note": "Мікрофільми РДІА, РДАДА, Київської та Подільської консисторій (без VPN)"},
        {"name": "ЦДІАК (Ф.224 / Ф.127)", "url": "https://cdiak.archives.gov.ua/", "note": "Правобережна Україна та Поділля (без VPN)"},
        {"name": "ДАВіО / ARCHIUM", "url": "https://davio.gov.ua/", "note": "Вінницька область / Подільська губ. (без VPN)"},
    ],
    "repressions": [
        {"name": "OpenList", "url": "https://openlist.wiki/", "note": "Відкрита база жертв політичних репресій (без VPN)"},
        {"name": "Національний банк репресованих", "url": "https://www.reabit.org.ua/", "note": "Українські архівно-слідчі справи (без VPN)"},
    ],
}

MAX_CACHE_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap


def classify_url_route(url: str) -> str:
    """Return 'PROXY' if URL belongs to a selectively-proxied archive domain, else 'DIRECT'."""
    parsed = urllib.parse.urlparse((url or "").strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return "DIRECT"
    for dom in PROXIED_ARCHIVE_DOMAINS:
        if host == dom or host.endswith("." + dom):
            return "PROXY"
    return "DIRECT"


def generate_pac_script(proxy_spec: str = "SOCKS5 127.0.0.1:1080; DIRECT") -> str:
    """Generate a standards-compliant browser PAC file for per-domain archive split-tunneling."""
    clean_proxy = proxy_spec.replace('"', "").replace("\n", "").replace("\r", "").strip()
    if not clean_proxy:
        clean_proxy = "SOCKS5 127.0.0.1:1080; DIRECT"
    domains_js = ",\n    ".join(f'"{d}"' for d in PROXIED_ARCHIVE_DOMAINS)
    return f"""// Lineage_Repo Split-Tunnel PAC (Proxy Auto-Config)
// Only blocked archive domains use the proxy; all other traffic goes DIRECT at full speed.
function FindProxyForURL(url, host) {{
  var h = (host || "").toLowerCase();
  var proxied = [
    {domains_js}
  ];
  for (var i = 0; i < proxied.length; i++) {{
    var d = proxied[i];
    if (h === d || dnsDomainIs(h, "." + d)) {{
      return "{clean_proxy}";
    }}
  }}
  return "DIRECT";
}}
"""


class CachedArchiveFetcher:
    """SQLite-backed offline-first HTTP cache with selective proxy routing."""

    def __init__(
        self,
        cache_db: Path,
        proxy_url: str | None = None,
        timeout_s: float = 20.0,
        impersonate: str = "chrome",
        use_curl_cffi: bool = True,
    ) -> None:
        self.cache_db = cache_db
        self.proxy_url = (proxy_url or os.environ.get("ARCHIVE_PROXY_URL") or "").strip() or None
        self.timeout_s = float(timeout_s)
        self.impersonate = impersonate
        self.use_curl_cffi = bool(use_curl_cffi)
        self.cache_db.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with contextlib.closing(sqlite3.connect(self.cache_db)) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS http_cache (
                    url_hash TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    status INTEGER NOT NULL,
                    content_type TEXT NOT NULL,
                    body BLOB NOT NULL,
                    fetched_at INTEGER NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def _url_hash(url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()

    def get_cached(self, url: str, max_age_s: int = 86400 * 30) -> dict[str, Any] | None:
        uh = self._url_hash(url)
        with contextlib.closing(sqlite3.connect(self.cache_db)) as conn:
            row = conn.execute(
                "SELECT url, status, content_type, body, fetched_at FROM http_cache WHERE url_hash = ?",
                (uh,),
            ).fetchone()
        if not row:
            return None
        age = int(time.time()) - int(row[4])
        if max_age_s >= 0 and age > max_age_s:
            return None
        return {
            "url": row[0],
            "status": row[1],
            "content_type": row[2],
            "body": row[3],
            "fetched_at": row[4],
            "from_cache": True,
        }

    def put_cached(self, url: str, status: int, content_type: str, body: bytes) -> None:
        uh = self._url_hash(url)
        with contextlib.closing(sqlite3.connect(self.cache_db)) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO http_cache (url_hash, url, status, content_type, body, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (uh, url, int(status), content_type, body, int(time.time())),
            )
            conn.commit()

    def fetch(self, url: str, max_age_s: int = 86400 * 30) -> dict[str, Any]:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")

        hit = self.get_cached(url, max_age_s=max_age_s)
        if hit is not None:
            return hit

        route = classify_url_route(url)
        headers_dict = {
            "User-Agent": "LineageRepo-ArchivalResearch/1.0 (Personal Genealogy)",
            "Accept-Encoding": "identity",
        }
        if self.use_curl_cffi and HAS_CURL_CFFI and curl_requests is not None:
            proxies = (
                {"http": self.proxy_url, "https": self.proxy_url}
                if route == "PROXY" and self.proxy_url
                else {"http": None, "https": None}
            )
            resp = curl_requests.get(
                url,
                impersonate=self.impersonate,
                proxies=proxies,
                timeout=self.timeout_s,
                headers=headers_dict,
            )
            resp.raise_for_status()
            status = int(resp.status_code)
            ctype = str(resp.headers.get("Content-Type", "application/octet-stream"))
            body = bytes(resp.content)
            if len(body) > MAX_CACHE_RESPONSE_BYTES:
                raise ValueError(f"Response exceeded {MAX_CACHE_RESPONSE_BYTES} byte safety cap")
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

        handlers: list[urllib.request.BaseHandler] = []
        if route == "PROXY" and self.proxy_url:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy_url, "https": self.proxy_url}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))

        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, headers=headers_dict)
        with opener.open(req, timeout=self.timeout_s) as resp:
            status = getattr(resp, "status", 200)
            ctype = resp.headers.get("Content-Type", "application/octet-stream")
            body = resp.read(MAX_CACHE_RESPONSE_BYTES + 1)
            if len(body) > MAX_CACHE_RESPONSE_BYTES:
                raise ValueError(f"Response exceeded {MAX_CACHE_RESPONSE_BYTES} byte safety cap")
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
    parser = argparse.ArgumentParser(description="Split-tunnel archive PAC generator & fast non-VPN mirror helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pac = sub.add_parser("generate-pac", help="Write browser split-tunnel PAC file")
    p_pac.add_argument("--proxy", default="SOCKS5 127.0.0.1:1080; DIRECT", help="Proxy directive (e.g. 'SOCKS5 127.0.0.1:1080; DIRECT' or 'PROXY 127.0.0.1:8080; DIRECT')")
    p_pac.add_argument("--out", type=Path, default=Path("archive_split_tunnel.pac"), help="Output .pac path")

    p_chk = sub.add_parser("check-route", help="Check whether a URL routes DIRECT or PROXY")
    p_chk.add_argument("url")

    p_alt = sub.add_parser("alternatives", help="List fast non-VPN archival alternatives")
    p_alt.add_argument("--category", choices=["all", "ww2", "imperial_metrics", "repressions"], default="all")

    args = parser.parse_args(argv)

    if args.cmd == "generate-pac":
        pac = generate_pac_script(args.proxy)
        args.out.write_text(pac, encoding="utf-8")
        print(f"OK | Wrote split-tunnel PAC ({len(PROXIED_ARCHIVE_DOMAINS)} archive domains) -> {args.out}")
        return 0

    if args.cmd == "check-route":
        print(json.dumps({"url": args.url, "route": classify_url_route(args.url)}, ensure_ascii=False))
        return 0

    if args.cmd == "alternatives":
        out = FAST_ALTERNATIVES if args.category == "all" else {args.category: FAST_ALTERNATIVES[args.category]}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
