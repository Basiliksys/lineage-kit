#!/usr/bin/env python3
"""Local PDF parish locator & lightweight slice exporter using PyMuPDF (fitz) + Ollama Vision.

Examples:
  # 1. Coarse scan (pages 1-5 + every 30th page) using local Ollama vision:
  .venv/Scripts/python.exe scripts/local_pdf_locator.py scan \
      --pdf "C:/path/to/book.pdf" \
      --model qwen3.5-4b-opt:latest \
      --step 30 \
      --out-json exports/gemini_slices/map.json

  # 2. Scan a specific range of pages (e.g. step 1 or step 5 to find exact TITLE/Итого):
  .venv/Scripts/python.exe scripts/local_pdf_locator.py scan \
      --pdf "C:/path/to/book.pdf" \
      --first 400 --last 460 --step 5 \
      --model qwen3.5-4b-opt:latest \
      --out-json exports/gemini_slices/refine.json

  # 3. Export a clean lightweight PDF slice + boundary PNGs for Gemini / audit:
  .venv/Scripts/python.exe scripts/local_pdf_locator.py slice \
      --pdf "C:/path/to/book.pdf" \
      --first 412 --last 458 \
      --out exports/gemini_slices/Staro-Khrystyshche_1846_pp_412-458.pdf \
      --render-boundaries
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

try:
    import pymupdf as fitz  # PyMuPDF
except ImportError:
    fitz = None  # type: ignore[assignment]


PROMPT_HEADER = (
    "You are indexing a 19th-century Russian Empire Orthodox confessional list "
    "(исповедная ведомость) or metric book scan. Reply in ONE short line in this exact format:\n"
    "KIND=<COVER|TOC|TITLE|SUMMARY|BODY> | VILLAGE=<exact Cyrillic village name or ?> | "
    "INFO=<parish #, year, church, or household # range if visible>"
)


def render_page_jpeg(doc: fitz.Document, page_1idx: int, max_width: int = 1024, quality: int = 78) -> bytes:
    page = doc[page_1idx - 1]
    rect = page.rect
    scale = min(1.5, max_width / max(rect.width, 1.0))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
    return pix.tobytes("jpeg", jpg_quality=quality)


def query_ollama(
    jpg_bytes: bytes,
    model: str,
    url: str = "http://127.0.0.1:11434/api/chat",
    prompt: str = PROMPT_HEADER,
    timeout: int = 90,
) -> tuple[str, float]:
    b64 = base64.b64encode(jpg_bytes).decode("ascii")
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "options": {"num_ctx": 4096, "temperature": 0},
        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = time.perf_counter() - t0
    msg = (data.get("message") or {}).get("content") or ""
    return " ".join(str(msg).split()), dt


def _load_omniroute_api_key() -> str:
    key = os.environ.get("OMNIROUTE_API_KEY", "").strip()
    if key:
        return key
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if line.startswith("OMNIROUTE_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _omniroute_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    key = _load_omniroute_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def query_omniroute(
    jpg_bytes: bytes,
    model: str = "free-vision",
    url: str = "http://127.0.0.1:20128/v1/chat/completions",
    prompt: str = PROMPT_HEADER,
    timeout: int = 60,
) -> tuple[str, float]:
    b64 = base64.b64encode(jpg_bytes).decode("ascii")
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": 120,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ],
        }],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=_omniroute_headers(),
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = time.perf_counter() - t0
    content = data["choices"][0]["message"]["content"]
    if isinstance(content, list):
        content = " ".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in content)
    return " ".join(str(content).split()), dt


def cmd_info(args: argparse.Namespace) -> int:
    doc = fitz.open(args.pdf)
    print(f"PDF: {args.pdf} | pages={len(doc)}")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    doc = fitz.open(args.pdf)
    total = len(doc)
    pages: list[int] = []
    if args.pages:
        pages = [int(x.strip()) for x in args.pages.split(",") if x.strip()]
    else:
        first = max(1, args.first)
        last = min(total, args.last if args.last else total)
        if args.include_front:
            pages.extend(range(1, min(6, total + 1)))
        pages.extend(range(first, last + 1, max(1, args.step)))
        pages = sorted({p for p in pages if 1 <= p <= total})

    targets = [t.strip().lower() for t in (args.targets or "").split(",") if t.strip()]
    print(f"Scanning {len(pages)} / {total} page(s) using {args.backend}:{args.model} (width={args.width}px)", flush=True)

    results = []
    hits = []
    for p in pages:
        jpg = render_page_jpeg(doc, p, max_width=args.width, quality=args.quality)
        try:
            if args.backend == "ollama":
                txt, dt = query_ollama(jpg, model=args.model, timeout=args.timeout)
            else:
                txt, dt = query_omniroute(jpg, model=args.model, timeout=args.timeout)
            err = ""
        except Exception as exc:
            txt, dt, err = "", 0.0, str(exc)

        low = txt.lower()
        matched = [t for t in targets if t in low]
        row = {
            "page": p,
            "seconds": round(dt, 2),
            "reply": txt,
            "error": err,
            "matched_targets": matched,
        }
        results.append(row)
        flag = f" <<< TARGET {matched}" if matched else ""
        if err:
            print(f"p.{p:04d} ERR: {err}", flush=True)
        else:
            print(f"p.{p:04d} ({dt:.1f}s): {txt[:190]}{flag}", flush=True)
        if matched:
            hits.append(p)

    if args.out_json:
        out = Path(args.out_json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "pdf": str(args.pdf),
                    "total_pages": total,
                    "backend": args.backend,
                    "model": args.model,
                    "targets": targets,
                    "hit_pages": hits,
                    "pages": results,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"SAVED: {out} (hits={hits})", flush=True)
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    doc = fitz.open(args.pdf)
    total = len(doc)
    if args.pages:
        pages = sorted({int(x.strip()) for x in args.pages.split(",") if x.strip() and 1 <= int(x.strip()) <= total})
    else:
        first = max(1, args.first)
        last = min(total, args.last if args.last else total)
        pages = list(range(first, last + 1))

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in pages:
        jpg = render_page_jpeg(doc, p, max_width=args.width, quality=args.quality)
        fp = out_dir / f"page_{p:04d}.jpg"
        fp.write_bytes(jpg)
    print(f"RENDERED: {len(pages)} page(s) -> {out_dir} (width<={args.width}px, q={args.quality})")
    return 0


def cmd_slice(args: argparse.Namespace) -> int:
    doc = fitz.open(args.pdf)
    total = len(doc)
    first = max(1, args.first)
    last = min(total, args.last)
    if first > last:
        print(f"Invalid range {first}-{last} (total={total})", file=sys.stderr)
        return 1

    out_pdf = Path(args.out)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    sub = fitz.open()
    sub.insert_pdf(doc, from_page=first - 1, to_page=last - 1)
    sub.save(str(out_pdf), deflate=True, garbage=3)
    sub.close()
    mb = out_pdf.stat().st_size / 1e6
    print(f"EXPORTED: {out_pdf} (pages {first}-{last}, {last - first + 1} pp., {mb:.2f} MB)")

    if args.render_boundaries:
        bdir = out_pdf.parent / f"{out_pdf.stem}_boundaries"
        bdir.mkdir(parents=True, exist_ok=True)
        for p in sorted({first, min(first + 1, last), max(last - 1, first), last}):
            jpg = render_page_jpeg(doc, p, max_width=args.width, quality=85)
            fp = bdir / f"page_{p:04d}.jpg"
            fp.write_bytes(jpg)
            print(f"RENDERED: {fp}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Local PDF parish locator & slice exporter")
    sp = ap.add_subparsers(dest="cmd", required=True)

    p_info = sp.add_parser("info")
    p_info.add_argument("--pdf", required=True)
    p_info.set_defaults(func=cmd_info)

    p_scan = sp.add_parser("scan")
    p_scan.add_argument("--pdf", required=True)
    p_scan.add_argument("--backend", choices=("ollama", "omniroute"), default="ollama")
    p_scan.add_argument("--model", default="qwen3.5:4b")
    p_scan.add_argument("--pages", default="")
    p_scan.add_argument("--first", type=int, default=1)
    p_scan.add_argument("--last", type=int, default=0)
    p_scan.add_argument("--step", type=int, default=30)
    p_scan.add_argument("--include-front", action="store_true")
    p_scan.add_argument("--targets", default="миргород,канів,брацлав")
    p_scan.add_argument("--width", type=int, default=1024)
    p_scan.add_argument("--quality", type=int, default=78)
    p_scan.add_argument("--timeout", type=int, default=90)
    p_scan.add_argument("--out-json", default="")
    p_scan.set_defaults(func=cmd_scan)

    p_render = sp.add_parser("render")
    p_render.add_argument("--pdf", required=True)
    p_render.add_argument("--pages", default="", help="Comma-separated page numbers, e.g. 2,9,10")
    p_render.add_argument("--first", type=int, default=1)
    p_render.add_argument("--last", type=int, default=0)
    p_render.add_argument("--out-dir", required=True)
    p_render.add_argument("--width", type=int, default=1600)
    p_render.add_argument("--quality", type=int, default=88)
    p_render.set_defaults(func=cmd_render)

    p_slice = sp.add_parser("slice")
    p_slice.add_argument("--pdf", required=True)
    p_slice.add_argument("--first", type=int, required=True)
    p_slice.add_argument("--last", type=int, required=True)
    p_slice.add_argument("--out", required=True)
    p_slice.add_argument("--width", type=int, default=1280)
    p_slice.add_argument("--render-boundaries", action="store_true")
    p_slice.set_defaults(func=cmd_slice)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
