#!/usr/bin/env python3
"""Parallel PinchTab tab probe, montage builder, and batch scan capture.

Replaces slow 1-page-at-a-time browser-subagent clicking (100+ LLM turns) with
parallel PinchTab tab navigation (0 LLM turns) + optional contact-sheet montage
stitching (2x2 / 3x2) so an agent can locate village/year boundaries in 1 turn.

Subcommands:
  health   Check whether PinchTab server is running on 127.0.0.1:9867.
  probe    Open N pages in parallel tabs, capture JPEGs, stitch labeled montages.
  capture  Capture a contiguous target range of pages into scans/<dir>/.
  handoff  Open a URL and pause the tab for manual login/2FA/CAPTCHA completion.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_SERVER = "http://127.0.0.1:9867"
MAX_WORKERS_CAP = 6


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except OSError:
                pass


def find_pinchtab_bin() -> str:
    found = shutil.which("pinchtab")
    if found:
        return found
    return "pinchtab"


def _run_pinchtab(
    args: list[str],
    server: str = "",
    timeout: int = 90,
    session_token: str = "",
) -> subprocess.CompletedProcess[str]:
    cmd = [find_pinchtab_bin()]
    if server:
        cmd.extend(["--server", server])
    cmd.extend(args)
    env = None
    if session_token:
        env = dict(os.environ)
        env["PINCHTAB_SESSION"] = session_token
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )


def _create_agent_session(server: str = "") -> tuple[str, str]:
    """Create an isolated PinchTab agent session. Returns (session_id, session_token) or ('', '')."""
    agent_id = f"probe_{os.getpid()}_{int(time.time() * 1000) % 100000}"
    try:
        r = _run_pinchtab(["session", "create", "--agent-id", agent_id, "--json"], server=server, timeout=10)
        if r.returncode != 0 or not r.stdout.strip():
            return "", ""
        obj = json.loads(r.stdout.strip())
        if isinstance(obj, dict):
            sid = str(obj.get("id") or obj.get("sessionId") or "")
            tok = str(obj.get("token") or obj.get("sessionToken") or sid)
            return sid, tok
    except Exception:  # noqa: BLE001
        pass
    return "", ""


def _revoke_agent_session(session_id: str, server: str = "") -> None:
    if not session_id:
        return
    try:
        _run_pinchtab(["session", "revoke", session_id], server=server, timeout=10)
    except Exception:  # noqa: BLE001
        pass


def _extract_fs_group_id(url: str) -> str:
    m = re.search(r"[?&]groupId=([^&#]+)", url or "")
    return m.group(1) if m else ""


def _is_tab_hijacked(cur_url: str, expected_group: str, film_url: str) -> bool:
    """Detect if another chat navigated this tab away from the target FamilySearch film."""
    if not cur_url:
        return False
    if "familysearch.org/ark:/61903/" in film_url and "familysearch.org/ark:/61903/" not in cur_url:
        return True
    if expected_group:
        got_group = _extract_fs_group_id(cur_url)
        if got_group and got_group != expected_group:
            return True
    return False


def parse_pages_spec(spec: str) -> list[int]:
    """Parse specs like '1,5-7,20' into a deduplicated ordered list of ints."""
    out: list[int] = []
    seen: set[int] = set()
    for part in (spec or "").split(","):
        tok = part.strip()
        if not tok:
            continue
        m_range = re.fullmatch(r"(\d+)\s*-\s*(\d+)", tok)
        if m_range:
            start, end = int(m_range.group(1)), int(m_range.group(2))
            step = 1 if end >= start else -1
            for n in range(start, end + step, step):
                if n not in seen:
                    seen.add(n)
                    out.append(n)
        elif tok.isdigit():
            n = int(tok)
            if n not in seen:
                seen.add(n)
                out.append(n)
        else:
            raise ValueError(f"Invalid page token: {tok!r}")
    return out


def compute_probe_indices(range_spec: str, count: int) -> list[int]:
    """Return evenly spaced integer probe indices across 'start-end'."""
    m = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", range_spec or "")
    if not m:
        raise ValueError(f"Invalid --range value (expected START-END): {range_spec!r}")
    start, end = int(m.group(1)), int(m.group(2))
    if end < start:
        start, end = end, start
    total = end - start + 1
    k = max(1, min(int(count), total))
    if k == 1:
        return [(start + end) // 2]
    indices: list[int] = []
    seen: set[int] = set()
    for i in range(k):
        val = start + round(i * (end - start) / (k - 1))
        if val not in seen:
            seen.add(val)
            indices.append(val)
    return indices


def parse_montage_grid(spec: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*x\s*(\d+)\s*", (spec or "").lower())
    if not m:
        raise ValueError(f"Invalid --montage grid (expected COLSxROWS, e.g. 3x2): {spec!r}")
    cols, rows = int(m.group(1)), int(m.group(2))
    if cols < 1 or rows < 1 or cols * rows > 16:
        raise ValueError(f"Montage grid out of bounds (1..16 tiles): {spec!r}")
    return cols, rows


def build_probe_montages(
    items: list[tuple[str, Path]],
    out_dir: Path,
    cols: int = 3,
    rows: int = 2,
    tile_w: int = 640,
    tile_h: int = 480,
    header_ratio: float = 1.0,
    quality: int = 80,
) -> list[Path]:
    """Stitch captured images into labeled JPEG contact sheets."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    out_dir.mkdir(parents=True, exist_ok=True)
    per_sheet = cols * rows
    ratio = max(0.15, min(1.0, float(header_ratio)))
    font = ImageFont.load_default()
    sheets: list[Path] = []

    for sheet_idx in range(0, len(items), per_sheet):
        chunk = items[sheet_idx : sheet_idx + per_sheet]
        canvas = Image.new("RGB", (cols * tile_w, rows * tile_h), (24, 24, 24))
        draw = ImageDraw.Draw(canvas)
        for pos, (label, img_path) in enumerate(chunk):
            r, c = divmod(pos, cols)
            x0, y0 = c * tile_w, r * tile_h
            if img_path.is_file():
                with Image.open(img_path) as raw:
                    im = ImageOps.exif_transpose(raw).convert("RGB")
                    if ratio < 0.999:
                        im = im.crop((0, 0, im.width, max(1, int(im.height * ratio))))
                    im.thumbnail((tile_w - 8, tile_h - 32), Image.Resampling.LANCZOS)
                    ox = x0 + (tile_w - im.width) // 2
                    oy = y0 + 26 + max(0, (tile_h - 28 - im.height) // 2)
                    canvas.paste(im, (ox, oy))
            draw.rectangle([x0, y0, x0 + tile_w - 1, y0 + 24], fill=(16, 28, 36))
            draw.text((x0 + 8, y0 + 6), label, fill=(248, 224, 128), font=font)
            draw.rectangle([x0, y0, x0 + tile_w - 1, y0 + tile_h - 1], outline=(72, 72, 72), width=1)
        out_path = out_dir / f"montage_{(sheet_idx // per_sheet) + 1:03d}.jpg"
        canvas.save(out_path, format="JPEG", quality=quality, optimize=True)
        sheets.append(out_path)
    return sheets


def _extract_tab_id(stdout: str) -> str:
    txt = (stdout or "").strip()
    if not txt:
        return ""
    # --print-tab-id prints the bare tab ID on the last non-empty line
    last = txt.splitlines()[-1].strip()
    if last.startswith("{"):
        try:
            obj = json.loads(txt)
            return str(obj.get("tabId") or obj.get("id") or "")
        except json.JSONDecodeError:
            return ""
    return last


def _capture_one_url(
    label: str,
    url: str,
    out_file: Path,
    server: str,
    nav_timeout_s: int,
    wait_ms: int,
    delay_ms: int,
    quality: int,
    scale: float,
    block_ads: bool,
) -> dict[str, Any]:
    t0 = time.monotonic()
    tab_id = ""
    result: dict[str, Any] = {"label": label, "url": url, "file": str(out_file), "ok": False}
    try:
        nav_args = ["nav", url, "--new-tab", "--print-tab-id", "--timeout", str(nav_timeout_s)]
        if block_ads:
            nav_args.extend(["--block-ads", "--dismiss-banners"])
        r_nav = _run_pinchtab(nav_args, server=server, timeout=nav_timeout_s + 20)
        if r_nav.returncode != 0:
            result["error"] = (r_nav.stderr or r_nav.stdout or "nav failed").strip()[:300]
            return result
        tab_id = _extract_tab_id(r_nav.stdout)
        if not tab_id:
            result["error"] = f"no tab_id returned from nav: {r_nav.stdout[:200]}"
            return result

        if wait_ms > 0:
            _run_pinchtab(
                ["wait", "--tab", tab_id, "--load", "networkidle", "--timeout", str(min(30000, wait_ms))],
                server=server,
                timeout=max(15, wait_ms // 1000 + 10),
            )
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)

        out_file.parent.mkdir(parents=True, exist_ok=True)
        shot_args = ["screenshot", "--tab", tab_id, "-o", str(out_file), "--format", "jpeg", "-q", str(quality)]
        if scale and abs(scale - 1.0) > 1e-3:
            shot_args.extend(["--scale", str(scale)])
        r_shot = _run_pinchtab(shot_args, server=server, timeout=45)
        if r_shot.returncode != 0 or not out_file.is_file():
            result["error"] = (r_shot.stderr or r_shot.stdout or "screenshot failed").strip()[:300]
            return result

        result["ok"] = True
        result["bytes"] = out_file.stat().st_size
        return result
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)[:300]
        return result
    finally:
        result["elapsed_s"] = round(time.monotonic() - t0, 2)
        if tab_id:
            try:
                _run_pinchtab(["close", tab_id], server=server, timeout=15)
            except Exception:  # noqa: BLE001
                pass


