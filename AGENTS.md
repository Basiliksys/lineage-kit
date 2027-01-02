# Genealogy Research Workspace Rules (`AGENTS.md`)

Full protocol: [docs/RESEARCH_ALGORITHM.md](docs/RESEARCH_ALGORITHM.md). Keep this file minimal; do not load full `family.ged` or `research_log.md` into context.

## Canonical Data & Privacy
- **GEDCOM:** `data/family.ged` (5.5.1, UTF-8). Validate after every edit: `.\.venv\Scripts\python.exe scripts/gedcom_tools.py validate data/family.ged`.
- **Naming & Bio:** Women's maiden surname in primary `1 NAME` (`2 TYPE birth`), married in secondary `1 NAME` (`2 TYPE married`). Preserve `OCCU`, `CAST`, `RELI`, `EDUC`, `MILT`, `CAUS`, `EVEN`/`NOTE`.
- **Privacy:** Never send living PII or secrets to OmniRoute/external tools. Redact via `scripts/gedcom_tools.py redact data/family.ged exports/family_public.ged` (cutoff: no `DEAT` and `<105y`).
- **Trees:** Rebuild after GEDCOM edits: `.\.venv\Scripts\python.exe scripts/build_tree.py` (updates private & redacted public HTML).
- **Dates & Citations:** Convert pre-1918 Julian dates (`+11d` 18c, `+12d` 19c, `+13d` 20c before 1918-02-16 O.S.) via `scripts/gedcom_tools.py date YYYY-MM-DD --to-gregorian`. Cite `ф., оп., спр., арк.` verbatim; log spelling variants in `data/gazetteer_and_variants.md`.
- **Archives & DBs:** FamilySearch, ДАВіО, ЦДІАК, ДАКО, ДАК; open DBs in `references/regional-source-routes.md`.

## Research Pipeline & Token Hygiene
1. **Brief first:** `research_engine.py brief --lead L001` (or MCP `session_snapshot`/`search_evidence`); never read `findings.md` >25 KB whole — search FTS5, compact via `scripts/compact_findings.py --apply`.
2. **Filter HTML outside LLM:** `scripts/research_engine.py filter-html`.
3. **Lossless 2-stage staging:** `add-evidence` (`data/evidence.jsonl`) -> `stage` (`data/candidates.json`) -> `gate --all` -> `promote <C####> --confirm` (only after user approval). Never write unverified leads directly to `data/family.ged`.
4. **Checkpoint:** `log-scope` -> `sync-log` -> `scripts/build_tree.py`.

## Division of Labor (OmniRoute / Gemini API / Antigravity / OpenCode)
- **OmniRoute (`http://127.0.0.1:20128`, compression `off`):** handles search (`omniroute_web_search`, `max_results<=10`), fetch (`omniroute_web_fetch`), vision triage (`free-vision`), and reasoning (`free-reasoning` / `free-fast` / `free-coding`).
- **Gemini Vision Verify (`scripts/gemini_vision_verify.py`, budget `$10/mo`):** stateless 1-scan verification (`--model gemini-3.5-flash-lite` or `gemini-4-neon --thinking-level low`, `--media-resolution medium`, `--max-output-tokens 600`, `--budget-cap-usd`). Antigravity audits `<DIR>/verified.json` and opens raw `.jpg` only for disputed/low-confidence hits.
- **Local Ollama (`qwen3.5:4b`) is DISABLED:** never launch Ollama. On `omniroute_vision_triage.py` `exit code 3` (`429`/timeout/`untrusted`), hand `remaining_pages` directly to Antigravity (`<=5` pages: `read_file` low/med -> high on hits; `>5` pages: read-only subagent batches of 5–10 -> text JSON).
- **OpenCode boundary:** works ONLY inside `scans/` + `scans/HANDOFF.md`; NEVER edits `data/family.ged`, `evidence.jsonl`, `candidates.json`, `frontier_queue.json`. Never pass Python into JS `script` tool.
- **Exact one-liners (never read script source):**
  - Fetch: `.\.venv\Scripts\python.exe scripts/wikimedia_fetch_v2.py ... --width 1280 --delay 1.2` (allowed widths: `960`/`1280`/`1920`).
  - Headers: `.\.venv\Scripts\python.exe scripts/omniroute_vision_triage.py --dir "<DIR>" --all --mode headers --montage 2x2 --out "<DIR>/headers.json"`
  - Triage (`<=25` pages): `.\.venv\Scripts\python.exe scripts/omniroute_vision_triage.py --dir "<DIR>" --all --targets "<SURNAMES>" --workers 3 --out "<DIR>/triage.json"`
- **Notify (`ntfy.sh`, no PII):** `curl.exe -sS -d "Antigravity завершив завдання" "https://ntfy.sh/$env:LINEAGE_NTFY_TOPIC"`
- **Browser:** `curl_cffi`+`filter-html` first; SPAs/login: `pinchtab` (`scrape`/`nav --snap`/`click --snap-diff`/`handoff`).
