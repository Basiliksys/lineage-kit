# Genealogy Research Workspace Rules (`AGENTS.md`)

- **Canonical tree:** `data/family.ged` (GEDCOM 5.5.1, UTF-8). Always validate changes after editing using:
  ```powershell
  .\.venv\Scripts\python.exe scripts/gedcom_tools.py validate data/family.ged
  ```
- **GEDCOM naming convention:** Record women's maiden/birth surname in the primary `1 NAME` tag (`2 TYPE birth`) and married surname in a secondary `1 NAME` tag (`2 TYPE married`).
- **Biographical richness:** Always preserve occupation (`OCCU`), social estate (`CAST`), religion (`RELI`), education/literacy (`EDUC`), military service (`MILT`), cause of death (`CAUS`), and notable archival context (`EVEN`/`NOTE`) in staged payloads and `data/family.ged` whenever present in sources.
- **Privacy:** Redact living relatives' dates, addresses, and IDs in any shared exports or HTML atlases. Generate redacted copies via:
  ```powershell
  .\.venv\Scripts\python.exe scripts/gedcom_tools.py redact data/family.ged exports/family_public.ged
  ```
  (Auto-detects living persons by absence of a `DEAT` tag unless born more than 105 years ago.)
- **Interactive HTML tree:** After any edit to `data/family.ged`, regenerate both interactive offline trees via:
  ```powershell
  .\.venv\Scripts\python.exe scripts/build_tree.py
  ```
  This updates `exports/family_tree_private.html` (full local view with all details on click) and `exports/family_tree_public.html` (redacted shareable view).
- **Calendar handling:** Flag and convert Julian (Old Style / ст. ст.) vs. Gregorian (New Style / н. ст.) dates for pre-1918 church/metric records (+11 days in 18th c., +12 days in 19th c., +13 days in 20th c. before Feb 1918). Helper:
  ```powershell
  .\.venv\Scripts\python.exe scripts/gedcom_tools.py date 1895-05-10 --to-gregorian
  ```
- **Evidence hygiene:** Separate direct record facts from inferences. Always cite repository, fond, opys, sprava, and folio/arkush (`ф., оп., спр., арк.`). Transcribe archival entries using `sources/templates/metric_record.md` and save raw scans inside the matching folder under `scans/` (`DAViO/`, `CDIAK/`, `DAKO/`, `DAK/`, `FamilySearch/`, `family_archive/`).
- **Target archives & portals to check first:**
  - **FamilySearch** (digitized Ukrainian metric books & revision lists)
  - **State Archives:**
    - **ДАВіО** (State Archive of Vinnytsia Oblast)
    - **ЦДІАК** (Central State Historical Archive of Ukraine, Kyiv)
    - **ДАКО** (State Archive of Kyiv Oblast)
    - **ДАК** (State Archive of Kyiv City)
- **Spelling variants & patronymics:** Always note historical spelling variants (e.g., *Миргород* / *Миргородъ* або *Канів* / *Каневъ*) and patronymics in `data/gazetteer_and_variants.md`, and log every search (positive, negative, or pending) in `data/research_log.md`.

## Research Algorithm & Token Hygiene
Follow [docs/RESEARCH_ALGORITHM.md](docs/RESEARCH_ALGORITHM.md) for both Antigravity (OmniRoute) and OpenCode (GedcomMCP):
- **Always start a sprint with a compact brief** (do not load the full `family.ged` or `research_log.md` into context unnecessarily):
  ```powershell
  .\.venv\Scripts\python.exe scripts/research_engine.py brief --lead L001
  ```