def _resolve_targets(args: argparse.Namespace, is_probe: bool) -> list[tuple[str, str, str]]:
    """Return list of (label, filename_stem, url)."""
    if getattr(args, "urls_file", None):
        lines = [
            ln.strip()
            for ln in Path(args.urls_file).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        return [(f"#{i + 1:04d}", f"page_{i + 1:04d}", u) for i, u in enumerate(lines)]

    tpl = args.url_template
    if not tpl or "{n}" not in tpl:
        raise ValueError("--url-template must include '{n}' placeholder (or pass --urls-file).")

    if args.pages:
        indices = parse_pages_spec(args.pages)
    elif args.range:
        if is_probe:
            indices = compute_probe_indices(args.range, args.count)
        else:
            indices = parse_pages_spec(args.range)
    else:
        raise ValueError("Provide --pages, --range, or --urls-file.")

    prefix = "probe" if is_probe else "page"
    return [(f"#{n:04d}", f"{prefix}_{n:04d}", tpl.replace("{n}", str(n))) for n in indices]


def _find_fs_page_input_ref(snap_text: str) -> str:
    """Locate the FamilySearch ARK viewer page-number input ref (e.g. 'e18') from `pinchtab snap`."""
    candidates: list[tuple[int, str]] = []
    for raw in (snap_text or "").splitlines():
        line = raw.strip()
        m_ref = re.match(r"^(e\d+)\b", line)
        if not m_ref:
            continue
        ref = m_ref.group(1)
        low = line.lower()
        if "enter number" in low:
            candidates.append((0, ref))
        elif ("textbox" in low or "spinbutton" in low or "input" in low) and any(
            k in low for k in ("image", "page", "номер", "сторін", "frame", "go to")
        ):
            candidates.append((1, ref))
    if not candidates:
        return ""
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def _find_fs_current_page(snap_text: str) -> int | None:
    """Parse current 1-based image number from FamilySearch viewer `pinchtab snap`."""
    m = re.search(r'image\s+"Image\s+(\d+)\s+of\s+\d+"', snap_text or "", re.I)
    if m:
        return int(m.group(1))
    m2 = re.search(r'Enter number"\s+val="(\d+)"', snap_text or "", re.I)
    if m2:
        return int(m2.group(1))
    return None


def _find_fs_info_close_ref(snap_text: str) -> str:
    """Locate the Close button belonging to FamilySearch's right-hand 'Information' panel."""
    lines = (snap_text or "").splitlines()
    for i, raw in enumerate(lines):
        if re.search(r'heading\s+"Information"', raw, re.I):
            for nxt in lines[i + 1 : i + 5]:
                m = re.match(r"^\s*(e\d+)\s*:\s*button\s+\"Close\"", nxt, re.I)
                if m:
                    return m.group(1)
    return ""


def _find_fs_zoom_in_ref(snap_text: str) -> str:
    """Locate the 'Zoom In' button ref in the FamilySearch ARK viewer."""
    for raw in (snap_text or "").splitlines():
        m = re.match(r"^\s*(e\d+)\s*:\s*button\s+\"Zoom In\"", raw, re.I)
        if m:
            return m.group(1)
    return ""


def _poll_url_change(
    tab_id: str,
    prev_url: str,
    server: str,
    max_wait_ms: int = 5000,
    interval_ms: int = 350,
) -> str:
    """Poll tab URL until it changes from prev_url or max_wait_ms expires."""
    deadline = time.monotonic() + max(0.3, max_wait_ms / 1000.0)
    last_url = prev_url
    while time.monotonic() < deadline:
        r = _run_pinchtab(["url", "--tab", tab_id], server=server, timeout=15)
        if r.returncode == 0:
            cur = (r.stdout or "").strip()
            if cur:
                last_url = cur
                if prev_url and cur != prev_url:
                    return cur
        time.sleep(max(0.1, interval_ms / 1000.0))
    return last_url


def _fs_jump_to_page(tab_id: str, input_ref: str, target_page: int, server: str) -> tuple[bool, str]:
    """Run React-compatible keyboard sequence to jump to target_page. Uses focus first to avoid occluded click."""
    r_focus = _run_pinchtab(["focus", input_ref, "--tab", tab_id], server=server, timeout=15)
    if r_focus.returncode != 0:
        r_click = _run_pinchtab(["click", input_ref, "--tab", tab_id], server=server, timeout=15)
        if r_click.returncode != 0:
            err = (r_click.stderr or r_click.stdout or r_focus.stderr or "focus/click failed").strip()[:200]
            return False, err
    for step_args in (
        ["press", input_ref, "Ctrl+A", "--tab", tab_id],
        ["press", input_ref, "Backspace", "--tab", tab_id],
        ["type", input_ref, str(target_page), "--tab", tab_id],
        ["press", input_ref, "Enter", "--tab", tab_id],
    ):
        r = _run_pinchtab(step_args, server=server, timeout=20)
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "key step failed").strip()[:200]
            return False, err
    return True, ""


