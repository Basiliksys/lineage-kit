# Research Algorithm & Lossless Staging

1. **Compact Sprint Brief:** Start each research cycle with `python scripts/research_engine.py brief --lead L001` instead of loading the entire GEDCOM file into context.
2. **Primary-Source Capture:** Save archival scans under `scans/`, hash each file with `scripts/hash_artifact.py`, and transcribe verbatim quotes (keeping original pre-reform spelling like `ѣ`, `і`, `ъ`, `ѳ`).
3. **Append-Only Evidence (`data/evidence.jsonl`):** Assign an `independence_group` so mirrors and copies of the same act never count as two independent sources.
4. **Staging & Verification Gate (`data/candidates.json`):** Stage candidate individuals/links via `stage` and run `gate --all` to check chronology, homonyms, calendar style, and independence groups.
5. **Direct-Link Promotion Only (`data/family.ged`):** Promote a candidate via `promote <C####> --confirm` **only** when a direct parent-child or spouse link to the existing tree is proven and approved by the researcher.
6. **Checkpoint:** Run `python scripts/research_engine.py checkpoint` to validate GEDCOM 5.5.1, sync `data/research_log.md`, redact living relatives into `exports/family_public.ged`, and regenerate both interactive offline HTML trees.
