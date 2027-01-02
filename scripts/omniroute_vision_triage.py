#!/usr/bin/env python3
"""Batch archival scan triage using local OmniRoute `free-vision` (stdlib only).

Reads OMNIROUTE_API_KEY from environment, OMNIROUTE_ENV_FILE, or ~/.omniroute/.env
without ever printing or logging secrets.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import contextlib
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = pathlib.Path("~/.omniroute/.env")
DEFAULT_CACHE_DB = REPO_ROOT / "data" / "cache" / "vision_triage_cache.sqlite"
DEFAULT_ENDPOINT = "http://127.0.0.1:20128/v1/chat/completions"
DEFAULT_OLLAMA_ENDPOINT = "http://127.0.0.1:11434/v1/chat/completions"
PREFERRED_VISION_MODEL = "gemini/gemini-3.5-flash-lite"
EXIT_BUSY_HANDOFF = 3
BUSY_HTTP_CODES = frozenset({429, 502, 503, 504})


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def load_api_key() -> str:
    key = os.environ.get("OMNIROUTE_API_KEY", "").strip()
    if key:
        return key
    env_override = os.environ.get("OMNIROUTE_ENV_FILE", "").strip()
    env_path = pathlib.Path(env_override).expanduser() if env_override else DEFAULT_ENV_PATH.expanduser()
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "OMNIROUTE_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""


def is_untrusted_model(model_name: str) -> bool:
    return "command-a-vision" in str(model_name or "").lower()


def parse_json_payload(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {"header": "", "hits": [], "raw_excerpt": cleaned[:300]}


def build_prompt(page_num: int, surnames: str, given_names: str = "") -> str:
    extra = ""
    if given_names.strip():
        extra = (
            f" Also note given names ({given_names.strip()}) ONLY if paired with one of the target "
            "surnames or an unreadable surname — ignore them with unrelated surnames."
        )
    return (
        f"Inspect this 18th/19th-century Cyrillic Orthodox confession list scan (page {page_num}). "
        f"Target SURNAMES ONLY (including archaic/variant spellings): {surnames}.{extra} "
        "Do NOT invent or guess entries that are not clearly written. "
        "Return STRICT JSON ONLY with keys: "
        '{"page": ' + str(page_num) + ', "header": "<village/church header if visible else empty>", '
        '"hits": [{"surname": "<matched surname>", "text": "<exact brief line with household, name, patronymic, age>"}]}. '
        "If no target surname appears, return an empty hits list."
    )


def build_headers_prompt(page_num: int) -> str:
    return (
        f"Inspect this 18th/19th-century Cyrillic archival metric book or confession list scan (page {page_num}). "
        "Do NOT transcribe individual entries. Extract ONLY the visible page metadata: "
        "village/parish name, year, archive folio/arkush number (top-right corner if visible), "
        "and section type (births, marriages, deaths, toc, or other). "
        "Return STRICT JSON ONLY with keys: "
        '{"page": ' + str(page_num) + ', "village": "<village name or empty>", '
        '"year": "<4-digit year or empty>", "folio": "<folio number or empty>", '
        '"section": "<births|marriages|deaths|toc|other>", '
        '"header": "<brief exact Cyrillic header if visible else empty>"}. '
        "Never guess what is unreadable."
    )


def is_ollama_endpoint(endpoint: str) -> bool:
    return "11434" in str(endpoint or "")


def parse_pages_arg(pages_arg: str) -> list[int]:
    result: list[int] = []
    for part in str(pages_arg or "").split(","):
        p = part.strip()
        if not p:
            continue
        result.append(int(p))
    return sorted(set(result))


class _StartIntervalLimiter:
    """Thread-safe start-interval rate limiter to prevent burst storms across workers."""

    def __init__(self, min_interval_s: float = 0.0) -> None:
        self._min_interval_s = max(0.0, float(min_interval_s))
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def acquire(self) -> None:
        if self._min_interval_s <= 0.0:
            return
        with self._lock:
            now = time.monotonic()
            wait = self._next_allowed - now
            if wait > 0.0:
                time.sleep(wait)
                now = time.monotonic()
            self._next_allowed = now + self._min_interval_s


def _cache_key(
    image_path: pathlib.Path,
    mode: str,
    surnames: str,
    given_names: str,
    model_hint: str,
    crop_top_ratio: float,
    max_side: int = 0,
) -> str:
    img_sha = hashlib.sha256(image_path.read_bytes()).hexdigest()
    material = f"{img_sha}|{mode}|{surnames.strip()}|{given_names.strip()}|{model_hint.strip()}|{crop_top_ratio:.3f}|{int(max_side)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _cache_get(cache_db: pathlib.Path | None, key: str) -> dict | None:
    if cache_db is None or not cache_db.is_file():
        return None
    try:
        with contextlib.closing(sqlite3.connect(str(cache_db), timeout=5.0)) as conn:
            row = conn.execute("SELECT payload_json FROM vision_cache WHERE cache_key = ?", (key,)).fetchone()
            if not row:
                return None
            data = json.loads(row[0])
            return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _cache_put(cache_db: pathlib.Path | None, key: str, payload: dict) -> None:
    if cache_db is None:
        return
    if payload.get("error") or payload.get("untrusted_fallback"):
        return
    try:
        cache_db.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(str(cache_db), timeout=5.0)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS vision_cache ("
                "cache_key TEXT PRIMARY KEY, "
                "payload_json TEXT NOT NULL, "
                "created_ts REAL NOT NULL)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO vision_cache (cache_key, payload_json, created_ts) VALUES (?, ?, ?)",
                (key, json.dumps(payload, ensure_ascii=False), time.time()),
            )
            conn.commit()
    except Exception:  # noqa: BLE001
        pass


def _prepare_vision_jpeg_bytes(
    image_path: pathlib.Path,
    autocontrast: bool = True,
    crop_top_ratio: float = 1.0,
    max_side: int = 0,
) -> bytes:
    """Optionally crop top header band, resize to max_side, and apply fast grayscale autocontrast."""
    raw = image_path.read_bytes()
    if not autocontrast and not (0.05 <= crop_top_ratio < 1.0) and max_side <= 0:
        return raw
    try:
        import io
        from PIL import Image, ImageOps  # type: ignore[import-not-found]
        with Image.open(io.BytesIO(raw)) as im:
            if 0.05 <= crop_top_ratio < 1.0:
                crop_h = max(1, int(im.height * crop_top_ratio))
                im = im.crop((0, 0, im.width, crop_h))
            if max_side > 0 and max(im.width, im.height) > max_side:
                resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1)
                im.thumbnail((max_side, max_side), resample)
            gray = im.convert("L")
            if autocontrast:
                gray = ImageOps.autocontrast(gray, cutoff=1)
            buf = io.BytesIO()
            gray.save(buf, format="JPEG", quality=85, optimize=True)
            candidate = buf.getvalue()
            return candidate if candidate else raw
    except Exception:  # noqa: BLE001
        return raw


def call_vision(
    endpoint: str,
    api_key: str,
    model: str,
    image_path: pathlib.Path,
    page_num: int,
    surnames: str,
    timeout: int,
    given_names: str = "",
    mode: str = "triage",
    crop_top_ratio: float = 1.0,
    max_side: int = 0,
) -> dict:
    raw_img_bytes = _prepare_vision_jpeg_bytes(image_path, crop_top_ratio=crop_top_ratio, max_side=max_side)
    b64 = base64.b64encode(raw_img_bytes).decode("ascii")
    prompt = build_headers_prompt(page_num) if mode == "headers" else build_prompt(page_num, surnames, given_names)
    max_tokens = 300 if mode == "headers" else 500
    if is_ollama_endpoint(endpoint):
        native_url = re.sub(r"/v1/chat/completions/?$", "/api/chat", endpoint)
        body = json.dumps(
            {
                "model": model,
                "stream": False,
                "think": False,
                "options": {"temperature": 0.0, "num_predict": max_tokens},
                "messages": [{"role": "user", "content": prompt, "images": [b64]}],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            native_url, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
        content = str(resp_data.get("message", {}).get("content", "") or "")
    else:
        body = json.dumps(
            {
                "model": model,
                "temperature": 0.0,
                "max_tokens": max_tokens,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                            },
                        ],
                    }
                ],
            }
        ).encode("utf-8")

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
        raw_content = (
            resp_data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        if isinstance(raw_content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in raw_content
            )
        else:
            content = str(raw_content or "")
    parsed = parse_json_payload(content)
    parsed.setdefault("page", page_num)
    parsed.setdefault("header", "")
    if mode == "headers":
        parsed.setdefault("village", "")
        parsed.setdefault("year", "")
        parsed.setdefault("folio", "")
        parsed.setdefault("section", "other")
    else:
        parsed.setdefault("hits", [])
        if not isinstance(parsed["hits"], list):
            parsed["hits"] = []
    parsed["model_used"] = resp_data.get("model", model)
    return parsed


def _run_ollama_fallback(
    ollama_endpoint: str,
    ollama_model: str,
    image_path: pathlib.Path,
    page_num: int,
    surnames: str,
    timeout: int,
    given_names: str,
    mode: str,
    ollama_lock: threading.Lock,
    crop_top_ratio: float = 1.0,
    max_side: int = 0,
) -> dict:
    with ollama_lock:
        res = call_vision(
            ollama_endpoint,
            "",
            ollama_model,
            image_path,
            page_num,
            surnames,
            max(timeout, 120),
            given_names,
            mode=mode,
            crop_top_ratio=crop_top_ratio,
            max_side=max_side,
        )
    res["fallback_used"] = True
    return res


def call_vision_guarded(
    endpoint: str,
    api_key: str,
    model: str,
    image_path: pathlib.Path,
    page_num: int,
    surnames: str,
    timeout: int,
    given_names: str = "",
    mode: str = "triage",
    fallback_ollama: str = "",
    ollama_endpoint: str = DEFAULT_OLLAMA_ENDPOINT,
    fallback_active: threading.Event | None = None,
    ollama_lock: threading.Lock | None = None,
    crop_top_ratio: float = 1.0,
    max_side: int = 0,
) -> dict:
    lock = ollama_lock or threading.Lock()
    if is_ollama_endpoint(endpoint):
        with lock:
            return call_vision(
                endpoint,
                "",
                model,
                image_path,
                page_num,
                surnames,
                max(timeout, 120),
                given_names,
                mode=mode,
                crop_top_ratio=crop_top_ratio,
                max_side=max_side,
            )

    if fallback_ollama and fallback_active is not None and fallback_active.is_set():
        return _run_ollama_fallback(
            ollama_endpoint, fallback_ollama, image_path, page_num, surnames, timeout, given_names, mode, lock, crop_top_ratio=crop_top_ratio, max_side=max_side
        )

    try:
        res = call_vision(endpoint, api_key, model, image_path, page_num, surnames, timeout, given_names, mode=mode, crop_top_ratio=crop_top_ratio, max_side=max_side)
    except urllib.error.HTTPError as exc:
        if exc.code == 429 and fallback_ollama:
            if fallback_active is not None and not fallback_active.is_set():
                fallback_active.set()
                print(
                    f"[FALLBACK] HTTP 429 on {image_path.name}; switching remaining pages to local Ollama ({fallback_ollama})",
                    flush=True,
                )
            return _run_ollama_fallback(
                ollama_endpoint, fallback_ollama, image_path, page_num, surnames, timeout, given_names, mode, lock, crop_top_ratio=crop_top_ratio, max_side=max_side
            )
        raise

    used = str(res.get("model_used", ""))
    if is_untrusted_model(used) and not is_untrusted_model(model):
        if fallback_ollama:
            if fallback_active is not None and not fallback_active.is_set():
                fallback_active.set()
                print(
                    f"[FALLBACK] Untrusted {used} on {image_path.name}; switching remaining pages to local Ollama ({fallback_ollama})",
                    flush=True,
                )
            return _run_ollama_fallback(
                ollama_endpoint, fallback_ollama, image_path, page_num, surnames, timeout, given_names, mode, lock, crop_top_ratio=crop_top_ratio, max_side=max_side
            )
        print(
            f"[WARN] {image_path.name}: untrusted fallback {used}; retrying on {PREFERRED_VISION_MODEL}",
            flush=True,
        )
        time.sleep(5)
        try:
            retry_res = call_vision(
                endpoint,
                api_key,
                PREFERRED_VISION_MODEL,
                image_path,
                page_num,
                surnames,
                timeout,
                given_names,
                mode=mode,
                crop_top_ratio=crop_top_ratio,
                max_side=max_side,
            )
            if not is_untrusted_model(str(retry_res.get("model_used", ""))):
                return retry_res
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] {image_path.name}: retry on {PREFERRED_VISION_MODEL} failed: {exc}", flush=True)
        res["untrusted_fallback"] = True
    return res


def _build_payload(
    surnames: str,
    given_names: str,
    pages_map: dict[int, dict],
    aborted_at: int | None = None,
    mode: str = "triage",
    handoff_to_antigravity: bool = False,
    handoff_reason: str = "",
    remaining_pages: list[str] | None = None,
) -> dict:
    pages_out = [pages_map[k] for k in sorted(pages_map)]
    hit_pages: list[int] = []
    untrusted_pages: list[int] = []
    for item in pages_out:
        pnum = int(item.get("page", 0))
        if item.get("untrusted_fallback"):
            untrusted_pages.append(pnum)
        elif mode != "headers" and item.get("hits"):
            hit_pages.append(pnum)
    payload: dict = {
        "mode": mode,
        "targets": "" if mode == "headers" else surnames,
        "given_names": "" if mode == "headers" else given_names,
        "hit_pages": hit_pages,
        "untrusted_pages": untrusted_pages,
        "pages": pages_out,
    }
    if aborted_at is not None:
        payload["aborted_at"] = aborted_at
    if handoff_to_antigravity:
        payload["handoff_to_antigravity"] = True
        payload["handoff_reason"] = handoff_reason
        payload["remaining_pages"] = list(remaining_pages or [])
    return payload


def _save_payload(out_path: pathlib.Path, payload: dict) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.parent / f".{out_path.name}.{os.getpid()}.tmp"
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, out_path)


def print_compact_summary(payload: dict) -> None:
    mode = payload.get("mode", "triage")
    hit_pages = payload.get("hit_pages", [])
    untrusted_pages = payload.get("untrusted_pages", [])
    pages = payload.get("pages", [])
    if mode == "headers":
        print(f"[DONE] {len(pages)} header page(s) inspected:", flush=True)
        for item in pages:
            pnum = int(item.get("page", 0))
            folio = str(item.get("folio", "") or "-").strip()
            year = str(item.get("year", "") or "-").strip()
            village = str(item.get("village", "") or "-").strip()
            section = str(item.get("section", "") or "-").strip()
            flag = " [UNTRUSTED]" if item.get("untrusted_fallback") else ""
            print(f"  p.{pnum:04d} | folio={folio} | year={year} | village={village} | section={section}{flag}", flush=True)
        if untrusted_pages:
            print(f"UNTRUSTED PAGES (verify manually): {untrusted_pages}", flush=True)
        return
    print(
        f"[DONE] {len(pages)} pages triaged, {len(hit_pages)} hit page(s): {hit_pages}",
        flush=True,
    )
    if hit_pages:
        print("HIT SUMMARY:", flush=True)
        for item in pages:
            pnum = int(item.get("page", 0))
            if pnum not in hit_pages:
                continue
            for hit in item.get("hits", []):
                if isinstance(hit, dict):
                    sn = str(hit.get("surname", "")).strip()
                    txt = str(hit.get("text", "")).replace("\n", " ").strip()[:120]
                    print(f"  p.{pnum:04d} | {sn} | {txt}", flush=True)
    if untrusted_pages:
        print(f"UNTRUSTED PAGES (verify manually): {untrusted_pages}", flush=True)



def build_montage_grid(
    img_paths: list[Path],
    cols: int = 2,
    tile_size: int = 640,
    header_crop: bool = False,
    jpeg_quality: int = 80,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Pack up to cols*2 scans into a single labeled contact sheet to cut vision tokens by 3-4x."""
    import io
    from PIL import Image, ImageDraw  # type: ignore

    if not img_paths:
        raise ValueError("build_montage_grid requires at least one image")
    rows = (len(img_paths) + cols - 1) // cols
    tile_h = int(tile_size * 0.42) if header_crop else tile_size
    canvas = Image.new("RGB", (cols * tile_size, rows * tile_h), (245, 245, 245))
    draw = ImageDraw.Draw(canvas)
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
    tile_map: list[dict[str, Any]] = []

    for idx, p in enumerate(img_paths):
        r, c = divmod(idx, cols)
        x0, y0 = c * tile_size, r * tile_h
        with Image.open(p) as im:
            im = im.convert("RGB")
            if header_crop:
                w, h = im.size
                im = im.crop((0, 0, w, max(1, int(h * 0.30))))
            im.thumbnail((tile_size - 8, tile_h - 24), resample)
            canvas.paste(im, (x0 + 4, y0 + 20))
        label = f"[{idx + 1}] {p.name}"
        draw.rectangle([x0, y0, x0 + tile_size, y0 + 18], fill=(15, 23, 42))
        draw.text((x0 + 6, y0 + 3), label[:48], fill=(255, 255, 255))
        tile_map.append({"tile": idx + 1, "file": p.name, "path": str(p)})

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    return buf.getvalue(), tile_map