def _open_fs_viewer_tab(
    film_url: str,
    server: str,
    nav_timeout_s: int,
    block_ads: bool,
    fs_zoom: int,
    keep_info_panel: bool,
    session_token: str = "",
) -> tuple[str, str, str]:
    """Open a fresh 1920x1200 FamilySearch ARK viewer tab and close Info panel. Returns (tab_id, snap_text, error)."""
    nav_args = ["nav", film_url, "--new-tab", "--print-tab-id", "--timeout", str(nav_timeout_s)]
    if block_ads:
        nav_args.extend(["--block-ads", "--dismiss-banners"])
    r_nav = _run_pinchtab(nav_args, server=server, timeout=nav_timeout_s + 20, session_token=session_token)
    if r_nav.returncode != 0:
        return "", "", (r_nav.stderr or r_nav.stdout or "nav failed").strip()[:300]
    tab_id = _extract_tab_id(r_nav.stdout)
    if not tab_id:
        return "", "", "no tab_id"

    _run_pinchtab(["set", "viewport", "1920", "1200", "--tab", tab_id], server=server, timeout=15, session_token=session_token)
    time.sleep(1.5)

    r_snap = _run_pinchtab(["snap", "--tab", tab_id], server=server, timeout=30, session_token=session_token)
    snap_text = r_snap.stdout if r_snap.returncode == 0 else ""
    input_ref = _find_fs_page_input_ref(snap_text)
    if not input_ref:
        time.sleep(3.0)
        r_snap = _run_pinchtab(["snap", "--tab", tab_id], server=server, timeout=30, session_token=session_token)
        snap_text = r_snap.stdout if r_snap.returncode == 0 else ""
        input_ref = _find_fs_page_input_ref(snap_text)
    if not input_ref:
        return tab_id, "", "Could not find FamilySearch 'Enter number' input ref in snap"

    if not keep_info_panel:
        close_ref = _find_fs_info_close_ref(snap_text)
        if close_ref:
            _run_pinchtab(["click", close_ref, "--tab", tab_id], server=server, timeout=15, session_token=session_token)
            time.sleep(0.3)
            r_snap = _run_pinchtab(["snap", "--tab", tab_id], server=server, timeout=30, session_token=session_token)
            snap_text = r_snap.stdout if r_snap.returncode == 0 else snap_text

    for _ in range(max(0, int(fs_zoom))):
        zoom_ref = _find_fs_zoom_in_ref(snap_text)
        if not zoom_ref:
            break
        _run_pinchtab(["click", zoom_ref, "--tab", tab_id], server=server, timeout=15, session_token=session_token)
        time.sleep(0.25)

    return tab_id, snap_text, ""


