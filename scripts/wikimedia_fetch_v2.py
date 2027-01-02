#!/usr/bin/env python3
"""Upgraded Wikimedia Commons archival fetcher (v2.1) with hybrid --mode auto|pdf|thumb.

Sprint 2 upgrades (2025-2026 Wikimedia API policy compliance):
  - Compliant descriptive User-Agent (`LineageKit/1.0 (+https://github.com/Basiliksys/lineage-kit)`)
    raising anonymous rate limit from 10 to 200 req/min.
  - Action API 50-title batching (`prop=imageinfo&iiprop=url|sha1|size&maxlag=5`)
    and local SHA-1 cache deduplication (`verify_file_sha1`).
  - Strictly caps concurrent media downloads at <=2 workers and honors Retry-After.
"""

from __future__ import annotations

import argparse
import concurrent.futures
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import random
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = os.environ.get("LINEAGE_USER_AGENT", "LineageKit/1.0 (+https://github.com/Basiliksys/lineage-kit)")
COMMONS_API_URL = "https://commons.wikimedia.org/w/api.php"
STANDARD_THUMB_WIDTHS = (250, 330, 500, 960, 1280, 1920, 3840)
AUTO_PDF_PAGE_THRESHOLD = 30
ACTION_API_BATCH_LIMIT = 50
MAX_MEDIA_WORKERS = 2
MAX_DOWNLOAD_BYTES = 250 * 1024 * 1024


def snap_standard_width(width: int) -> int:
    """Snap arbitrary thumbnail width up to the nearest Wikimedia $wgThumbnailSteps value."""
    for step in STANDARD_THUMB_WIDTHS:
        if width <= step:
            return step
    return STANDARD_THUMB_WIDTHS[-1]


def normalize_commons_filename(raw: str) -> str:
    return raw.removeprefix("File:").removeprefix("Файл:").strip().replace(" ", "_")


def original_pdf_url(fname: str) -> str:
    digest = hashlib.md5(fname.encode("utf-8")).hexdigest()
    quoted = urllib.parse.quote(fname)
    return f"https://upload.wikimedia.org/wikipedia/commons/{digest[0]}/{digest[:2]}/{quoted}"


def thumb_url(fname: str, page: int, width: int) -> str:
    digest = hashlib.md5(fname.encode("utf-8")).hexdigest()
    quoted = urllib.parse.quote(fname)
    w = snap_standard_width(width)
    return (
        f"https://upload.wikimedia.org/wikipedia/commons/thumb/"
        f"{digest[0]}/{digest[:2]}/{quoted}/page{page}-{w}px-{quoted}.jpg"
    )


def build_imageinfo_batch_urls(titles: list[str], batch_size: int = ACTION_API_BATCH_LIMIT, maxlag: int = 5) -> list[str]:
    """Chunk Commons File: titles into Action API batch URLs (<=50 titles/req, maxlag=5)."""
    chunk_sz = max(1, min(ACTION_API_BATCH_LIMIT, int(batch_size)))
    norm_titles = [
        t if t.startswith(("File:", "Файл:")) else f"File:{normalize_commons_filename(t)}"
        for t in titles
        if t and t.strip()
    ]
    urls: list[str] = []
    for i in range(0, len(norm_titles), chunk_sz):
        batch = norm_titles[i : i + chunk_sz]
        qs = urllib.parse.urlencode(
            {
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "prop": "imageinfo",
                "iiprop": "url|sha1|size",
                "maxlag": str(maxlag),
                "titles": "|".join(batch),
            }
        )
        urls.append(f"{COMMONS_API_URL}?{qs}")
    return urls



def check_maxlag_response(payload: dict[str, Any], headers: Any = None) -> float | None:
    """Detect MediaWiki HTTP 200 JSON `maxlag` error and return safe retry delay (>= 5.0s)."""
    if not isinstance(payload, dict):
        return None
    err = payload.get("error")
    if isinstance(err, dict) and err.get("code") == "maxlag":
        delay = parse_retry_after(headers, default_sec=5.0) if headers is not None else 5.0
        return max(5.0, float(delay))
    return None


def extract_imageinfo_pagecount(page_obj: dict[str, Any]) -> int | None:
    """Extract PDF/DjVu page count from MediaWiki `prop=imageinfo` page dict.

    Guards against missing files and falls back to `metadata` (`pagecount` / `pdf_pagecount`).
    """
    if not isinstance(page_obj, dict) or "missing" in page_obj:
        return None
    infos = page_obj.get("imageinfo") or []
    if not infos or not isinstance(infos[0], dict):
        return None
    info = infos[0]
    if info.get("pagecount") is not None:
        try:
            return int(info["pagecount"])
        except (TypeError, ValueError):
            pass
    for item in info.get("metadata") or []:
        if isinstance(item, dict) and item.get("name") in ("pagecount", "pdf_pagecount"):
            try:
                return int(item.get("value"))
            except (TypeError, ValueError):
                pass
    return None


