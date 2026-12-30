# Security & Privacy Policy

## Privacy-by-Design Guarantees

**Lineage Kit** processes genealogical records that may include living relatives and sensitive civil-registry data. Five overlapping technical controls prevent accidental data leaks:

1. **Hard Git Boundary (`.gitignore` + AI Ignore Files):** `/data/`, `/exports/`, `/reports/`, `/scans/`, `/backups/`, `.env*`, `lineage.config.json`, and any `.ged` / `.sqlite` / `.db` files outside `sample_data/` are gitignored by default and excluded from AI IDE auto-indexers (`.cursorignore`, `.claudeignore`, `.aiexclude`).
2. **Automated Git Pre-Commit & Pre-Push Hooks (`.githooks/` + `scripts/leak_guard.py`):** Activated automatically on `python lineage.py init` (`setup.ps1` / `setup.sh`). Even if `git add -f` is run, commits and pushes containing files in private directories, raw GEDCOM records without `SYNTHETIC_DEMO_DATASET`, archival PDFs/images, API keys, static `ntfy.sh` topics, personal home paths, or personal email addresses are blocked before commit/push.
3. **Fail-Closed 105-Year Living-Person Redaction:** Public exports (`exports/family_public.ged`, `exports/family_tree_public.html`, `exports/notebooklm/`, and `reports/lineage_health_report.*`) treat every individual without a `DEAT` tag and without a verified birth year older than 105 years as **living**, scrubbing all 7 Ukrainian grammatical cases, patronymics, and diminutives across notes and logs, and verifying zero surviving tokens post-export.
4. **Browser Content-Security-Policy Exfiltration Lock:** Generated offline HTML trees enforce `Content-Security-Policy: default-src 'none'; connect-src 'none'; form-action 'none'`, physically preventing browsers from sending any network requests when viewing local family trees.
5. **Read-Only & Redacted MCP Server (`lineage_mcp.py`):** Strict NTFS/POSIX path-traversal confinement blocks access to `.env`, `lineage.config.json`, `.git/`, and `backups/`. Passing `--redact-living` (`LINEAGE_MCP_REDACT_LIVING=1`) strips living relatives' PII before returning responses to external cloud LLMs.

## Supported Versions

| Version | Supported |
| --- | --- |
| `1.0.x` (`main`) | Yes |

## Reporting a Vulnerability

- **Do NOT open a public GitHub issue** for security vulnerabilities, redaction bypasses, or MCP path-traversal bugs.
- Report privately via [GitHub Security Advisories](https://github.com/Basiliksys/lineage-kit/security/advisories/new).
- **Never attach real family GEDCOM files, living relatives' names, archival scans, or `.env` secrets** to any bug report or advisory—always reproduce issues using `sample_data/`.