def _capture_fs_chunk(
    film_url: str,
    pages: list[int],
    out_dir: Path,
    prefix: str,
    server: str,
    nav_timeout_s: int,
    wait_ms: int,
    delay_ms: int,
    quality: int,
    scale: float,
    block_ads: bool,
    fs_zoom: int = 1,
    keep_info_panel: bool = False,
    session_token: str = "",
) -> list[dict[str, Any]]:
    """Open one isolated FamilySearch ARK viewer tab (1920x1200) and jump via fresh-snap keyboard events."""
    results: list[dict[str, Any]] = []
    expected_group = _extract_fs_group_id(film_url)
    tab_id = ""
    try:
        tab_id, snap_text, open_err = _open_fs_viewer_tab(
            film_url, server, nav_timeout_s, block_ads, fs_zoom, keep_info_panel, session_token=session_token
        )
        if open_err:
            return [{"label": f"#{n:04d}", "page": n, "url": film_url, "ok": False, "error": open_err} for n in pages]

        for n in pages:
            t0 = time.monotonic()
            out_file = out_dir / f"{prefix}_{n:04d}.jpg"
            rec: dict[str, Any] = {
                "label": f"#{n:04d}",
                "page": n,
                "url": film_url,
                "file": str(out_file),
                "ok": False,
                "verified": False,
            }
            try:
                r_prev = _run_pinchtab(["url", "--tab", tab_id], server=server, timeout=15, session_token=session_token)
                prev_url = (r_prev.stdout or "").strip() if r_prev.returncode == 0 else ""

                # Detect cross-chat tab hijack BEFORE jumping and auto-heal in a brand-new tab
                if _is_tab_hijacked(prev_url, expected_group, film_url):
                    try:
                        _run_pinchtab(["close", tab_id], server=server, timeout=10, session_token=session_token)
                    except Exception:  # noqa: BLE001
                        pass
                    tab_id, snap_text, heal_err = _open_fs_viewer_tab(
                        film_url, server, nav_timeout_s, block_ads, fs_zoom, keep_info_panel, session_token=session_token
                    )
                    if heal_err:
                        rec["error"] = f"collision recovery failed: {heal_err}"
                        continue
                    rec["recovered_collision"] = True
                    prev_url = film_url

                # Always take a fresh snap before jumping to clear ActionGuard 409 navigation_changed/vocab_superseded
                r_snap = _run_pinchtab(["snap", "--tab", tab_id], server=server, timeout=30, session_token=session_token)
                snap_text = r_snap.stdout if r_snap.returncode == 0 else ""
                cur_page = _find_fs_current_page(snap_text)
                input_ref = _find_fs_page_input_ref(snap_text)
                cur_url = prev_url

                if cur_page == n:
                    rec["changed"] = False
                    rec["verified"] = True
                else:
                    for attempt in range(2):
                        if not input_ref:
                            r_snap = _run_pinchtab(["snap", "--tab", tab_id], server=server, timeout=30, session_token=session_token)
                            snap_text = r_snap.stdout if r_snap.returncode == 0 else ""
                            input_ref = _find_fs_page_input_ref(snap_text)
                        if not input_ref:
                            rec["error"] = "Missing 'Enter number' input ref"
                            break
                        ok_jump, jump_err = _fs_jump_to_page(tab_id, input_ref, n, server)
                        if not ok_jump:
                            rec["error"] = jump_err
                            if attempt == 0:
                                input_ref = ""
                                time.sleep(0.6)
                                continue
                            break
                        cur_url = _poll_url_change(
                            tab_id,
                            prev_url,
                            server,
                            max_wait_ms=min(6000, max(1500, wait_ms)),
                            interval_ms=350,
                        )
                        if delay_ms > 0:
                            time.sleep(delay_ms / 1000.0)
                        r_vsnap = _run_pinchtab(["snap", "--tab", tab_id], server=server, timeout=30, session_token=session_token)
                        vsnap_text = r_vsnap.stdout if r_vsnap.returncode == 0 else ""
                        landed = _find_fs_current_page(vsnap_text)
                        rec["landed_page"] = landed
                        rec["verified"] = (landed == n)
                        if rec["verified"]:
                            rec.pop("error", None)
                            break
                        if attempt == 0:
                            prev_url = cur_url
                            input_ref = _find_fs_page_input_ref(vsnap_text)

                    rec["changed"] = bool(cur_url and prev_url and cur_url != prev_url)

                # Never save a polluted screenshot if another chat hijacked the tab during the jump
                if _is_tab_hijacked(cur_url, expected_group, film_url):
                    rec["error"] = f"tab hijacked mid-jump (got {cur_url[:120]}) — skipped polluted screenshot"
                    continue

                rec["url"] = cur_url or film_url
                out_file.parent.mkdir(parents=True, exist_ok=True)
                shot_args = ["screenshot", "--tab", tab_id, "-o", str(out_file), "--format", "jpeg", "-q", str(quality)]
                if scale and abs(scale - 1.0) > 1e-3:
                    shot_args.extend(["--scale", str(scale)])
                r_shot = _run_pinchtab(shot_args, server=server, timeout=45, session_token=session_token)
                if r_shot.returncode != 0 or not out_file.is_file():
                    rec["error"] = (r_shot.stderr or r_shot.stdout or "screenshot failed").strip()[:300]
                else:
                    rec["ok"] = True
                    rec["bytes"] = out_file.stat().st_size
            except Exception as exc:  # noqa: BLE001
                rec["error"] = str(exc)[:300]
            finally:
                rec["elapsed_s"] = round(time.monotonic() - t0, 2)
                results.append(rec)
        return results
    finally:
        if tab_id:
            try:
                _run_pinchtab(["close", tab_id], server=server, timeout=15, session_token=session_token)
            except Exception:  # noqa: BLE001
                pass


