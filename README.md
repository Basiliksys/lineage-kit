<!-- mcp-name: io.github.Basiliksys/lineage-kit -->
<p align="center">
  <img src="assets/banner.svg" alt="Lineage Kit v1.0.0" width="900">
</p>

<p align="center">
  <strong>English</strong> · <a href="README.uk.md">Українська</a> · <a href="https://basiliksys.github.io/lineage-kit/"><strong>Live Interactive Demo</strong></a> · <a href="https://basiliksys.github.io/lineage-kit/health.html"><strong>Health &amp; ROI Report Demo</strong></a>
</p>

<p align="center">
  <a href="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml"><img src="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml/badge.svg" alt="Tests & Privacy Leak Guard"></a>
  <a href="https://github.com/Basiliksys/lineage-kit/actions/workflows/pages.yml"><img src="https://github.com/Basiliksys/lineage-kit/actions/workflows/pages.yml/badge.svg" alt="Deploy Live Demo"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/core-zero%20dependencies%20(stdlib)-2ea44f" alt="Zero Dependencies">
  <img src="https://img.shields.io/badge/license-MIT-d4b26a" alt="MIT License">
</p>

# Lineage Kit v1.0.0

**Lineage Kit** is a privacy-first local genealogy workspace and AI agent toolkit for Ukrainian and Eastern European archival research. It enforces the **Genealogical Proof Standard (GPS)** and **Zero-Direct-Mutation** — no AI agent ever edits your canonical `family.ged` directly.

Zero paid APIs or third-party packages are required for the core engine (Python 3.11+ standard library only).

---

## Quick Start (60 Seconds)

### 1. Clone & One-Click Setup

**Windows 11 (PowerShell):**
```powershell
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
.\setup.ps1 -OpenTree
```

**macOS / Linux:**
```bash
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
./setup.sh
```

Setup automatically:
- Creates a local `.venv` and installs optional helper packages (falls back gracefully to stdlib mode offline).
- Seeds a gitignored `data/` folder from the 100% synthetic `sample_data/` fixture.
- Activates `.githooks/pre-commit` and `.githooks/pre-push` leak guards.
- Builds the SQLite FTS5 search index and interactive offline HTML trees.
- Runs `doctor` and `leak-scan` to verify everything is clean.

### 2. Explore the Generated Offline HTML Trees

- `exports/family_tree_private.html` — Full local interactive atlas (works 100% offline with `connect-src 'none'`).
- `exports/family_tree_public.html` — Shareable version with all living relatives automatically redacted across all 7 Ukrainian grammatical cases.

### 3. Start Your Own Family Tree

- **Option A — Inside the repo's gitignored `data/` folder:** Edit your local `data/` workspace seeded by `setup.ps1` / `setup.sh`. It is excluded by `.gitignore`, `.cursorignore`, `.claudeignore`, `.aiexclude`, and `.githooks`.
- **Option B — Completely separate external folder (recommended):**
  ```bash
  python scripts/init_workspace.py --target-dir ../my-family --root-name "Іван Петрович Коваленко" --place "м. Полтава"
  ```

---

## How to Use Properly (Recommended Workflow)

Lineage Kit uses a **two-stage lossless staging** workflow so unverified OCR, web hits, or AI guesses never corrupt your canonical tree:

```mermaid
flowchart LR
  A["Archival Source / Scan"] --> B["Log Evidence (evidence.jsonl)"]
  B --> C["Stage Candidate (candidates.json)"]
  C --> D["Verification Gate (gate --all)"]
  D --> E["Approve & Promote (family.ged)"]
  E --> F["Checkpoint & Offline HTML Tree"]
```

### Best Practices

| Do | Don't |
| --- | --- |
| Always run `python lineage.py checkpoint` after updating `data/family.ged` | Hand-edit `data/family.ged` without running `validate` or `checkpoint` |
| Pass `--redact-living` when connecting cloud LLMs via MCP | Expose unredacted living relatives' dates, addresses, or notes to cloud APIs |
| Keep archival scans inside `scans/` and raw trees inside `data/` | Force-add (`git add -f`) private files, `.env`, or raw GEDCOMs to Git |
| Cite exact repository, fond, opys, sprava, and folio (`ф., оп., спр., арк.`) | Merge unverified AI or web leads straight into `family.ged` |
| Run `python lineage.py leak-scan --mode all` before sharing exports | Share `exports/family_tree_private.html` publicly (share `family_tree_public.html`) |

---

## AI Agent & MCP Setup (Claude Desktop / Cursor / OpenCode)

Generate a ready-to-paste host config with living-person redaction enabled:

```bash
python scripts/bootstrap_lineage.py mcp-config --redact-living
```

Or run via `uvx`:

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

The MCP server (`scripts/lineage_mcp.py`) runs in read-only mode over binary LF stdio framing with strict path confinement and an 8.8 KB inline response cap.

---

## 5-Layer Anti-Leak Architecture

