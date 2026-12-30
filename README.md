<p align="center">
  <img src="assets/banner.svg" alt="Lineage Kit Banner" width="100%" />
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.uk.md">Українська</a>
</p>

<p align="center">
  <a href="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml"><img src="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-2D5363" alt="Platform" />
  <img src="https://img.shields.io/badge/Format-GEDCOM%205.5.1-5C4923" alt="GEDCOM 5.5.1" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-193628" alt="MIT License" /></a>
</p>

**Lineage Kit** is a ready-to-use, privacy-first genealogy workspace and AI agent toolkit for Ukrainian and ex-USSR archival research. Set up a complete, evidence-first research environment in minutes with zero paid APIs required.

## Key Features

1. **Canonical GEDCOM 5.5.1 Engine (`scripts/gedcom_tools.py`)** — Validates UTF-8 GEDCOM files, converts pre-1918 Julian (Old Style) and Gregorian (New Style) dates, and automatically redacts living relatives into `exports/family_public.ged`.
2. **Lossless Two-Stage Staging (`scripts/research_engine.py`)** — Keeps unverified leads out of your family tree. Log verbatim quotes with `independence_group` tags in `data/evidence.jsonl`, stage candidates in `data/candidates.json`, run the deterministic `Verification Gate` (`gate --all`), and promote only proven direct links (`promote <C####> --confirm`).
3. **Interactive Offline HTML Family Tree (`scripts/build_tree.py`)** — Generates self-contained dark emerald-and-gold / parchment HTML atlases (private and redacted public editions) with Tree, Fan, Era Timeline, Insights, Focus, List, and a grouped, filterable **Candidates** review queue.
4. **Local MCP & Slavic Search Tools** — Includes a local stdio MCP server (`lineage_mcp.py`), SQLite FTS5 search (`lineage_fts_index.py`), fuzzy Slavic linkage (`slavic_linkage.py`), and graph analysis (`lineage_analyzer.py`).
5. **Archival Scan & Triage Utilities** — Safe Wikimedia Commons fetcher (`wikimedia_fetch.py`), PDF-to-image GUI (`pdf_to_images_gui.py`), scan preprocessor (`preprocess_scan.py`), SHA-256 artifact hashing (`hash_artifact.py`), contact-sheet montages (`scan_montage.py`), and CSV/XLSX table indexing (`table_index.py`).
6. **Archival Research Playbooks (`references/`)** — Includes MIT-licensed guides for UaRoots, regional archive routing, evidence protocols, church books, WWI searches, privacy, and search-result validation.

## Architecture

```mermaid
flowchart LR
  S["Archival Scans & Tables"] --> T["Offline Tools (hash, montage, table_index)"]
  T --> E["Evidence Log (data/evidence.jsonl)"]
  E --> C["Staging Queue (data/candidates.json)"]
  C --> G["Verification Gate (gate --all)"]
  G --> P["Promote Confirmed Link (promote --confirm)"]
  P --> F["Canonical Tree (data/family.ged)"]
  F --> H["Offline HTML Atlas (private + public)"]
```

## Quick Start

### 1. Clone & run the one-click setup

**Windows (PowerShell):**
```powershell
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
.\setup.ps1 -OpenTree
```

**macOS / Linux:**
```bash
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
chmod +x setup.sh && ./setup.sh
```

This creates `.venv`, installs optional helpers from `requirements.txt`, validates the synthetic demo tree, and generates both `exports/family_tree_private.html` and the redacted `exports/family_tree_public.html`.

### 2. Initialize your own private family workspace

Keep personal data **outside** the `lineage-kit` repository:

```powershell
.\.venv\Scripts\python.exe scripts/init_workspace.py --target-dir ..\my-family --root-name "First Patronymic Last" --place "Village, Region"
```

## CLI Reference

| Command | Purpose |
|---|---|
| `python scripts/gedcom_tools.py validate data/family.ged` | Validate GEDCOM 5.5.1 syntax and links |
| `python scripts/gedcom_tools.py date 1898-04-05 --to-gregorian` | Convert Old Style (Julian) to New Style (Gregorian) |
| `python scripts/gedcom_tools.py redact data/family.ged exports/family_public.ged` | Export living-redacted GEDCOM |
| `python scripts/research_engine.py brief --lead L001` | Generate a compact context brief for AI agents |
| `python scripts/research_engine.py add-evidence ...` | Append a primary archival quote to `data/evidence.jsonl` |
| `python scripts/research_engine.py stage ...` | Stage a candidate record in `data/candidates.json` |
| `python scripts/research_engine.py gate --all` | Run chronology, homonym & independence checks |
| `python scripts/research_engine.py promote C0001 --confirm` | Merge a confirmed candidate into `data/family.ged` |
| `python scripts/research_engine.py checkpoint` | Validate, sync Markdown log, redact & rebuild HTML trees |
| `python scripts/hash_artifact.py scans/file.jpg` | Compute SHA-256 checksum for an archival scan |
| `python scripts/scan_montage.py --help` | Build contact sheets / strips for fast scan triage |
| `python scripts/table_index.py --help` | Search local CSV/XLSX indexes with name variants |

## Project Structure

```text
lineage-kit/
├── assets/banner.svg           # Repository hero banner
├── data/                       # 100% synthetic demo dataset
├── docs/RESEARCH_ALGORITHM.md  # Lossless staging & research workflow
├── references/                 # MIT archival playbooks (UaRoots, WWI, church books)
├── scripts/                    # Core Python CLI tools, MCP server & HTML builder
│   └── templates/              # Offline interactive tree template
├── sources/templates/          # Metric-book transcription template
├── tests/test_kit.py           # Automated unit test suite
├── AGENTS.md                   # Ready-to-use agent instructions
├── SKILL.md                    # Agent Skill manifest
├── setup.ps1 / setup.sh        # One-click environment setup
└── NOTICE.md                   # Third-party MIT attribution
```

## Testing

```bash
python -m unittest discover -s tests -v
```

## Credits

This starter kit borrows MIT-licensed utilities (`hash_artifact.py`, `scan_montage.py`, `table_index.py`) and 7 archival reference playbooks from [DenisSergeevitch/ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research) (Copyright (c) 2026 Denis Shiryaev). See [NOTICE.md](NOTICE.md) for the full attribution notice.

## License

Released under the [MIT License](LICENSE).
