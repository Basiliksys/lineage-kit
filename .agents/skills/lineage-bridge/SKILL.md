---
name: lineage-bridge
description: Orchestrates Lineage Kit archival scan fetching, bounded HTTP/proxy caching, SQLite persistence, and lossless generation-bridging into data/family.ged. Use when fetching Wikimedia/archival scans, running triage pipelines, or editing cache/DB scripts.
compatibility: Windows 11, Python 3.11+
---

# Lineage Bridge Protocol

Use this workflow when fetching multi-page Ukrainian metric books, confession lists, or census runs and bridging verified generations into `data/family.ged`.

## 1. Safe Archival Fetch & Split-Tunnel Cache

- Use `scripts/wikimedia_fetch.py` or `scripts/wikimedia_fetch_v2.py` for Wikimedia Commons scans with standard thumbnail widths (`960`, `1280`, or `1920`; never `1000` or `1200`) and polite pacing (`--delay 1.2`).
- Use `scripts/archive_proxy_router.py` for geo-blocked Russian archival portals (`PROXY_ARCHIVE_DOMAINS`) while keeping Ukrainian archives, FamilySearch, and Wikimedia `DIRECT`.
- Never override the Chrome `User-Agent` when using `curl_cffi` impersonation; enforce streaming byte caps (`<= 10 MiB`) and stop immediately on HTTP `403` or CAPTCHA markers.
- For all SQLite writes, always combine connection closing and transaction commit: `with contextlib.closing(conn): with conn: ...`.

## 2. Two-Pass Visual Inspection & DB Protection

1. **Pass 1 (Triage):** Run `scripts/omniroute_vision_triage.py` (with `--fallback-ollama qwen3.5:4b`) or `scripts/local_pdf_locator.py` inside `scans/` only. Always verify the village header on the first and last page of a range before batch triage.
2. **Pass 2 (High-Res Verification):** Verify candidate frames via `scripts/gemini_vision_verify.py` (respecting the `$10.30` monthly budget cap) or direct high-res inspection before logging evidence.
3. **Lossless Bridging:** Never edit `data/family.ged` directly for unverified leads. Use `scripts/research_engine.py add-evidence` → `stage` → `gate --all` → `promote <C####> --confirm`.

## 3. Sprint Verification

Before committing or handing off, run:

```powershell
.\.venv\Scripts\python.exe scripts/code_quality_gate.py --dir .
.\.venv\Scripts\python.exe scripts/research_engine.py doctor
.\.venv\Scripts\python.exe -m unittest discover -s scripts -p "test_*.py"
```