| Layer | Mechanism | What It Protects Against |
| --- | --- | --- |
| **1. Workspace Isolation** | `.gitignore`, `.cursorignore`, `.claudeignore`, `.aiexclude` | Prevents `/data/`, `/exports/`, `/reports/`, `/scans/`, `/backups/`, `.env`, and `lineage.config.json` from being tracked or indexed |
| **2. Git Hook Leak Guard** | `.githooks/` + `scripts/leak_guard.py` (activated on `init`) | Blocks even `git add -f` of private dirs, raw GEDCOMs, scans, API keys, static `ntfy.sh` topics, local home paths, and personal emails |
| **3. 105-Year Fail-Closed Redaction** | Ukrainian 7-case oblique-form scrubber on public exports | Redacts every person without `DEAT` and without verified birth year older than 105 years; aborts if a protected token survives |
| **4. Browser CSP Lock** | `default-src 'none'; connect-src 'none'; form-action 'none'` | Physically prevents generated offline HTML trees from making outbound network requests |
| **5. Safe MCP Server** | Read-only confinement + `--redact-living` (`LINEAGE_MCP_REDACT_LIVING=1`) | Scrubs living relatives and blocks sensitive file reads before responses reach cloud LLMs |

---

## Unified CLI Reference (`python lineage.py`)

### Setup & Health
| Command | Purpose |
| --- | --- |
| `python lineage.py init` | Seed gitignored `data/` from `sample_data/`, activate `.githooks`, and build SQLite FTS5 index |
| `python lineage.py doctor` | Verify GEDCOM 5.5.1/7.0, JSON/JSONL, `opencode.json`, MCP config, and export privacy |
| `python lineage.py leak-scan --mode all` | Scan working tree, full Git history, and public exports for PII or secret leaks |

### Research & GPS Gate
| Command | Purpose |
| --- | --- |
| `python lineage.py brief --lead L001` | Generate a compact token-efficient Sprint Brief for AI research agents |
| `python lineage.py search "Миргород"` | Search local dual SQLite FTS5 + Daitch-Mokotoff Cyrillic phonetic index |
| `python lineage.py gate --all` | Run deterministic chronology, biology, homonym, and source-independence checks |
| `python lineage.py dossier` | Generate an archival research plan and official Ukrainian state archive inquiry draft |

### Visualization & Export
| Command | Purpose |
| --- | --- |
| `python lineage.py tree` | Build offline HTML atlases (`exports/family_tree_private.html` & redacted `exports/family_tree_public.html`) |
| `python lineage.py analyze` | Generate graph health, biological plausibility, kinship, and Brick-Wall ROI reports |
| `python lineage.py export-nlm` | Export a 105-year living-redacted NotebookLM bundle (`exports/notebooklm/`) |
| `python lineage.py checkpoint` | Run full validation, GEDCOM 7.0.18 export, redaction, HTML tree, and report sync |

### Quality & Testing
| Command | Purpose |
| --- | --- |
| `python lineage.py quality` | Run recursive AST, security, skill, HTML, PowerShell, and Markdown CLI flag audit |
| `python lineage.py test` | Run the full automated unit, concurrency, and privacy test suite |
| `python lineage.py manifest verify --strict-extra` | Verify repository files against canonical SHA-256 `RELEASE_MANIFEST.json` |

### Direct Script Utilities

- `python scripts/gedcom_tools.py validate sample_data/family.ged` — Validate GEDCOM 5.5.1 or 7.0 syntax and xrefs
- `python scripts/gedcom_tools.py date 1886-10-04 --to-gregorian` — Exact Julian Day Number (JDN) Old-to-New Style conversion (including 1700/1800/1900 Julian leap days)
- `python scripts/gedcom_fix_provenance.py sample_data/family.ged --export-gedcom7 exports/demo_ged7.ged` — Export deterministic GEDCOM 7.0.18 (UTF-8 BOM, lifted top-level `OBJE`)
- `python scripts/hash_artifact.py sample_data/family.ged` — Compute SHA-256 checksums for archival scans
- `python scripts/table_index.py parish.csv --query "Коваленко"` — Search CSV/TSV/XLSX indexes with name variants
- `python scripts/scan_montage.py scans/folder` — Build numbered contact sheets for archival scan triage (requires optional `Pillow`)

---

## Project Structure

```text
lineage-kit/
├── lineage.py                  # Unified CLI entry point
├── setup.ps1 / setup.sh        # One-click Windows 11 & macOS/Linux setup
├── opencode.json               # Portable local MCP config for OpenCode
├── pyproject.toml              # Packaging & optional extras (ocr, fast, tls, dev)
├── sample_data/                # 100% synthetic Ukrainian demo dataset (safe in Git)
├── scripts/                    # Core engines (GEDCOM, GPS gate, tree builder, MCP, leak guard)
├── references/                 # Archival & evidence protocol guides
├── docs/                       # Onboarding, algorithm & launch documentation
├── tests/                      # Privacy, anti-leak & smoke test suite
└── .github/workflows/          # CI tests (Linux/Windows, Py 3.11-3.13) & GitHub Pages demo
```

## Testing & Contributing

Run the full verification suite locally:

```bash
python lineage.py doctor
python lineage.py quality
python lineage.py leak-scan --mode working-tree
python -m unittest discover -s tests -v
python lineage.py test
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) for contribution rules and security reporting.

## Credits & License

Released under the [MIT License](LICENSE). See [NOTICE.md](NOTICE.md) for third-party MIT attributions. Synthetic fixtures in `sample_data/` contain 100% fictional records with zero real personal data.
