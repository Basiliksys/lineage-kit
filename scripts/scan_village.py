#!/usr/bin/env python3
"""Unified 1-command village scan pipeline: fetch -> montage -> OmniRoute vision triage."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FETCH_SCRIPT = REPO_ROOT / "scripts" / "wikimedia_fetch.py"
TRIAGE_SCRIPT = REPO_ROOT / "scripts" / "omniroute_vision_triage.py"
DEFAULT_SURNAMES = "Коваленко,Коваль,Мельник,Мельникъ,Шевчук,Бондаренко"


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description="Fetch, montage, and triage a parish scan range")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--alias", help="Catalog alias in wikimedia_fetch.py")
    src.add_argument("--file", help="Wikimedia Commons PDF filename")
    parser.add_argument("--out", required=True, help="Output village scan directory")
    parser.add_argument("--first", type=int, required=True, help="First PDF page")
    parser.add_argument("--last", type=int, required=True, help="Last PDF page")
    parser.add_argument("--surnames", default=DEFAULT_SURNAMES, help="Comma-separated target surnames")
    parser.add_argument("--given-names", default="", help="Optional given names paired with target surnames")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--delay", type=float, default=1.2)
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--model", default="free-vision")
    parser.add_argument("--no-montage", action="store_true")
    parser.add_argument("--skip-triage", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    total_requested = args.last - args.first + 1

    fetch_cmd = [
        sys.executable,
        str(FETCH_SCRIPT),
        "fetch",
        "--out",
        str(out_dir),
        "--first",
        str(args.first),
        "--last",
        str(args.last),
        "--width",
        str(args.width),
        "--delay",
        str(args.delay),
        "--timeout",
        str(args.timeout),
    ]
    if args.alias:
        fetch_cmd.extend(["--alias", args.alias])
    else:
        fetch_cmd.extend(["--file", args.file])
    if not args.no_montage:
        fetch_cmd.append("--montage")

    print(f"[STEP 1/2] Fetching pp. {args.first}-{args.last} -> {out_dir}", flush=True)
    fetch_rc = subprocess.run(fetch_cmd, check=False).returncode
    rate_limited = fetch_rc in (403, 429)

    present_pages = [
        p for p in range(args.first, args.last + 1)
        if (out_dir / f"page_{p:04d}.jpg").exists()
    ]
    if not present_pages:
        print(f"[STOP] 0 pages downloaded (fetch_rc={fetch_rc})", file=sys.stderr, flush=True)
        return fetch_rc or 1

    triage_out = out_dir / f"triage_{present_pages[0]}_{present_pages[-1]}.json"
    triage_rc = 0
    payload: dict = {}
    if not args.skip_triage:
        print(
            f"[STEP 2/2] Triaging {len(present_pages)}/{total_requested} page(s) via {args.model} (workers={args.workers})",
            flush=True,
        )
        triage_cmd = [
            sys.executable,
            str(TRIAGE_SCRIPT),
            "--dir",
            str(out_dir),
            "--first",
            str(present_pages[0]),
            "--last",
            str(present_pages[-1]),
            "--surnames",
            args.surnames,
            "--out",
            str(triage_out),
            "--model",
            args.model,
            "--workers",
            str(args.workers),
        ]
        if args.given_names.strip():
            triage_cmd.extend(["--given-names", args.given_names])
        triage_rc = subprocess.run(triage_cmd, check=False).returncode
        if triage_out.exists():
            try:
                payload = json.loads(triage_out.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                payload = {}

    last_path = out_dir / f"page_{present_pages[-1]:04d}.jpg"
    print("\n=== VILLAGE SCAN SUMMARY ===", flush=True)
    print(f"fetched:         {len(present_pages)}/{total_requested} (range {present_pages[0]}-{present_pages[-1]})", flush=True)
    print(f"rate_limited:    {'YES (HTTP ' + str(fetch_rc) + ')' if rate_limited else 'NO'}", flush=True)
    print(f"last_page_path:  {last_path}", flush=True)
    if payload:
        print(f"triage_json:     {triage_out}", flush=True)
        print(f"hit_pages:       {payload.get('hit_pages', [])}", flush=True)
        if payload.get("untrusted_pages"):
            print(f"untrusted_pages: {payload.get('untrusted_pages', [])}", flush=True)
    if rate_limited:
        return fetch_rc
    return triage_rc or fetch_rc


if __name__ == "__main__":
    raise SystemExit(main())