def verify_file_sha1(path: Path, expected_sha1: str) -> bool:
    """Return True if local file exists and its SHA-1 matches Wikimedia imageinfo sha1."""
    if not path.is_file() or not expected_sha1:
        return False
    h = hashlib.sha1()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected_sha1.strip().lower()


def verify_file_sha256(path: Path, expected_sha256: str) -> bool:
    """Return True if local file exists and its SHA-256 matches expected_sha256."""
    if not path.is_file() or not expected_sha256:
        return False
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected_sha256.strip().lower()


def compute_backoff(attempt: int, base: float = 1.0, cap: float = 60.0, retry_after: float | None = None) -> float:
    """Full Jitter exponential backoff (AWS pattern), honoring explicit Retry-After when present."""
    if retry_after is not None and retry_after > 0:
        return min(cap, max(0.5, float(retry_after)))
    upper = min(cap, base * (2 ** max(0, int(attempt))))
    return random.uniform(0.0, upper)


def atomic_write_bytes(path: Path, data: bytes, retries: int = 8) -> None:
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ValueError(f"Payload exceeds MAX_DOWNLOAD_BYTES ({len(data)} > {MAX_DOWNLOAD_BYTES})")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        delay = 0.02
        for attempt in range(retries):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == retries - 1:
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 0.5)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


_WIN_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def _ensure_http_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme: {url!r}")
    return url


def sanitize_local_filename(name: str, max_len: int = 120) -> str:
    raw_s = (name or "").strip()
    if any(seg == ".." for seg in raw_s.replace("\\", "/").split("/")):
        raise ValueError(f"Path traversal rejected in filename: {name!r}")
    base = raw_s.replace("\\", "/").split("/")[-1]
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(" ._")
    if not base or base in (".", ".."):
        raise ValueError(f"Invalid filename after sanitization: {name!r}")
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    if stem.upper() in _WIN_RESERVED:
        stem = f"_{stem}"
    max_stem = max(16, max_len - (len(ext) + (1 if dot else 0)))
    return f"{stem[:max_stem]}{dot}{ext}"


def validate_media_bytes(blob: bytes, content_type: str = "") -> bool:
    ctype = (content_type or "").lower()
    if "html" in ctype or "text/" in ctype:
        return False
    is_jpeg = len(blob) > 2048 and blob.startswith(b"\xff\xd8\xff")
    is_png = len(blob) > 2048 and blob.startswith(b"\x89PNG\r\n\x1a\n")
    is_pdf = len(blob) > 1024 and blob.startswith(b"%PDF-")
    return is_jpeg or is_png or is_pdf


def validate_jpeg(blob: bytes, content_type: str = "") -> bool:
    """Reject HTML error pages disguised as .jpg/.png responses."""
    ctype = (content_type or "").lower()
    if "html" in ctype or "text/" in ctype:
        return False
    return len(blob) > 2048 and (blob.startswith(b"\xff\xd8\xff") or blob.startswith(b"\x89PNG\r\n\x1a\n"))


def parse_retry_after(headers: Any, default_sec: float) -> float:
    """Parse RFC 9110 Retry-After header (integer delay-seconds OR HTTP-date)."""
    raw = headers.get("Retry-After") if headers else None
    if not raw:
        return default_sec
    raw_str = str(raw).strip()
    try:
        return max(1.0, min(120.0, float(raw_str)))
    except ValueError:
        pass
    try:
        target_dt = parsedate_to_datetime(raw_str)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=timezone.utc)
        delta = (target_dt - datetime.now(timezone.utc)).total_seconds()
        return max(1.0, min(120.0, delta))
    except (TypeError, ValueError):
        return default_sec


