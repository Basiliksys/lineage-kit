<!-- mcp-name: io.github.Basiliksys/lineage-kit -->
<p align="center">
  <img src="assets/banner.svg" alt="Lineage Kit v1.0.0" width="900">
</p>

<p align="center">
  <strong>English</strong> · <a href="README.uk.md">Українська</a> · <a href="https://basiliksys.github.io/lineage-kit/"><strong>Live Interactive Demo</strong></a> · <a href="https://basiliksys.github.io/lineage-kit/health.html"><strong>Health &amp; ROI Report Demo</strong></a>
</p>

# Lineage Kit v1.0.0

**Lineage Kit** is a commercial-grade, privacy-first local genealogy workspace and AI agent toolkit for Ukrainian and Eastern European archival research, built on the **Genealogical Proof Standard (GPS)** and **Zero-Direct-Mutation** principles.

Zero paid APIs or third-party Python packages are required to run the core engine (Python 3.11+ standard library only).

## 5-Layer Anti-Leak Architecture (Built for Multi-User Safety)

Unlike templates that track `data/family.ged` directly in Git (risking accidental `git push` leaks once you enter real family data), **Lineage Kit** enforces five technical layers of Data-Leak Prevention:

1. **Untracked Private Workspace by Default:** `/data/`, `/exports/`, `/reports/`, `/scans/`, `/backups/`, `.env`, and `lineage.config.json` are strictly gitignored (and listed in `.cursorignore`, `.claudeignore`, `.aiexclude`), while `sample_data/` ships a 100% synthetic Ukrainian demo fixture (`SYNTHETIC_DEMO_DATASET`).
2. **Automated Git Pre-Commit & Pre-Push Leak Guards (`.githooks/` + `scripts/leak_guard.py`):** Activated automatically on `python lineage.py init` (`setup.ps1` / `setup.sh`). Blocks even `git add -f` of private directories, raw GEDCOMs, archival scans, API keys, static `ntfy.sh` topics, local user home paths, and personal email addresses.
3. **Fail-Closed 105-Year Ukrainian Oblique-Case Redaction:** Public exports (`exports/family_public.ged`, `exports/family_tree_public.html`, `exports/notebooklm/`, and `reports/lineage_health_report.*`) redact every person without a `DEAT` tag and without a verified birth year older than 105 years across all 7 Ukrainian grammatical cases, patronymics, and diminutives, aborting if a single protected token survives.
4. **Zero-Exfiltration Browser CSP Lock:** Generated offline HTML trees embed `Content-Security-Policy: default-src 'none'; connect-src 'none'; form-action 'none'`, physically preventing browsers from sending any outbound network requests.
5. **Read-Only & Redacted MCP Server (`scripts/lineage_mcp.py`):** Windows 11 binary LF stdio framing, 8.8 KB inline cap, strict NTFS/POSIX path confinement, and `--redact-living` (`LINEAGE_MCP_REDACT_LIVING=1`) to scrub living relatives before responses reach cloud LLMs.

## Quick Start

### 1. Clone & One-Click Setup

- **Windows 11 (PowerShell):**
  ```powershell
  git clone https://github.com/Basiliksys/lineage-kit.git
  cd lineage-kit
  .\setup.ps1 -OpenTree
  ```
- **macOS / Linux:**
  ```bash
  git clone https://github.com/Basiliksys/lineage-kit.git
  cd lineage-kit
  ./setup.sh
  ```

### 2. Optional: Initialize a Completely Separate External Family Folder

If you prefer physical folder separation outside the cloned repository:

```bash
python scripts/init_workspace.py --target-dir ../my-family --root-name "Іван Петрович Коваленко" --place "м. Полтава"
```

### 3. Local MCP Server Configuration (Claude Desktop / Cursor / OpenCode)

Generate a ready-to-paste host config (add `--redact-living` when connecting cloud LLMs):

```bash
python scripts/bootstrap_lineage.py mcp-config --redact-living
```

Or run via `uvx` once published to PyPI:

```json
{
  "mcpServers": {
    "lineage-kit": {
      "command": "uvx",
      "args": ["--from", "lineage-kit", "lineage-mcp", "--data-dir", "/path/to/my-family/data", "--redact-living"]
    }
  }
}
```

## Unified CLI Reference (`python lineage.py`)

- `python lineage.py init` — Seed gitignored `data/` from `sample_data/`, activate `.githooks`, and build SQLite FTS5 index
- `python lineage.py doctor` — Verify GEDCOM 5.5.1/7.0, JSON/JSONL, MCP config, and public export privacy
- `python lineage.py leak-scan --mode all` — Scan working tree, full Git history, and public exports for PII or secret leaks
- `python lineage.py tree` — Build interactive offline HTML atlases (`exports/family_tree_private.html` & redacted `exports/family_tree_public.html`)
- `python lineage.py analyze` — Generate graph health, biological plausibility, kinship, and Brick-Wall ROI reports
- `python lineage.py dossier` — Generate an archival research plan and official Ukrainian state archive inquiry draft
- `python lineage.py export-nlm` — Export a 105-year living-redacted NotebookLM bundle (`exports/notebooklm/`)
- `python lineage.py brief --lead L001` — Generate a compact token-efficient Sprint Brief for AI research agents
- `python lineage.py search "Миргород"` — Search local dual SQLite FTS5 + Daitch-Mokotoff Cyrillic phonetic index
- `python lineage.py gate --all` — Run deterministic chronology, biology, homonym, and source-independence checks
- `python lineage.py checkpoint` — Run full validation, GEDCOM 7.0.18 export, redaction, HTML tree, and report sync
- `python lineage.py quality` — Run recursive AST, security, skill, HTML, PowerShell, and Markdown CLI flag audit
- `python lineage.py test` — Run the full automated unit, concurrency, and privacy test suite

### Direct Script Utilities

- `python scripts/gedcom_tools.py validate sample_data/family.ged` — Validate GEDCOM 5.5.1 or 7.0 syntax and xrefs
- `python scripts/gedcom_tools.py date 1886-10-04 --to-gregorian` — Exact Julian Day Number (JDN) Old-to-New Style conversion (including 1700/1800/1900 Julian leap days)
- `python scripts/gedcom_fix_provenance.py sample_data/family.ged --export-gedcom7 exports/demo_ged7.ged` — Export deterministic GEDCOM 7.0.18 (UTF-8 BOM, lifted top-level `OBJE`)
- `python scripts/hash_artifact.py sample_data/family.ged` — Compute SHA-256 checksums for archival scans
- `python scripts/table_index.py parish.csv --query "Коваленко"` — Search CSV/TSV/XLSX indexes with name variants
- `python scripts/scan_montage.py scans/folder` — Build numbered contact sheets for archival scan triage (requires optional `Pillow`)

## Credits & License

Released under the [MIT License](LICENSE). See [NOTICE.md](NOTICE.md) for third-party MIT attributions. Synthetic fixtures in `sample_data/` contain 100% fictional records with zero real personal data.
