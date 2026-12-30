# Genealogy Research Workspace Rules (`AGENTS.md`)

- **Canonical tree:** `data/family.ged` (GEDCOM 5.5.1, UTF-8). Always validate changes after editing:
  ```powershell
  python scripts/gedcom_tools.py validate data/family.ged
  ```
- **GEDCOM naming convention:** Record women's maiden/birth surname in the primary `1 NAME` tag (`2 TYPE birth`) and married surname in a secondary `1 NAME` tag (`2 TYPE married`).
- **Biographical richness:** Preserve `OCCU`, `CAST`, `RELI`, `EDUC`, `MILT`, `CAUS`, and archival `NOTE` tags whenever present in primary sources.
- **Privacy:** Redact living individuals in shared exports (`exports/family_public.ged`, `exports/family_tree_public.html`). Never commit private case data, scans, or living-person PII to public repositories.
- **Calendar conversion:** Always flag and convert Julian (Old Style / ст. ст.) vs. Gregorian (New Style / н. ст.) dates for pre-1918 church records (+11 days in 18th c., +12 days in 19th c., +13 days in 20th c. before Feb 1918).
  ```powershell
  python scripts/gedcom_tools.py date 1895-05-10 --to-gregorian
  ```
- **Evidence-first staging:** Never write unverified web/OCR leads directly into `data/family.ged`. Log verbatim quotes in `data/evidence.jsonl` (`add-evidence`), stage candidates in `data/candidates.json` (`stage`), run `gate --all`, and merge into `data/family.ged` **only** via `promote <C####> --confirm` after explicit human review.
- **Interactive offline HTML trees:** Rebuild both private and redacted public trees via:
  ```powershell
  python scripts/research_engine.py checkpoint
  ```
- **Zero-API scan workflow:** Prefer local offline HTR / triage (`scan_montage.py`, `table_index.py`, `omniroute_vision_triage.py --fallback-ollama qwen3.5:4b`) and inspect shortlisted hit scans directly in high resolution before logging evidence.
- **Artifact integrity:** Record SHA-256 checksums for saved archival scans via `python scripts/hash_artifact.py <path>`.