def download_pdf_resumable(
    url: str,
    dest_pdf: Path,
    timeout: int = 60,
    chunk_size: int = 1024 * 1024,
    expected_sha1: str | None = None,
) -> Path:
    """Download original Wikimedia PDF with HTTP Range resume & optional SHA-1 dedup."""
    dest_pdf.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_pdf.with_suffix(dest_pdf.suffix + ".part")
    if expected_sha1 and verify_file_sha1(dest_pdf, expected_sha1):
        print(f"[CACHE SHA1 OK] Using local PDF: {dest_pdf}")
        return dest_pdf
    if not expected_sha1 and dest_pdf.is_file() and dest_pdf.stat().st_size > 10_000:
        print(f"[CACHE] Using local PDF: {dest_pdf} ({dest_pdf.stat().st_size / (1024*1024):.1f} MB)")
        return dest_pdf

    existing = part_path.stat().st_size if part_path.is_file() else 0
    headers = {"User-Agent": USER_AGENT}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    _ensure_http_url(url)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "") if resp.headers else ""
        if "html" in ctype.lower():
            raise ValueError(f"Unexpected HTML Content-Type for PDF download: {ctype!r}")
        is_resume = resp.status == 206 and existing > 0
        mode = "ab" if is_resume else "wb"
        total = existing if is_resume else 0
        with part_path.open(mode) as fh:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise ValueError(f"PDF exceeded MAX_DOWNLOAD_BYTES ({MAX_DOWNLOAD_BYTES})")
                fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
    with part_path.open("rb") as chk:
        head = chk.read(8)
    if not head.startswith(b"%PDF-"):
        part_path.unlink(missing_ok=True)
        raise ValueError("Downloaded payload is not a valid %PDF- document")
    os.replace(part_path, dest_pdf)
    print(f"[PDF OK] Saved {dest_pdf} ({dest_pdf.stat().st_size / (1024*1024):.1f} MB)")
    return dest_pdf


def render_pages_from_pdf(
    pdf_path: Path,
    pages: list[int],
    out_dir: Path,
    target_width: int = 1280,
    jpeg_quality: int = 88,
) -> int:
    """Render selected 1-based pages from local PDF via pypdfium2 (10-40 pages/sec)."""
    import io
    import pypdfium2 as pdfium  # type: ignore

    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument(str(pdf_path))
    total = len(doc)
    rendered = skipped = 0
    t0 = time.perf_counter()

    for p in pages:
        if p < 1 or p > total:
            print(f"[WARN] Page {p} out of bounds (1..{total})", file=sys.stderr)
            continue
        dest = out_dir / f"page_{p:04d}.jpg"
        if dest.is_file() and dest.stat().st_size > 10_240:
            skipped += 1
            continue
        page = doc[p - 1]
        pw, _ph = page.get_size()
        scale = max(1.0, float(target_width) / max(1.0, float(pw)))
        pil_img = page.render(scale=scale).to_pil().convert("RGB")
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=jpeg_quality)
        atomic_write_bytes(dest, buf.getvalue())
        rendered += 1

    dt = time.perf_counter() - t0
    print(f"[RENDER DONE] rendered={rendered}, skipped={skipped} in {dt:.2f}s ({rendered / max(0.01, dt):.1f} pages/s)")
    return 0


_RATE_LOCK_PATH = Path(__file__).resolve().parent.parent / "data" / "cache" / ".wikimedia_rate.lock"


def _cross_process_throttle(min_interval_s: float) -> None:
    """Coordinate minimum delay across parallel chats/processes via a lightweight timestamp file."""
    interval = max(0.0, float(min_interval_s))
    if interval <= 0.0:
        return
    try:
        if not _RATE_LOCK_PATH.parent.is_dir():
            return
        now = time.time()
        last = 0.0
        if _RATE_LOCK_PATH.is_file():
            raw = _RATE_LOCK_PATH.read_text(encoding="utf-8", errors="replace").strip()
            if raw:
                last = float(raw)
        wait = interval - (now - last)
        if 0.0 < wait <= 30.0:
            time.sleep(wait)
        tmp = _RATE_LOCK_PATH.parent / f".wikimedia_rate.{os.getpid()}.tmp"
        tmp.write_text(f"{time.time():.3f}\n", encoding="utf-8")
        os.replace(tmp, _RATE_LOCK_PATH)
    except Exception:  # noqa: BLE001
        pass


