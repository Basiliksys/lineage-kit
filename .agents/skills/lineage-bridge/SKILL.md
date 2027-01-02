---
name: lineage-bridge
description: Archival scan fetching, split-tunnel proxy caching, SQLite WAL safety, and 2-stage bridging into data/family.ged.
compatibility: Windows 11, Python 3.11+
---
# Lineage Bridge Protocol
- **Fetch & Proxy:** `wikimedia_fetch_v2.py` with `--width 1280` (`960`/`1280`/`1920`, never `1000`/`1200`) and `--delay 1.2`. Use `archive_proxy_router.py` for geo-blocked portals (`PROXY_ARCHIVE_DOMAINS`), keeping UA archives/FamilySearch/Wikimedia `DIRECT`. Never override Chrome UA on `curl_cffi`; cap streams `<=10 MiB`; stop on HTTP `403`/CAPTCHA. SQLite writes: `with contextlib.closing(conn): with conn: ...`.
- **2-Pass Vision:** Pass 1 = `omniroute_vision_triage.py` (`--montage 2x2` for headers/triage; verify village header on first & last page; local Ollama is DISABLED — on `exit code 3`, hand `remaining_pages` to Antigravity). Pass 2 = `gemini_vision_verify.py` (`$10/mo` cap, `--max-output-tokens 600`).
- **Bridging:** Never edit `data/family.ged` directly for unverified leads. Use `research_engine.py add-evidence -> stage -> gate --all -> promote <C####> --confirm`.
- **QA:** Run `.\.venv\Scripts\python.exe scripts/run_parallel_tests.py`.
