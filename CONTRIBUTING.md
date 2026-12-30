# Contributing to Lineage Kit

Thank you for contributing to **Lineage Kit**! Because genealogical tools handle sensitive family histories, every contribution must uphold strict privacy, zero-guesswork, and cross-platform standards.

## Mandatory Privacy Rules for Contributors

1. **Activate Git Leak-Guard Hooks First:**
   ```bash
   python lineage.py init
   ```
   This configures `git config --local core.hooksPath .githooks` so `.githooks/pre-commit` and `.githooks/pre-push` scan every commit automatically.
2. **Zero Real Family Data:** Never include real GEDCOM files, real family surnames/villages from your private research, archival scans, personal email addresses, or local user home paths (`C:\Users\<user>`, `/Users/<user>`, `/home/<user>`) in code, tests, comments, commit messages, PR descriptions, or screenshots. Use fictional synthetic fixtures (`sample_data/`) only.
3. **Zero Core Third-Party Dependencies:** Core modules (`lineage.py`, `gedcom_tools.py`, `research_engine.py`, `build_tree.py`, `lineage_mcp.py`, `lineage_fts_index.py`, `leak_guard.py`) must run on Python 3.11+ standard library alone on Windows 11, macOS, and Linux (`encoding="utf-8"` on all text file I/O; `contextlib.closing` on all `sqlite3.connect` calls).

## Pre-PR Verification Checklist

All four commands must exit `0` with zero findings before opening a Pull Request:

```bash
python lineage.py doctor
python lineage.py quality
python lineage.py leak-scan --mode all --cutoff-years 105
python lineage.py test
```