def _resolve_fs_pages(args: argparse.Namespace, is_probe: bool) -> list[int]:
    if args.pages:
        return parse_pages_spec(args.pages)
    if args.range:
        return compute_probe_indices(args.range, args.count) if is_probe else parse_pages_spec(args.range)
    raise ValueError("Provide --pages or --range when using --fs-url.")


def _run_batch(args: argparse.Namespace, is_probe: bool) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(MAX_WORKERS_CAP, int(args.workers)))
    prefix = "probe" if is_probe else "page"
    t0 = time.monotonic()

    results: list[dict[str, Any]] = []
    sess_id, sess_tok = _create_agent_session(args.server)
    try:
        if getattr(args, "fs_url", ""):
            indices = _resolve_fs_pages(args, is_probe=is_probe)
            n_workers = min(workers, len(indices))
            chunks: list[list[int]] = [[] for _ in range(n_workers)]
            for i, p in enumerate(indices):
                chunks[i % n_workers].append(p)
            with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as ex:
                futs = [
                    ex.submit(
                        _capture_fs_chunk,
                        args.fs_url,
                        chunk,
                        out_dir,
                        prefix,
                        args.server,
                        int(args.nav_timeout),
                        int(args.wait_ms),
                        int(args.delay_ms),
                        int(args.quality),
                        float(args.scale),
                        not bool(args.no_block_ads),
                        int(args.fs_zoom),
                        bool(args.keep_info_panel),
                        sess_tok,
                    )
                    for chunk in chunks
                    if chunk
                ]
                for f in futs:
                    results.extend(f.result())
            results.sort(key=lambda r: int(r.get("page", 0)))
        else:
            targets = _resolve_targets(args, is_probe=is_probe)
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [
                    ex.submit(
                        _capture_one_url,
                        label,
                        url,
                        out_dir / f"{stem}.jpg",
                        args.server,
                        int(args.nav_timeout),
                        int(args.wait_ms),
                        int(args.delay_ms),
                        int(args.quality),
                        float(args.scale),
                        not bool(args.no_block_ads),
                    )
                    for label, stem, url in targets
                ]
                for f in futs:
                    results.append(f.result())
    finally:
        _revoke_agent_session(sess_id, args.server)

    ok_items = [(r["label"], Path(r["file"])) for r in results if r.get("ok")]
    montages: list[str] = []
    if is_probe and args.montage and ok_items:
        cols, rows = parse_montage_grid(args.montage)
        sheets = build_probe_montages(
            ok_items,
            out_dir,
            cols=cols,
            rows=rows,
            header_ratio=float(args.header_ratio),
            quality=min(85, int(args.quality)),
        )
        montages = [str(p) for p in sheets]

    manifest = {
        "mode": "probe" if is_probe else "capture",
        "total": len(results),
        "succeeded": len(ok_items),
        "failed": len(results) - len(ok_items),
        "workers": workers,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "montages": montages,
        "items": results,
    }
    manifest_name = "probe_manifest.json" if is_probe else "capture_manifest.json"
    manifest_path = out_dir / manifest_name
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[{'OK' if manifest['failed'] == 0 else 'WARN'}] {manifest['mode']}: "
        f"{manifest['succeeded']}/{manifest['total']} captured in {manifest['elapsed_s']}s "
        f"(workers={workers}) -> {manifest_path}"
    )
    if montages:
        print("Montages:", ", ".join(montages))
    return 0 if manifest["succeeded"] > 0 else 1


