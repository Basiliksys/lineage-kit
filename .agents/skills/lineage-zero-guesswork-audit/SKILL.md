---
name: lineage-zero-guesswork-audit
description: Enforces GPS zero-guesswork, living-relative PII redaction, GEDCOM 5.5.1/7.0 validation, and pre-commit QA.
compatibility: Windows 11, Python 3.11+
---
# Lineage Zero-Guesswork Audit
- **Invariants:** Never invent dates/parents/patronymics (`[UNVERIFIED]` + `архів, ф., оп., спр., арк.`). Never auto-merge `WARN`/`BLOCK` linkage candidates (`auto_merge=False`). Redact living relatives (`<105y`, no `DEAT`) via `gedcom_tools.py redact` & `build_tree.py`. Flag Julian vs Gregorian dates pre-1918 via `gedcom_tools.py date`.
- **Pre-Commit QA:** Run `.\.venv\Scripts\python.exe scripts/run_parallel_tests.py` (executes all unit/fuzz/kit tests, `code_quality_gate.py`, and `leak_guard.py` in parallel).
