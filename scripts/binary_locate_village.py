#!/usr/bin/env python3
"""Binary-search village locator for large alphabetical archival PDFs (1,000-2,500+ pages).

Sprint 2 upgrades:
- Persistent atomic `book_toc_cache.json` (`tmp` + `os.replace`) so previously probed
  pages in a 1,000+ page metric book are reused at $0 / 0 vision calls.
- Pre-1918 Cyrillic collation normalization (ѣ->е, ѳ->ф, ѵ->и, і/ї->и, є->е, ґ->г,
  ё->е, strip trailing ъ/ь).
- Out-of-order archival binding inversion detection: detects when `p1 < p2` has
  `key(p1) > key(p2)` and records `inversions_detected` rather than silently
  discarding a misbound parish section.
- Tightened top-22% header crop default (`top_ratio=0.22`) to cut image tokens.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = os.environ.get("LINEAGE_USER_AGENT", "LineageKit/1.0 (+https://github.com/Basiliksys/lineage-kit)")
UK_ALPHABET = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя"
RU_ALPHABET = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"

PRE1918_TRANS = str.maketrans(
    {
        "і": "и",
        "ї": "и",
        "є": "е",
        "ґ": "г",
        "ё": "е",
        "ѣ": "е",
        "ѳ": "ф",
        "ѵ": "и",
    }
)


def cyrillic_sort_key(text: str) -> tuple[int, ...]:
    """Map Cyrillic village name to an Imperial Russian/pre-1918 archival collation key."""
    low = text.casefold().translate(PRE1918_TRANS)
    low = re.sub(r"[ъь]\b", "", low)
    cleaned = "".join(ch for ch in low if ch.isalpha())
    order = {ch: idx for idx, ch in enumerate(RU_ALPHABET)}
    return tuple(order.get(ch, 99) for ch in cleaned[:12])


def load_toc_cache(cache_path: Path) -> dict[str, dict[str, Any]]:
    if not cache_path.is_file():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_toc_cache_atomic(cache_path: Path, data: dict[str, dict[str, Any]]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{cache_path.name}.", suffix=".tmp", dir=str(cache_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, cache_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def crop_header_bytes(img_bytes: bytes, top_ratio: float = 0.28) -> bytes:
    """Crop the top header strip (default 22%) of a scan to minimize image tokens."""
    try:
        from PIL import Image  # type: ignore

        with Image.open(io.BytesIO(img_bytes)) as im:
            w, h = im.size
            crop_h = max(64, int(h * top_ratio))
            cropped = im.crop((0, 0, w, crop_h)).convert("RGB")
            buf = io.BytesIO()
            cropped.save(buf, format="JPEG", quality=82)
            return buf.getvalue()
    except ImportError:
        return img_bytes


def fetch_page_bytes(
    page_no: int,
    pdf_path: Path | None,
    wikimedia_file: str | None,
    thumb_width: int = 500,
    timeout: int = 30,
) -> bytes:
    """Load a single page as JPEG bytes either from local PDF (pypdfium2) or Wikimedia thumb."""
    if pdf_path:
        import pypdfium2 as pdfium  # type: ignore

        doc = pdfium.PdfDocument(str(pdf_path))
        if page_no < 1 or page_no > len(doc):
            raise IndexError(f"Page {page_no} out of range 1..{len(doc)}")
        page = doc[page_no - 1]
        pil_img = page.render(scale=1.2).to_pil().convert("RGB")
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=82)
        return buf.getvalue()

    if not wikimedia_file:
        raise ValueError("Provide either --pdf or --wikimedia-file")

    fname = wikimedia_file.removeprefix("File:").removeprefix("Файл:").strip().replace(" ", "_")
    digest = hashlib.md5(fname.encode("utf-8")).hexdigest()
    quoted = urllib.parse.quote(fname)
    url = (
        f"https://upload.wikimedia.org/wikipedia/commons/thumb/"
        f"{digest[0]}/{digest[:2]}/{quoted}/page{page_no}-{thumb_width}px-{quoted}.jpg"
    )
    _validate_http_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    max_img_bytes = 25 * 1024 * 1024
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        blob = resp.read(max_img_bytes + 1)
    if len(blob) > max_img_bytes:
        raise ValueError(f"Wikimedia response too large for page {page_no}")
    if not blob.startswith(b"\xff\xd8\xff"):
        raise ValueError(f"Non-JPEG response from Wikimedia for page {page_no}")
    return blob


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme: {url!r}")
    return url


def read_header_omniroute(
    header_jpeg: bytes,
    base_url: str,
    model: str,
    target_village: str,
) -> dict[str, Any]:
    """Query local OmniRoute OpenAI-compatible vision endpoint ($0)."""
    b64 = base64.b64encode(header_jpeg).decode("ascii")
    prompt = (
        f"Read ONLY the village/parish name from this archival scan header "
        f"(searching for '{target_village}'). Return JSON: "
        '{"village": string|null, "is_target": boolean, "confidence": "high"|"medium"|"low"}'
    )
    payload = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }
        ],
    }
    target_url = _validate_http_url(f"{base_url.rstrip('/')}/v1/chat/completions")
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("OMNIROUTE_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        target_url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))
    choices = data.get("choices") or []
    content = str((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end == -1:
        return {"village": None, "is_target": False}
    try:
        parsed = json.loads(content[start : end + 1])
        return parsed if isinstance(parsed, dict) else {"village": None, "is_target": False}
    except json.JSONDecodeError:
        return {"village": None, "is_target": False}


def read_header_gemini(header_jpeg: bytes, model: str, target_village: str) -> dict[str, Any]:
    """Query Gemini API with media_resolution=low (280 tokens/image)."""
    from google import genai  # type: ignore
    from google.genai import types  # type: ignore

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = (
        f"Read ONLY the village/parish name from this archival scan header "
        f"(searching for '{target_village}'). Return strict JSON: "
        '{"village": string|null, "is_target": boolean, "confidence": "high"|"medium"|"low"}'
    )
    cfg: dict[str, Any] = {"response_mime_type": "application/json", "temperature": 0.0}
    if hasattr(types, "MediaResolution"):
        cfg["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_LOW
    resp = client.models.generate_content(
        model=model,
        contents=[types.Part.from_bytes(data=header_jpeg, mime_type="image/jpeg"), prompt],
        config=types.GenerateContentConfig(**cfg),
    )
    return json.loads((resp.text or "{}").strip())


def detect_toc_inversions(known_pages: dict[int, str]) -> list[dict[str, Any]]:
    """Detect out-of-order alphabetical binding inversions across observed (page -> village)."""
    ordered = sorted((p, v) for p, v in known_pages.items() if v)
    inversions: list[dict[str, Any]] = []
    for i in range(1, len(ordered)):
        p_prev, v_prev = ordered[i - 1]
        p_cur, v_cur = ordered[i]
        if cyrillic_sort_key(v_prev) > cyrillic_sort_key(v_cur):
            inversions.append({"prev_page": p_prev, "prev_village": v_prev, "cur_page": p_cur, "cur_village": v_cur})
    return inversions



def split_monotonic_segments(known_pages: dict[int, str]) -> list[list[tuple[int, str]]]:
    """Split known TOC anchors into piecewise-monotonic alphabetical segments (handles binding inversions)."""
    ordered = sorted(known_pages.items())
    if not ordered:
        return []
    segments: list[list[tuple[int, str]]] = [[ordered[0]]]
    for page, name in ordered[1:]:
        prev_page, prev_name = segments[-1][-1]
        if cyrillic_sort_key(name) < cyrillic_sort_key(prev_name):
            segments.append([(page, name)])
        else:
            segments[-1].append((page, name))
    return segments


def interpolate_next_page(
    lo: int,
    hi: int,
    lo_key: tuple[int, ...] | None,
    hi_key: tuple[int, ...] | None,
    target_key: tuple[int, ...],
    stall_count: int = 0,
) -> int:
    """Clamped CDF interpolation (t in [0.15, 0.85]) with automatic midpoint fallback after 2 stalls."""
    mid = (lo + hi) // 2
    if stall_count >= 2 or not lo_key or not hi_key or hi <= lo + 2:
        return mid
    a = float(lo_key[0])
    b = float(hi_key[0])
    t_val = float(target_key[0]) if target_key else a
    if b <= a:
        return mid
    frac = (t_val - a) / (b - a)
    frac = max(0.15, min(0.85, frac))
    guess = int(round(lo + frac * (hi - lo)))
    return max(lo + 1, min(hi - 1, guess))


def binary_search_village(
    target_village: str,
    first_page: int,
    last_page: int,
    probe_fn: Any,
    max_probes: int = 16,
    toc_cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run anchor-bounded binary search over [first_page, last_page] with optional TOC cache & inversion detection."""
    target_key = cyrillic_sort_key(target_village)
    lo, hi = first_page, last_page
    history: list[dict[str, Any]] = []
    found_pages: list[int] = []
    known_pages: dict[int, str] = {}
    cache_hits = 0

    # Tighten initial [lo, hi] using any already-cached TOC anchors for this book
    if toc_cache:
        for p_str, v_name in toc_cache.items():
            try:
                p_int = int(p_str)
            except (TypeError, ValueError):
                continue
            if not v_name or not (first_page <= p_int <= last_page):
                continue
            known_pages[p_int] = str(v_name)
            k = cyrillic_sort_key(str(v_name))
            if k == target_key:
                found_pages.append(p_int)
            elif k < target_key and p_int >= lo:
                lo = p_int + 1
            elif k > target_key and p_int <= hi:
                hi = p_int - 1

    # Guard against inverted TOC cache anchors collapsing [lo, hi]
    if lo > hi and not found_pages:
        lo, hi = first_page, last_page

    def _cached_probe(page_no: int) -> dict[str, Any]:
        nonlocal cache_hits
        key_s = str(page_no)
        if toc_cache is not None and key_s in toc_cache and toc_cache[key_s]:
            cache_hits += 1
            v = str(toc_cache[key_s])
            return {"village": v, "is_target": cyrillic_sort_key(v) == target_key, "confidence": "cached"}
        res = probe_fn(page_no)
        v = str(res.get("village") or "").strip()
        if toc_cache is not None and v:
            toc_cache[key_s] = v
        return res

    while not found_pages and lo <= hi and len(history) < max_probes:
        mid = (lo + hi) // 2
        res = _cached_probe(mid)
        village = str(res.get("village") or "").strip()
        is_target = bool(res.get("is_target"))
        history.append({"page": mid, "village": village or None, "is_target": is_target, "confidence": res.get("confidence")})
        if village:
            known_pages[mid] = village

        if is_target:
            found_pages.append(mid)
            break

        if not village:
            mid_alt = min(hi, mid + 2)
            if mid_alt == mid:
                break
            res = _cached_probe(mid_alt)
            village = str(res.get("village") or "").strip()
            history.append({"page": mid_alt, "village": village or None, "is_target": bool(res.get("is_target")), "nudge": True})
            if village:
                known_pages[mid_alt] = village
            if res.get("is_target"):
                found_pages.append(mid_alt)
                break
            if not village:
                lo = mid_alt + 1
                continue
            mid = mid_alt

        cur_key = cyrillic_sort_key(village)
        if cur_key < target_key:
            lo = mid + 1
        elif cur_key > target_key:
            hi = mid - 1
        else:
            found_pages.append(mid)
            break

    return {
        "target_village": target_village,
        "found_pages": sorted(set(found_pages)),
        "bracket": [lo, hi],
        "probes_used": len(history),
        "cache_hits": cache_hits,
        "inversions_detected": detect_toc_inversions(known_pages),
        "history": history,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--pdf", type=Path, help="Local archival PDF path")
    src.add_argument("--wikimedia-file", help="Wikimedia Commons PDF filename")
    p.add_argument("--village", required=True, help="Target village name in Cyrillic (e.g. 'Миргород')")
    p.add_argument("--first", type=int, default=1)
    p.add_argument("--last", type=int, required=True)
    p.add_argument("--backend", choices=("omniroute", "gemini"), default="omniroute")
    p.add_argument("--omniroute-url", default="http://127.0.0.1:20128")
    p.add_argument("--model", default="command-a-vision")
    p.add_argument("--max-probes", type=int, default=16)
    p.add_argument("--toc-cache", type=Path, default=Path("data/cache/book_toc_cache.json"), help="Persistent atomic TOC cache JSON")
    p.add_argument("--out", type=Path, help="Optional JSON output path")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    book_id = str(args.pdf.name if args.pdf else args.wikimedia_file)
    all_caches = load_toc_cache(args.toc_cache)
    book_cache = all_caches.setdefault(book_id, {})

    def probe(page_no: int) -> dict[str, Any]:
        raw = fetch_page_bytes(page_no, args.pdf, args.wikimedia_file)
        header = crop_header_bytes(raw, top_ratio=0.22)
        if args.backend == "omniroute":
            return read_header_omniroute(header, args.omniroute_url, args.model, args.village)
        return read_header_gemini(header, args.model, args.village)

    report = binary_search_village(
        args.village, args.first, args.last, probe,
        max_probes=args.max_probes, toc_cache=book_cache,
    )
    save_toc_cache_atomic(args.toc_cache, all_caches)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
