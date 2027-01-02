---
name: lineage-bridge
description: OpenCode triage bridge for Lineage Kit (scans/ only; read-only on data/).
---
# Lineage Bridge (OpenCode)

Follow shared rules in `.agents/skills/lineage-bridge/SKILL.md` and `AGENTS.md`.

## OpenCode-Specific Guardrails
- **Scope:** Operate ONLY in `scans/` and write findings to `scans/HANDOFF.md`. NEVER modify `data/family.ged`, `data/evidence.jsonl`, `data/candidates.json`, or `data/frontier_queue.json`.
- **No Python in JS tool:** Run Python exclusively via `shell`/`bash` using `.\.venv\Scripts\python.exe ...`.
- **Village-header-first:** Verify TOC + first/last page village title before batch triage.
- **Exact commands:**
  - `wikimedia_fetch_v2.py`: `--width 1280` (or `960`/`1920`, never `1000`/`1200`), `--delay 1.2`.
  - `omniroute_vision_triage.py`: `--mode headers --montage 2x2` or `--targets "<SURNAMES>" --workers 3` (`<=25` pages). Local Ollama is disabled; on `exit code 3`, write `remaining_pages` to `scans/HANDOFF.md` for Antigravity.
