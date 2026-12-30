#!/usr/bin/env python3
"""Fetch archival PDF page thumbnails from Wikimedia Commons and optionally build contact strips.

Uses only the Python standard library; optional `--montage` shells out to
`.opencode/skills/genealogy-research/scripts/scan_montage.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCAN_MONTAGE_SCRIPT = REPO_ROOT / ".opencode" / "skills" / "genealogy-research" / "scripts" / "scan_montage.py"
USER_AGENT = "LineageKit/1.0 (https://github.com/Basiliksys/lineage-kit)"

CATALOG: dict[str, dict[str, str]] = {
    "demo-confession-1861": {
        "filename": "ДАХмО_315-1-8564._1861._Сповідальні_розписи_церков_Брацлавського_повіту.pdf",
        "out": "scans/demo/confession_1861",
        "desc": "Example public Wikimedia Commons archival PDF (Bratslav uyezd, 1861)",
    },
    "demo-confession-1806": {
        "filename": "ДАХмО_315-1-6865._1806._Сповідальні_відомості_церков_Брацлавського_повіту.pdf",
        "out": "scans/demo/confession_1806",
        "desc": "Example public Wikimedia Commons archival PDF (Bratslav uyezd, 1806)",
    },
    "dahmo-6053-t1": {
        "filename": "ДАХмО_226-79-6053._1858._Ревізькі_казки_поміщічих_селян_Брацлавського_повіту._Том_1.pdf",
        "out": "scans/DAHmO/226_79_6053_1858_t1",
        "desc": "ДАХмО 226-79-6053 т.1 (1858, ревізькі казки поміщицьких селян Брацлавського повіту, 393 стор.)",
    },
    "dahmo-6053-t2": {
        "filename": "ДАХмО_226-79-6053._1858._Ревізькі_казки_поміщічих_селян_Брацлавського_повіту._Том_2.pdf",
        "out": "scans/DAHmO/226_79_6053_1858_t2",
        "desc": "ДАХмО 226-79-6053 т.2 (1858, ревізькі казки поміщицьких селян Брацлавського повіту, 426 стор.)",
    },
    "dahmo-11839": {
        "filename": "ДАХмО_315-1-11839._1873._Сповідальні_розписи_церков_Брацлавського_повіту.pdf",
        "out": "scans/DAHmO/315_1_11839_1873",
        "desc": "ДАХмО 315-1-11839 (1873, сповідальні розписи / МК церков Брацлавського повіту, 2377 стор.)",
    },
    "dahmo-6955": {
        "filename": "ДАХмО_315-1-6955._1812._Метричні_книги_православних_церков_Брацлавського_повіту._Села_на_С.pdf",
        "out": "scans/DAHmO/315_1_6955_1812",
        "desc": "ДАХмО 315-1-6955 (1812, МК церков Брацлавського повіту, села на С, 88 стор.)",
    },
    "dahmo-7189": {
        "filename": "ДАХмО_315-1-7189._1823._Метричні_книги_православних_церков_Брацлавського_повіту.pdf",
        "out": "scans/DAHmO/315_1_7189_1823",
        "desc": "ДАХмО 315-1-7189 (1823, МК церков Брацлавського повіту, 1964 стор.)",
    },
    "dahmo-7864-p1": {
        "filename": "ДАХмО_315-1-7864._1846._Сповідальні_відомості_церков_Ольгопольського_повіту._Частина_1.pdf",
        "out": "scans/DAHmO/315_1_7864_1846_p1",
        "desc": "ДАХмО 315-1-7864 ч.1 (1846, сповідальні відомості церков Ольгопільського повіту, 1217 стор.)",
    },
    "dahmo-7864-p2": {
        "filename": "ДАХмО_315-1-7864._1846._Сповідальні_відомості_церков_Ольгопольського_повіту._Частина_2.pdf",
        "out": "scans/DAHmO/315_1_7864_1846_p2",
        "desc": "ДАХмО 315-1-7864 ч.2 (1846, сповідальні відомості церков Ольгопільського повіту, 1313 стор.)",
    },
    "dahmo-6958": {
        "filename": "ДАХмО_315-1-6958._1812._Метричні_книги_церков_Брацлавського_повіту.pdf",
        "out": "scans/DAHmO/315_1_6958_1812",
        "desc": "ДАХмО 315-1-6958 (1812, метричні книги церков Брацлавського повіту)",
    },
    "dahmo-6919": {
        "filename": "ДАХмО_315-1-6919._1809._Метричні_книги_православних_церков_Брацлавського_повіту.pdf",
        "out": "scans/DAHmO/315_1_6919_1809",
        "desc": "ДАХмО 315-1-6919 (1809, метричні книги православних церков Брацлавського повіту)",
    },
    "dahmo-6815": {
        "filename": "ДАХмО_315-1-6815._1802._Сповідальні_відомості_православних_церков_Ольгопольського_повіту.pdf",
        "out": "scans/DAHmO/315_1_6815_1802",
        "desc": "ДАХмО 315-1-6815 (1802, сповідальні відомості православних церков Ольгопільського повіту)",
    },
    "dahmo-6690": {
        "filename": "ДАХмО_315-1-6690._1796._Метричні_книги_церков_Брацлавського_повіту.pdf",
        "out": "scans/DAHmO/315_1_6690_1796",
        "desc": "ДАХмО 315-1-6690 (1796, метричні книги церков Брацлавського повіту)",
    },
    "dako-384-5-index": {
        "filename": "ДАКО_384-5_прізвища_зі_всіх_справ_перепис_1897_рік_Київська_губернія_Васильківський_повіт.pdf",
        "out": "scans/DAKO/384_5_index_1897",
        "desc": "ДАКО 384-5 (1897, поаркушний покажчик прізвищ Васильківського повіту, в т. ч. с. Острів)",
    },
}


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def resolve_target(alias: str | None, filename: str | None, out: str | None) -> tuple[str, Path]:
    if alias:
        entry = CATALOG[alias]
        fname = entry["filename"]
        out_dir = Path(out) if out else (REPO_ROOT / entry["out"])
    elif filename:
        fname = filename.removeprefix("File:").removeprefix("Файл:").strip().replace(" ", "_")
        if not out:
            raise ValueError("--out is required when using --file")
        out_dir = Path(out)
    else:
        raise ValueError("Specify either --alias or --file")
    return fname, out_dir


def thumb_url(fname: str, page: int, width: int) -> str:
    digest = hashlib.md5(fname.encode("utf-8")).hexdigest()
    quoted = urllib.parse.quote(fname)
    return (
        f"https://upload.wikimedia.org/wikipedia/commons/thumb/"
        f"{digest[0]}/{digest[:2]}/{quoted}/page{page}-{width}px-{quoted}.jpg"
    )


def cmd_list(_args: argparse.Namespace) -> int:
    for alias, entry in CATALOG.items():
        print(f"{alias:18s} -> {entry['out']:42s} | {entry['desc']}", flush=True)
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    fname, _ = resolve_target(args.alias, args.file, args.out or ".")
    query = urllib.parse.urlencode(
        {
            "action": "query",
            "prop": "imageinfo",
            "iiprop": "size|url",
            "titles": f"File:{fname}",
            "format": "json",
        }
    )
    url = f"https://commons.wikimedia.org/w/api.php?{query}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=args.timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    pages = data.get("query", {}).get("pages", {})
    for page in pages.values():
        if "missing" in page:
            print(f"[MISSING] File:{fname}", flush=True)
            return 1
        ii = (page.get("imageinfo") or [{}])[0]
        size_mb = ii.get("size", 0) / (1024 * 1024)
        print(f"Title: {page.get('title')}", flush=True)
        print(f"Pages: {ii.get('pagecount')}", flush=True)
        print(f"Size:  {size_mb:.1f} MB ({ii.get('size')} bytes)", flush=True)
        print(f"URL:   {ii.get('descriptionurl') or ii.get('url')}", flush=True)
        return 0
    print(f"[ERROR] Unexpected API response for File:{fname}", flush=True)
    return 1


def parse_pages(args: argparse.Namespace) -> list[int]:
    if args.pages:
        nums = sorted({int(x.strip()) for x in args.pages.split(",") if x.strip()})
        if not nums or any(n < 1 for n in nums):
            raise ValueError("--pages must contain positive integers")
        return nums
    if args.first is not None and args.last is not None:
        if args.first < 1 or args.last < args.first:
            raise ValueError("Require 1 <= --first <= --last")
        return list(range(args.first, args.last + 1))
    raise ValueError("Specify either --pages or both --first and --last")


def cmd_fetch(args: argparse.Namespace) -> int:
    fname, out_dir = resolve_target(args.alias, args.file, args.out)
    pages = parse_pages(args)
    out_dir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": USER_AGENT}

    for idx, p in enumerate(pages):
        dest = out_dir / f"page_{p:04d}.jpg"
        if dest.exists() and dest.stat().st_size > 10240:
            print(f"[SKIP] {dest.name} exists ({dest.stat().st_size} bytes)", flush=True)
            continue
        url = thumb_url(fname, p, args.width)
        req = urllib.request.Request(url, headers=headers)
        ok = False
        for attempt in (1, 2, 3):
            try:
                with urllib.request.urlopen(req, timeout=args.timeout) as resp:
                    blob = resp.read()
                dest.write_bytes(blob)
                print(f"[OK] {dest.name} ({len(blob)} bytes) attempt={attempt}", flush=True)
                ok = True
                break
            except urllib.error.HTTPError as exc:
                print(f"[HTTP {exc.code}] {dest.name} attempt={attempt}: {exc.reason}", flush=True)
                if exc.code in (403, 429):
                    return exc.code
                if attempt < 3:
                    time.sleep(3 if attempt == 1 else 8)
            except Exception as exc:  # noqa: BLE001
                print(f"[ERR] {dest.name} attempt={attempt}: {exc}", flush=True)
                if attempt < 3:
                    time.sleep(3 if attempt == 1 else 8)
        if not ok:
            print(f"[FAIL] {dest.name} failed after retry", flush=True)
            return 1
        if idx + 1 < len(pages):
            time.sleep(args.delay)

    print(f"[DONE] {len(pages)} page(s) ready in {out_dir}", flush=True)

    if args.montage:
        if not SCAN_MONTAGE_SCRIPT.is_file():
            print(f"[WARN] scan_montage.py not found at {SCAN_MONTAGE_SCRIPT}", flush=True)
            return 2
        montage_dir = out_dir / "montage"
        cmd = [
            sys.executable,
            str(SCAN_MONTAGE_SCRIPT),
            str(out_dir),
            "--out",
            str(montage_dir),
            "--box",
            args.box,
            "--per-sheet",
            str(args.per_sheet),
            "--contrast",
            str(args.contrast),
            "--first",
            str(min(pages)),
            "--last",
            str(max(pages)),
        ]
        print(f"[MONTAGE] {' '.join(cmd)}", flush=True)
        res = subprocess.run(cmd, check=False)
        return res.returncode

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List known archival PDF aliases")
    p_list.set_defaults(func=cmd_list)

    p_info = sub.add_parser("info", help="Query Wikimedia Commons metadata for a PDF")
    src_i = p_info.add_mutually_exclusive_group(required=True)
    src_i.add_argument("--alias", choices=sorted(CATALOG))
    src_i.add_argument("--file")
    p_info.add_argument("--out")
    p_info.add_argument("--timeout", type=int, default=30)
    p_info.set_defaults(func=cmd_info)

    p_fetch = sub.add_parser("fetch", help="Download PDF page thumbnails and optional contact strips")
    src_f = p_fetch.add_mutually_exclusive_group(required=True)
    src_f.add_argument("--alias", choices=sorted(CATALOG))
    src_f.add_argument("--file")
    p_fetch.add_argument("--out")
    p_fetch.add_argument("--first", type=int)
    p_fetch.add_argument("--last", type=int)
    p_fetch.add_argument("--pages", help="Comma-separated page numbers, e.g. 1,50,100")
    p_fetch.add_argument("--width", type=int, default=1280)
    p_fetch.add_argument("--delay", type=float, default=0.6)
    p_fetch.add_argument("--timeout", type=int, default=45)
    p_fetch.add_argument("--montage", action="store_true", help="Build contact strips via scan_montage.py")
    p_fetch.add_argument("--box", default="0.15,0.08,0.60,0.96")
    p_fetch.add_argument("--per-sheet", type=int, default=6)
    p_fetch.add_argument("--contrast", type=float, default=1.15)
    p_fetch.set_defaults(func=cmd_fetch)

    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError, urllib.error.URLError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