def cmd_health(args: argparse.Namespace) -> int:
    r = _run_pinchtab(["health"], server=args.server, timeout=10)
    if r.returncode == 0:
        print(f"[OK] PinchTab healthy ({args.server or DEFAULT_SERVER}): {r.stdout.strip()}")
        return 0
    print(f"[FAIL] PinchTab unreachable ({args.server or DEFAULT_SERVER}). Start with start_pinchtab.cmd.")
    if r.stderr.strip():
        print(r.stderr.strip()[:300], file=sys.stderr)
    return 1


def cmd_handoff(args: argparse.Namespace) -> int:
    r_nav = _run_pinchtab(["nav", args.url, "--new-tab", "--print-tab-id"], server=args.server, timeout=45)
    if r_nav.returncode != 0:
        print(f"[FAIL] Could not open tab: {(r_nav.stderr or r_nav.stdout).strip()[:300]}", file=sys.stderr)
        return 1
    tab_id = _extract_tab_id(r_nav.stdout)
    r_ho = _run_pinchtab(["handoff", tab_id], server=args.server, timeout=20)
    print(f"[HANDOFF] tab={tab_id} url={args.url}")
    if r_ho.stdout.strip():
        print(r_ho.stdout.strip())
    print(f"Complete login/2FA in Chrome, then run: pinchtab resume {tab_id}")
    return r_ho.returncode


