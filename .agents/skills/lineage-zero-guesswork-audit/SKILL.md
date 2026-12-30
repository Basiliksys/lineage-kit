---
name: lineage-zero-guesswork-audit
description: Enforces Zero-Guesswork genealogical proof standards (GPS), living-relative PII redaction, GEDCOM 5.5.1/7.0 validation, and recursive static code/skill security audits before commits. Use when verifying records, resolving conflicts, or running pre-commit QA.
compatibility: Windows 11, Python 3.11+
---

# Lineage Zero-Guesswork Audit

## Core Invariants

1. **Zero-Guesswork:** Never invent or infer unverified dates, parents, patronymics, or illegible handwriting. Mark uncertain fields `[UNVERIFIED]` with exact archival locator (`архів, ф., оп., спр., арк.`).
2. **No Auto-Merging:** Fuzzy matches from `scripts/slavic_linkage.py` or `scripts/lineage_fts_index.py` are strictly human-review candidates (`auto_merge=False`). Never promote `WARN` or `BLOCK` candidates without explicit user approval.
3. **Living-Relative Privacy:** Redact living relatives (no `DEAT` tag unless born >105 years ago) before generating any shareable export via `scripts/gedcom_tools.py redact` and `scripts/build_tree.py`.
4. **Calendar Precision:** Explicitly flag Julian (Old Style) vs Gregorian (New Style) dates for pre-1918 records using `scripts/gedcom_tools.py date` / `scripts/lineage_analyzer.py`.

## Pre-Commit QA Checklist

1. Validate GEDCOM integrity: `scripts/gedcom_tools.py validate data/family.ged` and `scripts/lineage_analyzer.py`.
2. Run recursive quality & security gate: `scripts/code_quality_gate.py --dir .` (verifies AST safety, SQLite commit+closing, zero stray `.pyc` inside skill directories, and zero broken `SKILL.md` references).
3. Run all unit & fuzz suites: `python -m unittest discover -s scripts -p "test_*.py"`.
4. Verify zero secrets or unredacted PII appear in `git diff`.
