---
name: lineage-bridge
description: Fast archival scan triage (Wikimedia Commons fetch + contact-strip montage) and lossless generation-bridging protocol for the Lineage Ukrainian genealogy workspace.
---

# Lineage Bridge Protocol

Use this workflow when scanning multi-page Ukrainian metric books, confession lists, or census runs and bridging generations back into `data/family.ged`.

## 1. Fetch + Contact Strips (4–5× fewer tokens)

Use `scripts/wikimedia_fetch.py` instead of one-off download scripts:

```powershell
.\.venv\Scripts\python.exe scripts/wikimedia_fetch.py list
.\.venv\Scripts\python.exe scripts/wikimedia_fetch.py info --alias dahmo-6779
.\.venv\Scripts\python.exe scripts/wikimedia_fetch.py fetch --alias dahmo-6779 --first 1 --last 12 --montage
```

- Default `--montage` builds numbered strips via `scripts/wikimedia_fetch.py` / `scripts/preprocess_scan.py` to build numbered strips under `<out>/montage/` (`--box 0.15,0.08,0.60,0.96 --per-sheet 6 --contrast 1.15`).
- Always use standard Wikimedia thumbnail widths (`--width 1280`, or `960`/`1920`; **never** `1000` or `1200`, which return HTTP `400`).
- Always respect Wikimedia Commons pacing (`--delay 1.2`, 1 retry on timeout/5xx, stop immediately on HTTP `403`/`429`).

## 1b. Local PDF / Ollama & OmniRoute Triage + `scans/HANDOFF.md`

When working in **OpenCode** (`omniroute/free-auto` default, or `ollama/qwen3.5-4b-opt` offline), operate **only inside `scans/`**:

1. **Village-header-first rule:** Check the TOC (`Оглавленіє` / `Реєстр`) and verify the actual village title on the **first and last page** of the chosen range before batch triage.
2. **Local PDF scan (zero API limits):**
   ```powershell
   .\.venv\Scripts\python.exe scripts/local_pdf_locator.py info --pdf "<FILE.pdf>"
   .\.venv\Scripts\python.exe scripts/local_pdf_locator.py render --pdf "<FILE.pdf>" --first 1 --last 10 --out-dir "scans/<dir>/toc" --width 1400
   .\.venv\Scripts\python.exe scripts/local_pdf_locator.py scan --pdf "<FILE.pdf>" --first <F> --last <L> --backend ollama --model qwen3.5:4b --out-json "scans/<dir>/triage.json"
   ```
   - Always use full vision models (`qwen3.5:4b` or `gemma4:e4b`). **Never** use `-opt` variants (`qwen3.5-4b-opt`, `gemma4-e4b-opt`) for image scans — they lack vision.
3. **OmniRoute vision triage:** Keep batches `<=25` pages (`--workers 3`). Never trust `[UNTRUSTED]` `command-a-vision-07-2025` results — list them separately or re-scan locally with `qwen3.5:4b`.
4. **DB protection & handoff:** OpenCode must **NEVER** edit `data/family.ged`, `data/evidence.jsonl`, `data/candidates.json`, or `data/frontier_queue.json` directly. Write a concise summary into `scans/HANDOFF.md` (call number, verified village & page range, hit page numbers + scan paths, any `[UNTRUSTED]` pages, raw quotes) for Antigravity's final `high`-res audit.

## 2. Two-Pass Visual Inspection

1. **Pass 1 (`medium`):** Read generated contact strips (`montage/strip-*.jpg`) in parallel to locate target surnames and historical variants (`Коваленко/Коваленковъ`, `Мельник/Мельникъ`, `Білий/Бѣлый`).
2. **Pass 2 (`high`):** Re-read **only candidate frames** (`page_XXXX.jpg`) at `MediaResolution: "high"` to verify exact letters, household №, male/female entry №, patronymics, ages, and implied birth years. Never trust a surname from a strip alone (e.g., `Сокурій` vs `Мельник`).

## 3. Strict Lossless Bridging (Never Edit `family.ged` Directly)

1. Log every confirmed household/act with exact quote and call number via `research_engine.py add-evidence` (omit `--old-date` if only a year is known; share one `--group` per archival volume).
2. Cross-check **patronymic, age/birth window, village/parish, and independence group** before proposing a link to an existing `@I#@` person.
3. Stage promising links in `data/candidates.json` (`research_engine.py stage`) and run `gate --all`.
4. Merge into `data/family.ged` **only** via `promote <C####> --confirm` after explicit user approval.

## 4. Sprint Checkpoint

At the end of every sprint, run in one PowerShell call (check `$LASTEXITCODE`):

```powershell
.\.venv\Scripts\python.exe scripts/research_engine.py log-scope ...
.\.venv\Scripts\python.exe scripts/research_engine.py checkpoint
.\.venv\Scripts\python.exe scripts/research_engine.py doctor
.\.venv\Scripts\python.exe -m unittest scripts/test_pipeline.py
```