def _add_batch_flags(p: argparse.ArgumentParser, is_probe: bool) -> None:
    p.add_argument("--fs-url", default="", help="FamilySearch ARK viewer URL (jumps via real keyboard input)")
    p.add_argument("--url-template", default="", help="URL containing '{n}', e.g. '...&imageIndex={n}'")
    p.add_argument("--urls-file", default="", help="Text file with one URL per line")
    p.add_argument("--pages", default="", help="Explicit page spec, e.g. '1,50,100-105'")
    p.add_argument("--range", default="", help="Range spec START-END, e.g. '1-300'")
    if is_probe:
        p.add_argument("--count", type=int, default=6, help="Number of evenly spaced probe points for --range")
        p.add_argument("--montage", default="3x2", help="Contact-sheet grid COLSxROWS (empty to disable)")
        p.add_argument("--header-ratio", type=float, default=1.0, help="Top crop ratio (0.15..1.0) for montage tiles")
    p.add_argument("--out", required=True, help="Output directory (e.g. scans/fs_probe)")
    p.add_argument("--workers", type=int, default=4, help="Parallel PinchTab tabs (1..6)")
    p.add_argument("--nav-timeout", type=int, default=45, help="Per-tab navigation timeout in seconds")
    p.add_argument("--wait-ms", type=int, default=5000, help="URL-change / networkidle wait in ms (0 to skip)")
    p.add_argument("--delay-ms", type=int, default=1500, help="Extra post-load render delay in ms")
    p.add_argument("--fs-zoom", type=int, default=1, help="Click 'Zoom In' N times in FamilySearch ARK viewer")
    p.add_argument("--keep-info-panel", action="store_true", help="Do not auto-close FamilySearch 'Information' panel")
    p.add_argument("--quality", type=int, default=78, help="JPEG screenshot quality (1..100)")
    p.add_argument("--scale", type=float, default=1.0, help="Screenshot scale factor (e.g. 0.75)")
    p.add_argument("--no-block-ads", action="store_true", help="Disable --block-ads / --dismiss-banners")
    p.add_argument("--server", default="", help="Override PinchTab server URL")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    ph = sub.add_parser("health", help="Check PinchTab server health")
    ph.add_argument("--server", default="")
    ph.set_defaults(func=cmd_health)

    pp = sub.add_parser("probe", help="Parallel binary/grid probe across tabs + montage sheet")
    _add_batch_flags(pp, is_probe=True)
    pp.set_defaults(func=lambda a: _run_batch(a, is_probe=True))

    pc = sub.add_parser("capture", help="Batch capture contiguous target pages into scans/")
    _add_batch_flags(pc, is_probe=False)
    pc.set_defaults(func=lambda a: _run_batch(a, is_probe=False))

    pho = sub.add_parser("handoff", help="Open URL and pause tab for manual login/2FA")
    pho.add_argument("--url", required=True)
    pho.add_argument("--server", default="")
    pho.set_defaults(func=cmd_handoff)

    return p


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