def main() -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description="OmniRoute free-vision archival scan triage with Ollama fallback")
    parser.add_argument("--dir", required=True, help="Directory with page_XXXX.jpg scans")
    parser.add_argument("--first", type=int, default=None, help="First page number (optional if --all or --pages)")
    parser.add_argument("--last", type=int, default=None, help="Last page number (optional if --all or --pages)")
    parser.add_argument("--pages", default="", help="Comma-separated page numbers, e.g. 760,775,790")
    parser.add_argument("--all", action="store_true", help="Scan all page_*.jpg files found in --dir")
    parser.add_argument(
        "--mode",
        choices=["triage", "headers"],
        default="triage",
        help="triage = search target surnames; headers = extract village/year/folio/section",
    )
    parser.add_argument(
        "--targets",
        "--surnames",
        dest="surnames",
        default="Коваленко, Коваль, Мельник, Мельникъ, Шевчук, Бондаренко, Ткаченко",
        help="Comma-separated target surnames",
    )
    parser.add_argument(
        "--given-names",
        default="",
        help="Optional given names to note ONLY when paired with target/unreadable surname",
    )
    parser.add_argument("--out", required=True, help="Output JSON path")
    parser.add_argument("--model", default="free-vision", help="OmniRoute model/combo")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="Chat completions endpoint")
    parser.add_argument(
        "--fallback-ollama",
        default="",
        help="Local Ollama vision model (e.g. qwen3.5:4b) to auto-switch to on HTTP 429 or untrusted fallback",
    )
    parser.add_argument(
        "--ollama-endpoint",
        default=DEFAULT_OLLAMA_ENDPOINT,
        help="Local Ollama OpenAI-compatible chat completions endpoint",
    )
    parser.add_argument("--delay", type=float, default=0.4, help="Delay between requests (s)")
    parser.add_argument("--timeout", type=int, default=60, help="HTTP timeout (s)")
    parser.add_argument("--montage", choices=("off", "2x2"), default="off", help="Pack 4 pages per vision call (2x2 contact sheet, ~65-75% token reduction)")
    parser.add_argument("--workers", type=int, default=2, help="Concurrent triage workers (default: 2)")
    parser.add_argument(
        "--header-crop-ratio",
        type=float,
        default=0.30,
        help="Top fraction of page to crop in --mode headers (default: 0.30; set 1.0 to disable)",
    )
    parser.add_argument(
        "--cache-db",
        default="",
        help="Optional SQLite SHA-256 cache path (defaults to data/cache/vision_triage_cache.sqlite if data/cache exists)",
    )
    parser.add_argument("--no-cache", action="store_true", help="Disable SQLite SHA-256 vision triage cache")
    parser.add_argument(
        "--busy-timeout",
        type=float,
        default=45.0,
        help="Seconds per non-cached page considered busy/slow for Antigravity handoff (default: 45; 0 disables)",
    )
    parser.add_argument(
        "--busy-max-slow",
        type=int,
        default=2,
        help="Consecutive slow pages before handing remaining pages to Antigravity direct triage (default: 2)",
    )
    parser.add_argument(
        "--max-side",
        type=int,
        default=0,
        help="Max image side in px before sending to VLM (0 = auto: 1280 triage / 1400 headers; -1 disables)",
    )
    args = parser.parse_args()

    if not args.all and not args.pages.strip() and (args.first is None or args.last is None):
        parser.error("Provide --all, --pages, or both --first and --last.")

    api_key = load_api_key()
    scan_dir = pathlib.Path(args.dir)
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    pages_map: dict[int, dict] = {}
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            if old.get("mode", "triage") == args.mode:
                for item in old.get("pages", []):
                    if isinstance(item, dict) and "page" in item and "error" not in item:
                        pages_map[int(item["page"])] = item
        except Exception:  # noqa: BLE001
            pass

    discovered: list[tuple[int, pathlib.Path]] = []
    if args.all:
        for img in sorted(scan_dir.glob("page_*.jpg")):
            m = re.match(r"page_(\d+)\.jpg$", img.name, flags=re.IGNORECASE)
            if m:
                discovered.append((int(m.group(1)), img))
        discovered.sort(key=lambda x: x[0])
    elif args.pages.strip():
        for p in parse_pages_arg(args.pages):
            img = scan_dir / f"page_{p:04d}.jpg"
            if img.exists():
                discovered.append((p, img))
            else:
                print(f"[MISS] {img.name}", flush=True)
    else:
        for p in range(args.first, args.last + 1):
            img = scan_dir / f"page_{p:04d}.jpg"
            if img.exists():
                discovered.append((p, img))
            else:
                print(f"[MISS] {img.name}", flush=True)

    todo: list[tuple[int, pathlib.Path]] = []
    for p, img in discovered:
        if p in pages_map and not pages_map[p].get("untrusted_fallback"):
            detail = (
                f"village={pages_map[p].get('village', '-')}"
                if args.mode == "headers"
                else f"{len(pages_map[p].get('hits', []))} hits"
            )
            print(f"[SKIP] {img.name} cached ({detail})", flush=True)
            continue
        todo.append((p, img))

    lock = threading.Lock()
    ollama_lock = threading.Lock()
    fallback_active = threading.Event()
    handoff_event = threading.Event()
    handoff_reason = ""
    consecutive_slow = 0
    busy_max_slow = max(1, int(args.busy_max_slow))
    workers = 1 if is_ollama_endpoint(args.endpoint) else max(1, min(int(args.workers), 4))
    crop_top_ratio = float(args.header_crop_ratio) if args.mode == "headers" else 1.0
    if args.max_side == 0:
        max_side = 1400 if args.mode == "headers" else 1280
    elif args.max_side < 0:
        max_side = 0
    else:
        max_side = int(args.max_side)
    cache_db: pathlib.Path | None = None
    if not args.no_cache:
        if args.cache_db.strip():
            cache_db = pathlib.Path(args.cache_db.strip())
        elif DEFAULT_CACHE_DB.parent.is_dir():
            cache_db = DEFAULT_CACHE_DB

    def _trigger_handoff(reason: str) -> None:
        nonlocal handoff_reason
        if not handoff_event.is_set():
            handoff_reason = reason
            handoff_event.set()

    def process_one(item: tuple[int, pathlib.Path]) -> dict | None:
        nonlocal consecutive_slow
        if handoff_event.is_set():
            return None
        p, img = item
        ckey = _cache_key(img, args.mode, args.surnames, args.given_names, args.model, crop_top_ratio, max_side=max_side)
        if cache_db is not None:
            cached = _cache_get(cache_db, ckey)
            if cached is not None:
                cached["page"] = p
                cached["cache_hit"] = True
                return cached
        t0 = time.monotonic()
        res = call_vision_guarded(
            args.endpoint,
            api_key,
            args.model,
            img,
            p,
            args.surnames,
            args.timeout,
            args.given_names,
            mode=args.mode,
            fallback_ollama=args.fallback_ollama.strip(),
            ollama_endpoint=args.ollama_endpoint,
            fallback_active=fallback_active,
            ollama_lock=ollama_lock,
            crop_top_ratio=crop_top_ratio,
            max_side=max_side,
        )
        elapsed_s = time.monotonic() - t0
        if res.get("untrusted_fallback") and not args.fallback_ollama.strip():
            with lock:
                _trigger_handoff(
                    f"untrusted fallback {res.get('model_used', 'unknown')} (local Ollama disabled)"
                )
        if args.busy_timeout > 0 and not res.get("cache_hit"):
            with lock:
                if elapsed_s >= args.busy_timeout:
                    consecutive_slow += 1
                    if consecutive_slow >= busy_max_slow:
                        _trigger_handoff(
                            f"slow responses ({elapsed_s:.1f}s >= {args.busy_timeout:.0f}s x{consecutive_slow})"
                        )
                else:
                    consecutive_slow = 0
        if cache_db is not None:
            _cache_put(cache_db, ckey, res)
        if args.delay > 0 and not res.get("fallback_used") and not is_ollama_endpoint(args.endpoint) and not handoff_event.is_set():
            time.sleep(args.delay)
        return res

    def _status_line(img_name: str, res: dict) -> str:
        flag = " [UNTRUSTED]" if res.get("untrusted_fallback") else (" [OLLAMA]" if res.get("fallback_used") else "")
        used = res.get("model_used", args.model)
        if args.mode == "headers":
            return (
                f"[OK] {img_name} folio={res.get('folio') or '-'} year={res.get('year') or '-'} "
                f"village={res.get('village') or '-'} section={res.get('section') or '-'} model={used}{flag}"
            )
        return f"[OK] {img_name} hits={len(res.get('hits', []))} model={used}{flag}"

    aborted_at: int | None = None
    if workers == 1 or len(todo) <= 1:
        for item in todo:
            if handoff_event.is_set():
                break
            p, img = item
            try:
                res = process_one(item)
                if res is None:
                    break
                pages_map[p] = res
                print(_status_line(img.name, res), flush=True)
            except urllib.error.HTTPError as exc:
                if exc.code in BUSY_HTTP_CODES:
                    _trigger_handoff(f"HTTP {exc.code} busy/unavailable")
                    break
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")[:200]
                except Exception:  # noqa: BLE001
                    pass
                print(f"[FATAL HTTP {exc.code}] {img.name}: {err_body}", file=sys.stderr, flush=True)
                aborted_at = p
                break
            except (TimeoutError, urllib.error.URLError) as exc:
                _trigger_handoff(f"timeout/unreachable ({exc})")
                break
            except Exception as exc:  # noqa: BLE001
                print(f"[FATAL] {img.name}: {exc}", file=sys.stderr, flush=True)
                aborted_at = p
                break
            _save_payload(out_path, _build_payload(args.surnames, args.given_names, pages_map, mode=args.mode))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            fut_map = {ex.submit(process_one, item): item for item in todo}
            for fut in concurrent.futures.as_completed(fut_map):
                p, img = fut_map[fut]
                try:
                    res = fut.result()
                except urllib.error.HTTPError as exc:
                    if exc.code in BUSY_HTTP_CODES:
                        with lock:
                            _trigger_handoff(f"HTTP {exc.code} busy/unavailable")
                        continue
                    err_body = ""
                    try:
                        err_body = exc.read().decode("utf-8", errors="replace")[:200]
                    except Exception:  # noqa: BLE001
                        pass
                    print(f"[FATAL HTTP {exc.code}] {img.name}: {err_body}", file=sys.stderr, flush=True)
                    aborted_at = p
                    continue
                except (TimeoutError, urllib.error.URLError) as exc:
                    with lock:
                        _trigger_handoff(f"timeout/unreachable ({exc})")
                    continue
                except Exception as exc:  # noqa: BLE001
                    print(f"[FATAL] {img.name}: {exc}", file=sys.stderr, flush=True)
                    aborted_at = p
                    continue
                if res is None:
                    continue
                with lock:
                    pages_map[p] = res
                    print(_status_line(img.name, res), flush=True)
                    _save_payload(out_path, _build_payload(args.surnames, args.given_names, pages_map, mode=args.mode))

    if handoff_event.is_set():
        remaining_pages = [
            str(img)
            for p, img in discovered
            if p not in pages_map or pages_map[p].get("untrusted_fallback")
        ]
        payload = _build_payload(
            args.surnames,
            args.given_names,
            pages_map,
            aborted_at=aborted_at,
            mode=args.mode,
            handoff_to_antigravity=True,
            handoff_reason=handoff_reason,
            remaining_pages=remaining_pages,
        )
        _save_payload(out_path, payload)
        print(
            f"[HANDOFF] OmniRoute busy/stalled ({handoff_reason}) -> Antigravity direct triage "
            f"for {len(remaining_pages)} remaining page(s); state saved to {out_path}",
            flush=True,
        )
        return EXIT_BUSY_HANDOFF

    payload = _build_payload(args.surnames, args.given_names, pages_map, aborted_at=aborted_at, mode=args.mode)
    _save_payload(out_path, payload)
    if aborted_at is not None:
        return 2
    print_compact_summary(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
