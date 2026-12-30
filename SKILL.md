---
name: lineage-kit
description: Evidence-first genealogy workspace and agent skill for Ukrainian and ex-USSR archival research: GEDCOM 5.5.1 validation, lossless evidence staging, Verification Gate, Julian/Gregorian date conversion, offline interactive HTML family tree, local MCP server, and archival scan utilities.
version: 1.0.0
license: MIT
---

# Lineage Kit

Follow `AGENTS.md` and `docs/RESEARCH_ALGORITHM.md` for every genealogy sprint.

## Core Commands

- Start a sprint with a compact brief:
  `python scripts/research_engine.py brief --lead L001`
- Log a primary archival quote:
  `python scripts/research_engine.py add-evidence --repo "..." --citation "..." --group "..." --form original --quality primary --utility direct --old-date 1898-04-05 --quote "..."`
- Stage and gate a candidate before promotion:
  `python scripts/research_engine.py stage --kind new_person --branch paternal --payload-json '{...}' --evidence E0001`
  `python scripts/research_engine.py gate --all`
- Promote only after human confirmation:
  `python scripts/research_engine.py promote C0001 --confirm`
- Validate, redact, sync Markdown log, and rebuild offline HTML trees:
  `python scripts/research_engine.py checkpoint`
- Compute SHA-256 checksum for a scan:
  `python scripts/hash_artifact.py path/to/scan.jpg`

See `references/` for archival playbooks (`uaroots.md`, `regional-source-routes.md`, `evidence-protocol.md`, `metric-books-scans.md`, `ww1-search.md`, `privacy-and-safety.md`, `search-result-validation.md`).
