#!/usr/bin/env python3
"""Zero-dependency turnkey bootstrap & preflight doctor for Lineage Kit.

Designed so any user can clone/unzip Lineage Kit on Windows 11, macOS, or Linux
and run a full deep genealogy workspace in 60 seconds with automatic privacy protection:
  - `python scripts/bootstrap_lineage.py doctor`      : verify Python, SQLite FTS5, UTF-8, Git hooks
  - `python scripts/bootstrap_lineage.py init`        : seed local gitignored data/, install .githooks, index FTS5
  - `python scripts/bootstrap_lineage.py mcp-config`  : emit ready-to-paste absolute-path MCP JSON config
"""
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///

from __future__ import annotations

import argparse
import importlib.util
import json
import locale
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any


def check_fts5_support() -> bool:
    try:
        with closing(sqlite3.connect(":memory:")) as con, con:
            con.execute("CREATE VIRTUAL TABLE _fts5_probe USING fts5(x)")
        return True
    except sqlite3.Error:
        return False


def run_doctor(repo_dir: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    py_ok = sys.version_info >= (3, 11)
    checks.append({
        "name": "python_version",
        "required": True,
        "status": "OK" if py_ok else "FAIL",
        "detail": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro} ({sys.executable})",
    })

    fts5_ok = check_fts5_support()
    checks.append({
        "name": "sqlite_fts5",
        "required": True,
        "status": "OK" if fts5_ok else "FAIL",
        "detail": f"SQLite {sqlite3.sqlite_version} FTS5={'enabled' if fts5_ok else 'missing'}",
    })

    enc = locale.getpreferredencoding(False)
    utf8_ok = "utf" in enc.lower() or os.environ.get("PYTHONUTF8") == "1"
    checks.append({
        "name": "utf8_locale",
        "required": False,
        "status": "OK" if utf8_ok else "WARN",
        "detail": f"preferred={enc}, stdout={getattr(sys.stdout, 'encoding', 'unknown')} (tip: set PYTHONUTF8=1 on Windows)",
    })

    if (repo_dir / ".git").exists():
        proc = subprocess.run(
            ["git", "config", "--local", "--get", "core.hooksPath"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        hp = proc.stdout.strip()
        hooks_ok = hp == ".githooks"
        checks.append({
            "name": "git_leak_guard_hooks",
            "required": False,
            "status": "OK" if hooks_ok else "WARN",
            "detail": f"core.hooksPath={hp}" if hooks_ok else "not activated yet (run `python lineage.py init` or `python lineage.py install-hooks`)",
        })

    pil_ok = importlib.util.find_spec("PIL") is not None
    checks.append({
        "name": "pillow_optional",
        "required": False,
        "status": "OK" if pil_ok else "WARN",
        "detail": "installed (scan preprocessing & montages enabled)" if pil_ok else "not installed (graceful fallback: GEDCOM/FTS5/HTML/MCP still work)",
    })

    cfg_path = repo_dir / "lineage.config.json"
    example_path = repo_dir / "lineage.config.example.json"
    checks.append({
        "name": "config_file",
        "required": False,
        "status": "OK" if (cfg_path.is_file() or example_path.is_file()) else "WARN",
        "detail": str(cfg_path if cfg_path.is_file() else example_path),
    })

    ok = all(c["status"] != "FAIL" for c in checks if c["required"])
    return {"ok": ok, "repo_dir": str(repo_dir.resolve()), "checks": checks}


def init_workspace(repo_dir: Path, demo: bool = True, force: bool = False) -> dict[str, Any]:
    created_dirs: list[str] = []
    for sub in ("data", "data/cache", "exports", "reports", "scans", "backups", "lessons"):
        d = repo_dir / sub
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created_dirs.append(sub)
            if os.name != "nt" and sub in ("data", "backups", "scans"):
                try:
                    d.chmod(0o700)
                except OSError:
                    pass

    # Seed local gitignored data/ from synthetic sample_data/ only if data/family.ged is absent
    seeded_files: list[str] = []
    sample_dir = repo_dir / "sample_data"
    data_dir = repo_dir / "data"
    if sample_dir.is_dir() and (force or not (data_dir / "family.ged").is_file()):
        for sp in sorted(sample_dir.iterdir()):
            if sp.is_file():
                dst = data_dir / sp.name
                if force or not dst.exists():
                    shutil.copy2(sp, dst)
                    seeded_files.append(sp.name)

    cfg_path = repo_dir / "lineage.config.json"
    example_path = repo_dir / "lineage.config.example.json"
    if (force or not cfg_path.is_file()) and example_path.is_file():
        cfg = json.loads(example_path.read_text(encoding="utf-8"))
        cfg["profile"] = "demo" if demo else "personal"
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    scripts_dir = (repo_dir / "scripts") if (repo_dir / "scripts").is_dir() else repo_dir
    if str(scripts_dir.resolve()) not in sys.path:
        sys.path.insert(0, str(scripts_dir.resolve()))

    # Activate .githooks leak-guard automatically
    hooks_res: dict[str, Any] = {}
    if (scripts_dir / "leak_guard.py").is_file():
        import leak_guard as lg
        hooks_res = lg.install_hooks(repo_dir)

    # Seed self-improving playbook & active digest
    lessons_res: dict[str, Any] = {}
    if (scripts_dir / "self_improve_engine.py").is_file():
        import self_improve_engine as sie
        pb_path = repo_dir / "lessons" / "lessons_playbook.jsonl"
        lessons_res = sie.init_playbook(pb_path, force=False)
        digest = sie.render_active_digest(pb_path)
        (repo_dir / "lessons" / "active_lessons_digest.md").write_text(digest, encoding="utf-8")

    # Build FTS5 index
    fts_res: dict[str, Any] = {}
    src_dir = data_dir if (data_dir / "family.ged").is_file() else (sample_dir if sample_dir.is_dir() else repo_dir)
    if (scripts_dir / "lineage_fts_index.py").is_file():
        import lineage_fts_index as fts
        db_dir = data_dir / "cache"
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = db_dir / ("demo_fts.db" if demo else "lineage_fts.db")
        fts_res = fts.build_index(src_dir, db_path, force=False)

    return {
        "ok": True,
        "profile": "demo" if demo else "personal",
        "created_dirs": created_dirs,
        "seeded_sample_files": seeded_files,
        "config_path": str(cfg_path),
        "git_hooks": hooks_res,
        "lessons": lessons_res,
        "fts5": fts_res,
        "living_cutoff_years": 105,
    }


def generate_mcp_config(repo_dir: Path, redact_living: bool = False) -> dict[str, Any]:
    """Generate Windows/macOS/Linux-safe MCP host config with absolute forward-slash paths."""
    root = repo_dir.resolve()
    py_bin = Path(sys.executable).resolve().as_posix()
    s_dir = (root / "scripts") if (root / "scripts" / "lineage_mcp.py").is_file() else root
    mcp_script = (s_dir / "lineage_mcp.py").as_posix()
    data_dir = (root / "data").as_posix() if (root / "data").is_dir() else root.as_posix()
    args = [mcp_script, "--data-dir", data_dir]
    if redact_living:
        args.append("--redact-living")
    return {
        "mcpServers": {
            "lineage-kit": {
                "command": py_bin,
                "args": args,
                "env": {"PYTHONUTF8": "1"},
            }
        }
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turnkey bootstrap & doctor for Lineage Kit")
    parser.add_argument("--dir", type=Path, default=Path("."), help="Repository root directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="Verify runtime, SQLite FTS5, UTF-8, and Git leak-guard hooks")
    p_doc.add_argument("--json", action="store_true", dest="as_json")

    p_init = sub.add_parser("init", help="Initialize gitignored data/, Git hooks, config, lessons, and FTS5")
    p_init.add_argument("--demo", action="store_true", help="Seed synthetic sample_data/ dataset into local data/")
    p_init.add_argument("--personal", action="store_true", help="Mark config profile as personal")
    p_init.add_argument("--force", action="store_true", help="Re-seed sample files into data/")

    p_mcp = sub.add_parser("mcp-config", help="Print ready-to-paste MCP server JSON config with absolute paths")
    p_mcp.add_argument("--redact-living", action="store_true", help="Enable living-person redaction flag for cloud MCP hosts")

    args = parser.parse_args(argv)
    repo_dir = args.dir.resolve()

    if args.cmd == "doctor":
        res = run_doctor(repo_dir)
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for c in res["checks"]:
                print(f"[{c['status']:4s}] {c['name']}: {c['detail']}")
        return 0 if res["ok"] else 1
    if args.cmd == "init":
        demo = not args.personal
        res = init_workspace(repo_dir, demo=demo, force=args.force)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "mcp-config":
        print(json.dumps(generate_mcp_config(repo_dir, redact_living=args.redact_living), ensure_ascii=False, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
