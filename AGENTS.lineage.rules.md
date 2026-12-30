# Lineage Kit — Safe Agent & agy-fast Routing Rules

## 1. Sacred Canonical Data Guardrails (NON-NEGOTIABLE)
- **NEVER** use `agy-fast` `apply_edits` (which bypasses Antigravity's per-hunk Accept/Reject diff cards and tool checkpoints) on:
  - `data/family.ged`
  - `data/family_gedcom7.ged`
  - `data/evidence.jsonl`
  - `data/candidates.json`
  - `data/frontier_queue.json`
  - Any `*.db`, `*.db-wal`, `*.db-shm` file
- All mutations to `data/` MUST go through `research_engine.py` (with explicit `--force-warn` review when required) or human-reviewed native diff cards.
- **Zero Guesswork Invariant:** Never invent unverified dates, parents, or auto-merge `WARN` candidates (`C0050`, `C0051`, etc.).

## 2. Where `agy-fast` SHOULD Be Used (Max Quota Savings on Google AI Pro)
- **Read-only code & repo discovery:** Use `batch_search` (up to 20 parallel queries) and `read_slices` instead of sequential `run_command` / `read_file` loops.
- **Multi-file code refactoring (`scripts/*.py`, `tests/*.py`, `tree_template.html`):** `apply_edits` is allowed on code/UI templates ONLY when paired with `verify` (`python -X utf8 -m unittest discover -s scripts -p "test_*.py"`).
- **Parallel verification:** Use `run_checks` to run `unittest`, `audit_health.py`, and `node --check` in one turn.

## 3. Genealogical MCP Routing (`lineage_mcp.py`, Read-Only, <= 8.8 KB Inline Cap)
- At session start, run once:
  `python -X utf8 scripts/lineage_mcp.py --session-snapshot` (sub-50 ms, <= 1.5 KB canonical counts + top-3 frontier leads).
- When inspecting 2+ relatives or a family cluster, call **`batch_get_persons(indi_ids=[...])`** in 1 call instead of sequential `get_person_card` calls.
- Keep `detail="concise"` (default) and paginate with `nextCursor` on `search_evidence` and `list_frontier_leads`.

## 4. Model & Quota Routing
- **Antigravity (Tier 3):** `gemini-4-neon` with `low` thinking directly on Google AI Pro quota (never proxy Antigravity OAuth through OmniRoute).
- **Gemini API Tier 1:** `gemini-3.5-flash-lite` with `thinking_level=MINIMAL` (`$10/mo` cap, `$8.50/mo` hard-stop).
- **Local Tier 1 ($0):** `lineage_fts_index.py`, `lineage_mcp.py`, `audit_health.py`, `slavic_linkage.py`, `gedcom_fix_provenance.py`.
