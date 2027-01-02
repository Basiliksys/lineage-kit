# Lineage_Repo — Antigravity & agy-fast Routing Rules

1. **Sacred Data (NO `apply_edits`):** NEVER run `apply_edits` on `data/family.ged`, `data/family_gedcom7.ged`, `data/evidence.jsonl`, `data/candidates.json`, `data/frontier_queue.json`, or `*.db*`. Mutate `data/` ONLY via `research_engine.py` or human-reviewed diff cards. Never invent dates/parents or auto-merge `WARN` candidates.
2. **`agy-fast` Quota Savers:** Use `batch_search` and `read_slices` for code discovery; `apply_edits` is allowed on `scripts/*.py`, `tests/*.py`, `tree_template.html` only when paired with `scripts/run_parallel_tests.py`.
3. **MCP (`lineage_mcp.py`, <=8.8 KB cap):** Start sessions with `python -X utf8 scripts/lineage_mcp.py --session-snapshot` (<=1.5 KB). Use `batch_get_persons` for 2+ INDI; keep `detail="concise"` + `nextCursor`.
4. **Tier Routing:** Antigravity (`gemini-4-neon`, `low` thinking) = audit/verify only; Gemini API (`gemini-3.5-flash-lite`, `MINIMAL` thinking, `$10/mo` cap / `$8.50` stop) = stateless scan verify; Local `$0` = FTS5/MCP/audit/linkage/GEDCOM.
