# Privacy & Data-Leak Safety Guide

## Golden Rules for Personal Genealogy Data

1. **Keep Personal Trees Untracked:** Work either inside the gitignored `data/` folder (initialized via `python lineage.py init`) or in an external folder created by `python scripts/init_workspace.py --target-dir ../my-family`. Never move real `.ged` files into `sample_data/`.
2. **Never Disable `.githooks`:** Keep `core.hooksPath = .githooks` enabled (`python lineage.py install-hooks`). Avoid `git commit --no-verify`; `.githooks/pre-push` also re-scans commits before pushing to any remote.
3. **105-Year Fail-Closed Living Cutoff & 75-Year DRACS Rule:** Under Ukrainian archival practice (Law of Ukraine "On the National Archival Fond and Archival Institutions"), civil registry records (ДРАЦС) younger than **75 years** carry restricted personal-data status, and **Lineage Kit** enforces a conservative **105-year fail-closed cutoff** (plus mandatory `DEAT` tag check) on all public exports.
4. **Cloud LLM Redaction (`--redact-living`):** When connecting `scripts/lineage_mcp.py` to a cloud-hosted AI model, enable `--redact-living` (or `LINEAGE_MCP_REDACT_LIVING=1`) so living relatives and their inflected Ukrainian name mentions in notes/evidence are scrubbed locally before leaving your machine.
5. **Pre-Share Audit:** Always run `python lineage.py leak-scan --mode exports --cutoff-years 105` before sharing `exports/family_tree_public.html`, `exports/family_public.ged`, or `exports/notebooklm/` with relatives or online platforms.
