# Evidence & Genealogical Proof Standard (GPS) Protocol

## Two-Stage Zero-Direct-Mutation Pipeline

1. **Primary Evidence Logging (`evidence.jsonl`):** Every archival finding must be recorded first via `python scripts/research_engine.py add-evidence` with an archival fond/opys/sprava/arkush citation, verbatim quote, source form (`original` / `derivative` / `authored`), information quality (`primary` / `secondary`), and an explicit `independence_group` identifier.
2. **Candidate Staging (`candidates.json`):** Hypotheses and single-source links live in `candidates.json` via `python scripts/research_engine.py stage`. Two derivative copies of the same parish register share the same `independence_group` and count as **1** source, never independent corroboration.
3. **Deterministic Verification Gate (`gate --all`):** Validates parent-child biological age bounds (maternal 14–52, paternal >= 15, post-death bounds), Julian/Gregorian JDN calendar shifts (pre-1918 UNR cutover `1918-02-16` / `1918-03-01`), slot conflicts, and previously rejected homonyms (`rejected_matches`).
4. **Atomic Promotion with Rollback (`promote C#### --confirm`):** Writes a backup copy, merges into `family.ged` with GEDCOM 5.5.1 `CONT`/`CONC` wrapping, re-validates structural integrity, and rolls back automatically on any validation error.