- **Filter raw HTML outside the LLM** via `scripts/research_engine.py filter-html` before extraction.
- **Two-stage lossless staging:** Never write unverified web/OCR leads directly into `data/family.ged`. Log primary quotes in `data/evidence.jsonl` (`add-evidence`), stage candidates in `data/candidates.json` (`stage`), run `gate --all`, and merge into `data/family.ged` ONLY via `promote <C####> --confirm` after user approval.
- **OmniRoute-first division of labor (keep prompt compression `off`):**
  - **OmniRoute handles ALL heavy work** (`http://127.0.0.1:20128` / `omniroute_omniroute` MCP):
    - *Search & fetch:* `omniroute_web_search` (`max_results <= 10`) and `omniroute_web_fetch` (plus local `%OBSCURA_EXE%` for non-Leaflet JS SPAs).
    - *Vision / OCR triage:* `free-vision` (`scripts/omniroute_vision_triage.py`).
    - *Reasoning, strategy, homonym/conflict & GPS analysis:* `omniroute_route_request(combo="free-reasoning", ...)` (`command-a-reasoning-08-2025` → `command-a-03-2025` → `gemma-4-31b-it:free` → `openai/gpt-oss-120b`); `free-fast` / `free-local` for JSON extraction; `free-coding` for helper scripts.
  - **Antigravity handles ONLY top-level verification & auditing:**
    - **Stateless high-res scan verification (quota-saving rule):** Instead of loading raw `.jpg` scans directly into Antigravity chat, run `scripts/gemini_vision_verify.py` (1 scan = 1 Gemini Developer API request, no chat history) using the benchmarked default `--model gemini-4-neon --thinking-level low` (`~$0.03/scan`, monthly budget cap **`$10.00 ± $0.30`**, hard stop at **`$10.30`** tracked in `data/gemini_spend_ledger.jsonl`):
      ```powershell
      .\.venv\Scripts\python.exe scripts/gemini_vision_verify.py --from-triage "<DIR>/triage.json" --targets "<SURNAMES>" --model gemini-4-neon --thinking-level low --out-json "<DIR>/verified.json" --out-md "<DIR>/verified.md"
      ```
      Antigravity reads **only** `<DIR>/verified.md` (or `<DIR>/verified.json`), performs GPS/chronology audit, and executes `add-evidence` / `stage` / `gate`. Once the monthly spend reaches `$10.30` (exit code `2`), Antigravity resumes direct high-res `.jpg` verification until the next month. Opening an original `.jpg` directly before the cap is reserved strictly for flagged hits, `confidence == "low"` entries, or conflicting sources.
    - Critical GPS/chronology/hallucination audit of `free-reasoning` conclusions against `data/evidence.jsonl` and `data/research_log.md` before staging or promoting.
    - **OmniRoute Busy Fallback → Antigravity Direct Triage:** If `scripts/omniroute_vision_triage.py` exits with code `3` (`handoff_to_antigravity: true` in `<DIR>/triage.json` or `headers.json`) or OmniRoute/local Ollama is stalled/busy (`>=45s` per page × 2 consecutive pages, HTTP `429`/`502`/`503`/`504`, or timeout), Antigravity **takes over triage directly** on `remaining_pages` instead of waiting:
      - `<= 5` pages (or `<150k`-token session): inspect directly via `read_file` with `ImageOptions(MediaResolution="low"|"medium")` (or `scripts/scan_montage.py`), then re-read **only** hit pages at `high` resolution.
      - `> 5` pages (or `>150k`-token session): delegate visual triage batches (5–10 pages) to a read-only subagent (`invoke_subagent`) returning **text-only** JSON hits/page numbers, then Antigravity verifies only hit pages at `high` resolution.
      - Save/merge results back into `<DIR>/triage.json` or `<DIR>/headers.json` (`model_used: "antigravity-direct"`).
    - Local file edits, `gedcom_tools.py validate`, `research_engine.py checkpoint`/`doctor`, `unittest`, and `ntfy.sh` alerts.
  - Never send private living-person data or secrets to OmniRoute.
- **Checkpoint every sprint:** Record verified coverage via `log-scope`, sync Markdown log via `sync-log`, and rebuild HTML trees via `scripts/build_tree.py`.

## OpenCode + Local Ollama / OmniRoute Triage Protocol
- **Work area & DB protection:** OpenCode (`omniroute/free-auto` default, or `ollama/qwen3.5-4b-opt` offline) works **only** inside `scans/` (fetching, rendering, triaging, and writing `scans/HANDOFF.md`). OpenCode **must NEVER edit** `data/family.ged`, `data/evidence.jsonl`, `data/candidates.json`, or `data/frontier_queue.json` directly — Antigravity handles final `high`-res verification, `add-evidence`/`log-scope`/`stage`/`promote`, `checkpoint`, `export_notebooklm.py`, `test_pipeline.py`, and `git commit`/`git push`.
- **Village-header-first rule:** Always check the TOC (`Оглавленіє` / `Реєстр`) and verify the actual village title on the **first and last page** of the chosen range before running batch triage (prevents scanning wrong villages).
- **Safe fetch & vision flags (VRAM rule: keep OpenCode chat on cloud `omniroute/free-coding` or `omniroute/free-auto`, dedicating local GPU VRAM 100% to `qwen3.5:4b` inside scripts):**
  - `scripts/wikimedia_fetch_v2.py`: preferred parallel fetcher (`requests.Session()` + `maxlag`/`Retry-After`); ALWAYS `--width 1280` (or `960`/`1920`; **never** `1000`/`1200`, which return HTTP `400`) and `--delay 1.2`.
  - **Headers probe (exact one-liner, never read script source):** `.\.venv\Scripts\python.exe scripts/omniroute_vision_triage.py --dir "<DIR>" --all --mode headers --fallback-ollama qwen3.5:4b --out "<DIR>/headers.json"`
  - **Surname triage (exact one-liner, batches `<=25` pages):** `.\.venv\Scripts\python.exe scripts/omniroute_vision_triage.py --dir "<DIR>" --all --targets "<SURNAMES>" --workers 3 --fallback-ollama qwen3.5:4b --out "<DIR>/triage.json"`
  - Never write ad-hoc Ollama scripts and never use `-opt` variants (`qwen3.5-4b-opt`) for image scans — `--fallback-ollama qwen3.5:4b` auto-switches safely on HTTP `429` or `[UNTRUSTED]` `command-a-vision-07-2025`.
- **Handoff format (`scans/HANDOFF.md`):** Record call number, verified village & page range, hit page numbers + scan paths, any `[UNTRUSTED]` pages, and raw candidate quotes for Antigravity's final `high`-res audit.
- **No Python in JS `script` tool:** OpenCode's `script` tool executes plain JavaScript only — NEVER pass Python code (`import subprocess`, `import os`) into it. Always run `.\.venv\Scripts\python.exe ...` via `shell`/`bash`.

- **Completion notification (`ntfy.sh`):** After finishing a task/sprint, if `$env:LINEAGE_NTFY_TOPIC` is configured, send a notification (use `curl.exe`, not the PowerShell `curl` alias; never include private data or hardcode a public topic):
  ```powershell
  if ($env:LINEAGE_NTFY_TOPIC) { curl.exe -sS -d "Antigravity завершив завдання" "https://ntfy.sh/$($env:LINEAGE_NTFY_TOPIC)" }
  ```