def fetch_thumb_worker(
    fname: str,
    page: int,
    width: int,
    out_dir: Path,
    timeout: int,
    delay: float,
    session: Any | None = None,
) -> tuple[int, str]:
    dest = out_dir / f"page_{page:04d}.jpg"
    if dest.is_file() and dest.stat().st_size > 10_240:
        return page, "SKIP"

    url = thumb_url(fname, page, width)
    for attempt in range(1, 5):
        try:
            _cross_process_throttle(max(delay, 0.8))
            if session is not None:
                resp = session.get(url, timeout=timeout)
                if resp.status_code == 429:
                    wait = parse_retry_after(resp.headers, default_sec=10.0 * attempt)
                    print(f"[429] page_{page:04d} attempt={attempt}, sleeping {wait:.1f}s", flush=True)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                blob = resp.content
                ctype = resp.headers.get("Content-Type", "")
            else:
                _ensure_http_url(url)
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    ctype = resp.headers.get("Content-Type", "") if resp.headers else ""
                    blob = resp.read(MAX_DOWNLOAD_BYTES + 1)
                if len(blob) > MAX_DOWNLOAD_BYTES:
                    raise ValueError(f"Thumbnail exceeded MAX_DOWNLOAD_BYTES ({len(blob)} bytes)")

            if not validate_jpeg(blob, ctype):
                raise ValueError(f"Invalid JPEG/PNG payload ({len(blob)} bytes, type={ctype!r})")

            atomic_write_bytes(dest, blob)
            if delay > 0:
                time.sleep(delay)
            return page, f"OK ({len(blob)} B)"
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                wait = parse_retry_after(exc.headers, default_sec=10.0 * attempt)
                print(f"[429] page_{page:04d} attempt={attempt}, sleeping {wait:.1f}s", flush=True)
                time.sleep(wait)
            elif exc.code == 403:
                return page, f"HTTP 403 ({exc.reason})"
            else:
                time.sleep(3.0 * attempt)
        except Exception as exc:
            if attempt == 4:
                return page, f"FAIL ({exc})"
            time.sleep(3.0 * attempt)
    return page, "FAIL (max retries)"


def fetch_thumbs_parallel(
    fname: str,
    pages: list[int],
    out_dir: Path,
    width: int = 1280,
    delay: float = 1.2,
    timeout: int = 45,
    workers: int = MAX_MEDIA_WORKERS,
) -> int:
    """Download thumbnails using HTTP Keep-Alive (when requests installed) and <=2 workers."""
    out_dir.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(MAX_MEDIA_WORKERS, workers))
    session = None
    try:
        import requests  # type: ignore

        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
    except ImportError:
        session = None

    failed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(fetch_thumb_worker, fname, p, width, out_dir, timeout, delay, session) for p in pages]
        for fut in concurrent.futures.as_completed(futs):
            page, status = fut.result()
            print(f"[{status}] page_{page:04d}.jpg", flush=True)
            if status.startswith("FAIL") or status.startswith("HTTP 403"):
                failed += 1
    if session is not None:
        session.close()
    return 1 if failed else 0


def choose_mode(requested_mode: str, num_pages: int, threshold: int = AUTO_PDF_PAGE_THRESHOLD) -> str:
    if requested_mode in ("pdf", "thumb"):
        return requested_mode
    return "pdf" if num_pages >= threshold else "thumb"


def parse_pages(first: int | None, last: int | None, pages_csv: str | None) -> list[int]:
    if pages_csv:
        return sorted({n for tok in pages_csv.split(",") if tok.strip() for n in (range(int(tok.split("-")[0]), int(tok.split("-")[1]) + 1) if "-" in tok.strip() else [int(tok.strip())])})
    if first is not None and last is not None and 1 <= first <= last:
        return list(range(first, last + 1))
    raise ValueError("Specify --pages or valid --first/--last")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file", required=True, help="Wikimedia Commons PDF filename")
    p.add_argument("--out", type=Path, required=True, help="Output directory for rendered page JPEGs")
    p.add_argument("--first", type=int)
    p.add_argument("--last", type=int)
    p.add_argument("--pages", help="Comma-separated page numbers")
    p.add_argument("--mode", choices=("auto", "pdf", "thumb"), default="auto")
    p.add_argument("--pdf-cache-dir", type=Path, default=Path("data/cache/pdfs"))
    p.add_argument("--width", type=int, default=1280)
    p.add_argument("--delay", type=float, default=1.2)
    p.add_argument("--workers", type=int, default=MAX_MEDIA_WORKERS)
    p.add_argument("--timeout", type=int, default=45)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    fname = normalize_commons_filename(args.file)
    pages = parse_pages(args.first, args.last, args.pages)
    mode = choose_mode(args.mode, len(pages))
    print(f"[MODE] selected={mode} (pages={len(pages)}, requested={args.mode})")

    if mode == "pdf":
        safe_pdf_name = sanitize_local_filename(fname)
        pdf_path = download_pdf_resumable(original_pdf_url(fname), args.pdf_cache_dir / safe_pdf_name, timeout=args.timeout)
        return render_pages_from_pdf(pdf_path, pages, args.out, target_width=args.width)
    return fetch_thumbs_parallel(fname, pages, args.out, width=args.width, delay=args.delay, timeout=args.timeout, workers=args.workers)


if __name__ == "__main__":
    raise SystemExit(main())
