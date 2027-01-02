#!/usr/bin/env python3
"""Unified CLI entrypoint for Lineage Kit v1.0.0 (zero third-party dependencies).

Subcommands:
  doctor         Verify GEDCOM, evidence, MCP config, and exports/reports privacy
  env-doctor     Verify Python runtime, SQLite FTS5, UTF-8, and optional packages
  init           Initialize local gitignored data/, config, Git leak-guard hooks, and FTS5 index
  init-workspace Initialize an isolated private family workspace outside the repo
  install-hooks  Activate .githooks/pre-commit and .githooks/pre-push leak guards
  leak-scan      Run Defense-in-Depth PII / GEDCOM / secret / Git-history / CSP leak scan
  privacy-audit  Alias for leak-scan
  brief          Generate compact Sprint Brief for a lead or target
  search         Query local FTS5 + Daitch-Mokotoff index
  tree           Regenerate interactive offline HTML family trees (public & private)
  analyze        Run lineage_analyzer.py health/kinship report
  dossier        Build brick-wall archival dossier via archive_dossier_builder.py
  export-nlm     Export redacted NotebookLM source bundle (>=105-year cutoff)
  gate           Run GPS Verification Gate on staging candidates
  checkpoint     Run full validation, GEDCOM 7 export, redaction, HTML tree & report sync
  quality        Run recursive AST, security, skill & doc quality gate
  test           Run full unittest suite across scripts/test_*.py and tests/test_*.py
  manifest       Build or verify canonical SHA-256 RELEASE_MANIFEST.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__version__ = "1.0.0"

REPO_ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
DEFAULT_MANIFEST = REPO_ROOT / "RELEASE_MANIFEST.json"

MANIFEST_EXCLUDE_DIRS = frozenset({
    ".git",
    "__pycache__",
    ".venv",
    ".venv_htr",
    "venv",
    "node_modules",
    "data",
    "reports",
    "scans",
    "exports",
    "inbox",
    "output",
    "cache",
    "temp",
    "tmp",
    "backups",
    "tools",
    "dist",
    "build",
})
MANIFEST_EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".bak", ".verify.json", ".lock", ".tmp")
MANIFEST_EXCLUDE_FILES = frozenset({
    ".env",
    "lineage.config.json",
    "opencode.local.json",
    "RELEASE_MANIFEST.json",
    "CHECKPOINT_11_MANIFEST.json",
})


def _atomic_write_json(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _run_script(script_name: str, extra_args: list[str]) -> int:
    script_path = SCRIPTS_DIR / script_name
    if not script_path.is_file():
        print(f"[ERROR] Script not found: {script_path}", file=sys.stderr)
        return 1
    cmd = [sys.executable, "-X", "utf8", str(script_path), *extra_args]
    return subprocess.run(cmd, cwd=str(REPO_ROOT), check=False).returncode


def _iter_release_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in MANIFEST_EXCLUDE_DIRS and not d.endswith(".egg-info")
        )
        cur = Path(dirpath)
        for fname in filenames:
            path = cur / fname
            rel_posix = path.relative_to(root).as_posix()
            if rel_posix in MANIFEST_EXCLUDE_FILES or rel_posix.endswith(".local.json"):
                continue
            if (fname == ".env" or fname.startswith(".env.")) and fname not in (".env.example", "omniroute.hardened.env.example"):
                continue
            if fname.startswith(".") and fname.endswith(".lock"):
                continue
            if rel_posix.endswith(MANIFEST_EXCLUDE_SUFFIXES):
                continue
            files.append(path)
    files.sort(key=lambda p: p.relative_to(root).as_posix().lower())
    return files


def build_manifest(root: Path, out_path: Path) -> dict[str, Any]:
    entries: dict[str, dict[str, Any]] = {}
    for p in _iter_release_files(root):
        raw = p.read_bytes()
        rel = p.relative_to(root).as_posix()
        entries[rel] = {
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    manifest = {
        "schema_version": 2,
        "release": f"lineage-kit-v{__version__}",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "file_count": len(entries),
        "files": entries,
    }
    _atomic_write_json(out_path, manifest)
    return manifest


def verify_manifest(root: Path, manifest_path: Path) -> dict[str, Any]:
    if not manifest_path.is_file():
        return {"ok": False, "error": f"Manifest not found: {manifest_path}", "drift": [], "missing": [], "extra": []}
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected: dict[str, dict[str, Any]] = data.get("files", {})
    drift: list[str] = []
    missing: list[str] = []
    for rel, meta in sorted(expected.items()):
        p = root / rel
        if not p.is_file():
            missing.append(rel)
            continue
        raw = p.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if sha != meta.get("sha256") or len(raw) != meta.get("bytes"):
            drift.append(rel)
    actual_rels = {p.relative_to(root).as_posix() for p in _iter_release_files(root)}
    extra = sorted(actual_rels - set(expected.keys()))
    ok = not drift and not missing
    return {
        "ok": ok,
        "release": data.get("release"),
        "checked": len(expected),
        "drift": drift,
        "missing": missing,
        "extra": extra,
    }


def _cmd_manifest(argv: list[str]) -> int:
    mp = argparse.ArgumentParser(prog="lineage manifest", description="Build or verify SHA-256 release manifest.")
    sub = mp.add_subparsers(dest="action", required=True)
    pb = sub.add_parser("build", help="Generate canonical RELEASE_MANIFEST.json")
    pb.add_argument("--out", type=Path, default=DEFAULT_MANIFEST)
    pv = sub.add_parser("verify", help="Verify repository files against manifest")
    pv.add_argument("--file", type=Path, default=DEFAULT_MANIFEST)
    pv.add_argument("--strict-extra", action="store_true", help="Fail if untracked release files exist")
    args = mp.parse_args(argv)

    if args.action == "build":
        m = build_manifest(REPO_ROOT, args.out)
        print(json.dumps({"ok": True, "out": str(args.out), "file_count": m["file_count"]}, ensure_ascii=False))
        return 0
    res = verify_manifest(REPO_ROOT, args.file)
    if args.strict_extra and res.get("extra"):
        res["ok"] = False
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lineage",
        description="Unified CLI for Lineage Kit v1.0.0 (Privacy-First Ukrainian Genealogy & Archival Suite).",
    )
    parser.add_argument("--version", action="version", version=f"lineage-kit {__version__}")
    parser.add_argument(
        "command",
        choices=(
            "doctor",
            "env-doctor",
            "init",
            "init-workspace",
            "install-hooks",
            "leak-scan",
            "privacy-audit",
            "brief",
            "search",
            "tree",
            "analyze",
            "dossier",
            "export-nlm",
            "gate",
            "checkpoint",
            "quality",
            "test",
            "manifest",
        ),
        help="Subcommand to execute",
    )
    parser.add_argument("args", nargs=argparse.REMAINDER, help="Arguments forwarded to the subcommand")

    ns = parser.parse_args(argv)
    rest = list(ns.args)
    if rest and rest[0] == "--":
        rest = rest[1:]

    if ns.command == "doctor":
        return _run_script("research_engine.py", ["doctor", *rest])
    if ns.command == "env-doctor":
        return _run_script("bootstrap_lineage.py", ["doctor", *rest])
    if ns.command == "init":
        return _run_script("bootstrap_lineage.py", ["init", *rest])
    if ns.command == "init-workspace":
        return _run_script("init_workspace.py", rest)
    if ns.command == "install-hooks":
        return _run_script("leak_guard.py", ["--install-hooks", *rest])
    if ns.command in ("leak-scan", "privacy-audit"):
        return _run_script("leak_guard.py", rest)
    if ns.command == "brief":
        return _run_script("research_engine.py", ["brief", *rest])
    if ns.command == "search":
        return _run_script("lineage_fts_index.py", ["search", *rest])
    if ns.command == "tree":
        return _run_script("build_tree.py", rest)
    if ns.command == "analyze":
        return _run_script("lineage_analyzer.py", rest)
    if ns.command == "dossier":
        return _run_script("archive_dossier_builder.py", rest)
    if ns.command == "export-nlm":
        return _run_script("export_notebooklm.py", rest)
    if ns.command == "gate":
        return _run_script("research_engine.py", ["gate", *rest])
    if ns.command == "checkpoint":
        return _run_script("research_engine.py", ["checkpoint", *rest])
    if ns.command == "quality":
        return _run_script("code_quality_gate.py", ["--dir", ".", *rest])
    if ns.command == "test":
        if "--parallel" in rest:
            return _run_script("run_parallel_tests.py", [a for a in rest if a != "--parallel"])
        rc1 = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py", *rest],
            cwd=str(REPO_ROOT),
            check=False,
        ).returncode
        if rc1 != 0 or rest:
            return rc1
        if (REPO_ROOT / "tests").is_dir() and any((REPO_ROOT / "tests").glob("test_*.py")):
            return subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                cwd=str(REPO_ROOT),
                check=False,
            ).returncode
        return 0
    if ns.command == "manifest":
        return _cmd_manifest(rest)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
