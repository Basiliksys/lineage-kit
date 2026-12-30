#!/usr/bin/env python3
"""Defense-in-Depth Data-Leak Prevention (DLP) & Privacy Auditor for Lineage Kit.

Protects both repository maintainers and downstream users from accidentally
committing, pushing, or exporting personal genealogy trees, living relatives' PII,
archival scans, local machine paths, personal emails, or API secrets.

Modes:
  --mode staged        Scan staged Git index (`git diff --cached` / `git ls-files -c`) [pre-commit]
  --mode pre-push      Scan commits about to be pushed (reads git pre-push tuples from stdin)
  --mode working-tree  Scan all tracked & unignored files in the repository working tree
  --mode history       Scan EVERY reachable commit & blob across all Git branches/tags
  --mode exports       Verify >=105-year fail-closed living-person isolation & CSP on exports/
  --mode all           Run working-tree + history + exports checks
  --install-hooks      Configure `git config --local core.hooksPath .githooks` & executable bits
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

MIN_SAFE_CUTOFF_YEARS = 105
SYNTHETIC_MARKER = "SYNTHETIC_DEMO_DATASET"

ALLOWED_GITKEEP_PATHS = frozenset({"exports/.gitkeep", "scans/.gitkeep", "data/.gitkeep", "reports/.gitkeep"})
FORBIDDEN_DIR_PREFIXES = ("data/", "exports/", "reports/", "scans/", "backups/", "inbox/", "output/", "cache/")
FORBIDDEN_EXACT_FILES = frozenset({".env", "lineage.config.json", "opencode.local.json"})
ALLOWED_EXAMPLE_ENV = frozenset({".env.example", "omniroute.hardened.env.example"})
FORBIDDEN_DB_OR_GED_EXTS = (".ged", ".gedcom", ".gdz", ".gramps", ".rmgc", ".sqlite", ".sqlite3", ".db")
FORBIDDEN_SCAN_BINARY_EXTS = (".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
ALLOWED_ASSET_PREFIXES = ("sample_data/", "assets/", "heraldry/")

BINARY_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"%PDF-", "PDF_BINARY_OUTSIDE_ALLOWED"),
    (b"\x89PNG\r\n\x1a\n", "PNG_BINARY_OUTSIDE_ALLOWED"),
    (b"\xff\xd8\xff", "JPEG_BINARY_OUTSIDE_ALLOWED"),
    (b"SQLite format 3\x00", "SQLITE_DB_TRACKED"),
)

GEDCOM_INDI_RE = re.compile(r"^0\s+@I\d+@\s+INDI\b", re.MULTILINE)
GEDCOM_FAM_RE = re.compile(r"^0\s+@F\d+@\s+FAM\b", re.MULTILINE)
GEDCOM_HEAD_RE = re.compile(r"^0\s+HEAD\b", re.MULTILINE)
GEDCOM_GEDC_RE = re.compile(r"^1\s+GEDC\b", re.MULTILINE)

SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SECRET_GOOGLE_API_KEY", re.compile(r"\bAIzaSy[0-9A-Za-z_-]{33,39}\b")),
    ("SECRET_OPENAI_ANTHROPIC_KEY", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,}\b")),
    ("SECRET_GITHUB_PAT", re.compile(r"\b(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("SECRET_AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("SECRET_PRIVATE_KEY_PEM", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("SECRET_STATIC_NTFY_TOPIC", re.compile(r"https?://ntfy\.sh/(?!example\b|your-topic\b|<)[A-Za-z0-9_-]{6,}", re.I)),
)

PERSONAL_PATH_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PII_WINDOWS_USER_PATH",
        re.compile(
            r"\b[A-Za-z]:[/\\]+Users[/\\]+(?!Public\b|Default\b|All Users\b|runneradmin\b|USERNAME\b|\.\.|<|\$)[A-Za-z0-9._-]{2,}",
            re.I,
        ),
    ),
    (
        "PII_POSIX_USER_PATH",
        re.compile(
            r"(?<![A-Za-z0-9_])/(?:Users|home)/(?!Shared\b|runner\b|ubuntu\b|spark\b|user\b|<|\$)[A-Za-z0-9._-]{2,}/(?:Documents|Desktop|Downloads|Google Drive|OneDrive|Dropbox|Lineage)",
            re.I,
        ),
    ),
)

PERSONAL_EMAIL_RE = re.compile(
    r"\b([A-Za-z0-9._%+-]{2,})@(gmail\.com|googlemail\.com|ukr\.net|i\.ua|meta\.ua|yahoo\.com|outlook\.com|hotmail\.com|icloud\.com|proton\.me|protonmail\.com|mail\.ru|yandex\.[a-z]+)\b",
    re.I,
)


def _redact_preview(val: str) -> str:
    s = val.strip()
    if len(s) <= 8:
        return "***"
    if "@" in s:
        local, _, dom = s.partition("@")
        return f"{local[:2]}***@{dom}"
    return f"{s[:5]}***{s[-2:]}"


def is_forbidden_repo_path(rel_posix: str) -> str | None:
    if rel_posix in ALLOWED_GITKEEP_PATHS or rel_posix in ALLOWED_EXAMPLE_ENV:
        return None
    if rel_posix in FORBIDDEN_EXACT_FILES or rel_posix.endswith(".local.json"):
        return "FORBIDDEN_CONFIG_OR_SECRET_FILE"
    base_name = rel_posix.rsplit("/", 1)[-1]
    if (base_name == ".env" or base_name.startswith(".env.")) and base_name not in ALLOWED_EXAMPLE_ENV:
        return "FORBIDDEN_ENV_FILE"
    if any(rel_posix.startswith(pref) for pref in FORBIDDEN_DIR_PREFIXES):
        return "FORBIDDEN_PRIVATE_DIRECTORY"
    low = rel_posix.lower()
    if low.endswith(FORBIDDEN_DB_OR_GED_EXTS) and not rel_posix.startswith("sample_data/"):
        return "FORBIDDEN_GEDCOM_OR_DB_OUTSIDE_SAMPLE"
    if low.endswith(FORBIDDEN_SCAN_BINARY_EXTS) and not any(rel_posix.startswith(p) for p in ALLOWED_ASSET_PREFIXES):
        return "FORBIDDEN_SCAN_MEDIA_OUTSIDE_ASSETS"
    return None


def scan_blob_bytes(rel_posix: str, raw: bytes) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    path_rule = is_forbidden_repo_path(rel_posix)
    if path_rule:
        findings.append({"rule": path_rule, "file": rel_posix, "line": 0, "preview": rel_posix})
        return findings

    if not any(rel_posix.startswith(p) for p in ALLOWED_ASSET_PREFIXES):
        for sig, rule_id in BINARY_SIGNATURES:
            if raw.startswith(sig):
                findings.append({"rule": rule_id, "file": rel_posix, "line": 0, "preview": rel_posix})
                return findings

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return findings

    # Raw GEDCOM check outside sample_data/ and test synthetic inline snippets
    is_test_script = rel_posix.startswith(("scripts/test_", "tests/test_")) or rel_posix == "scripts/leak_guard.py"
    if not rel_posix.startswith("sample_data/") and not is_test_script:
        has_ged = (GEDCOM_HEAD_RE.search(text) and GEDCOM_GEDC_RE.search(text)) or (
            GEDCOM_INDI_RE.search(text) and GEDCOM_FAM_RE.search(text)
        )
        if has_ged and SYNTHETIC_MARKER not in text and not rel_posix.endswith(".md"):
            findings.append({
                "rule": "RAW_GEDCOM_OUTSIDE_SAMPLE_DATA",
                "file": rel_posix,
                "line": 1,
                "preview": "GEDCOM INDI/FAM records without SYNTHETIC_DEMO_DATASET marker",
            })

    for lineno, line in enumerate(text.splitlines(), 1):
        for rule_id, pat in SECRET_RULES:
            m = pat.search(line)
            if m and not is_test_script:
                findings.append({
                    "rule": rule_id,
                    "file": rel_posix,
                    "line": lineno,
                    "preview": _redact_preview(m.group(0)),
                })
        if not is_test_script:
            for rule_id, pat in PERSONAL_PATH_RULES:
                m = pat.search(line)
                if m:
                    findings.append({
                        "rule": rule_id,
                        "file": rel_posix,
                        "line": lineno,
                        "preview": _redact_preview(m.group(0)),
                    })
        m_email = PERSONAL_EMAIL_RE.search(line)
        if m_email and not is_test_script:
            findings.append({
                "rule": "PII_PERSONAL_EMAIL",
                "file": rel_posix,
                "line": lineno,
                "preview": _redact_preview(m_email.group(0)),
            })

    return findings


def _git_available(repo_root: Path) -> bool:
    return (repo_root / ".git").exists()


def scan_staged(repo_root: Path) -> list[dict[str, Any]]:
    if not _git_available(repo_root):
        return []
    proc = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        cwd=str(repo_root),
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return [{"rule": "GIT_INDEX_ERROR", "file": ".git", "line": 0, "preview": "git diff --cached failed"}]
    findings: list[dict[str, Any]] = []
    paths = [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\x00") if p]
    for rel in paths:
        show = subprocess.run(
            ["git", "show", f":{rel}"],
            cwd=str(repo_root),
            capture_output=True,
            check=False,
        )
        raw = show.stdout if show.returncode == 0 else (repo_root / rel).read_bytes()
        findings.extend(scan_blob_bytes(rel, raw))
    return findings


def scan_working_tree(repo_root: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if _git_available(repo_root):
        # 1. Check all tracked files (catches git add -f even inside ignored dirs!)
        tracked = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=str(repo_root),
            capture_output=True,
            check=False,
        )
        untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=str(repo_root),
            capture_output=True,
            check=False,
        )
        rels = sorted({
            p.decode("utf-8", errors="replace")
            for blob in (tracked.stdout, untracked.stdout)
            for p in blob.split(b"\x00")
            if p
        })
        for rel in rels:
            fp = repo_root / rel
            if fp.is_file():
                findings.extend(scan_blob_bytes(rel, fp.read_bytes()))
        return findings

    # Non-git directory fallback: scan non-ignored project files
    skip_dirs = {".git", "__pycache__", ".venv", ".venv_htr", "venv", "node_modules", "data", "exports", "reports", "scans", "backups", "inbox", "output", "cache", "temp", "tmp"}
    for fp in sorted(repo_root.rglob("*")):
        if not fp.is_file():
            continue
        rel_parts = fp.relative_to(repo_root).parts
        if any(part in skip_dirs for part in rel_parts[:-1]):
            continue
        rel = fp.relative_to(repo_root).as_posix()
        if rel in FORBIDDEN_EXACT_FILES:
            continue
        findings.extend(scan_blob_bytes(rel, fp.read_bytes()))
    return findings


def _scan_commit_list(repo_root: Path, rev_args: list[str]) -> list[dict[str, Any]]:
    if not _git_available(repo_root):
        return []
    findings: list[dict[str, Any]] = []
    # Check commit author/committer emails as well
    log_proc = subprocess.run(
        ["git", "log", *rev_args, "--format=%H|%ae|%ce|%s"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    for line in log_proc.stdout.splitlines():
        parts = line.split("|", 3)
        if len(parts) < 4:
            continue
        sha, ae, ce, subj = parts
        for em in (ae, ce):
            if PERSONAL_EMAIL_RE.search(em):
                findings.append({
                    "rule": "GIT_HISTORY_PERSONAL_AUTHOR_EMAIL",
                    "file": f"commit:{sha[:10]}",
                    "line": 0,
                    "preview": _redact_preview(em),
                })

    objs = subprocess.run(
        ["git", "rev-list", "--objects", *rev_args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    seen_blobs: set[tuple[str, str]] = set()
    for row in objs.stdout.splitlines():
        oid, _, rel = row.partition(" ")
        rel = rel.strip()
        if not oid or not rel or (oid, rel) in seen_blobs:
            continue
        seen_blobs.add((oid, rel))
        path_rule = is_forbidden_repo_path(rel)
        if path_rule:
            findings.append({"rule": f"HISTORY_{path_rule}", "file": f"{rel}@{oid[:8]}", "line": 0, "preview": rel})
            continue
        cat = subprocess.run(
            ["git", "cat-file", "-p", oid],
            cwd=str(repo_root),
            capture_output=True,
            check=False,
        )
        if cat.returncode == 0:
            for f in scan_blob_bytes(rel, cat.stdout):
                f["file"] = f"{f['file']}@{oid[:8]}"
                findings.append(f)
    return findings


def scan_history(repo_root: Path) -> list[dict[str, Any]]:
    return _scan_commit_list(repo_root, ["--all"])


def scan_pre_push(repo_root: Path, stdin_text: str) -> list[dict[str, Any]]:
    zero_oid = "0" * 40
    revs: list[str] = []
    for line in stdin_text.splitlines():
        parts = line.strip().split()
        if len(parts) != 4:
            continue
        _local_ref, local_oid, _remote_ref, remote_oid = parts
        if local_oid == zero_oid:
            continue
        if remote_oid == zero_oid:
            revs.extend([local_oid, "--not", "--remotes"])
        else:
            revs.append(f"{remote_oid}..{local_oid}")
    if not revs:
        return []
    return _scan_commit_list(repo_root, revs)


def scan_exports_privacy(repo_root: Path, cutoff_years: int = 105, allow_unsafe_cutoff: bool = False) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if cutoff_years < MIN_SAFE_CUTOFF_YEARS and not allow_unsafe_cutoff:
        findings.append({
            "rule": "UNSAFE_LIVING_CUTOFF",
            "file": "exports/",
            "line": 0,
            "preview": f"cutoff_years={cutoff_years} < {MIN_SAFE_CUTOFF_YEARS}",
        })
        return findings

    ged_path = repo_root / "data" / "family.ged"
    if not ged_path.is_file():
        ged_path = repo_root / "sample_data" / "family.ged"
    if not ged_path.is_file():
        return findings

    import gedcom_tools as gt
    records, _ = gt.parse_gedcom(ged_path)
    current_year = 2026
    living_ids = {
        r.xref for r in records
        if r.tag == "INDI" and r.xref and gt.is_living(r, current_year=current_year, cutoff_years=cutoff_years)
    }
    leak_pattern = gt.collect_living_name_patterns(records, living_ids)

    exports_dir = repo_root / "exports"
    if exports_dir.is_dir():
        for fp in sorted(exports_dir.rglob("*")):
            if not fp.is_file() or fp.name == ".gitkeep":
                continue
            rel = fp.relative_to(repo_root).as_posix()
            try:
                txt = fp.read_text(encoding="utf-8")
            except Exception:
                continue
            if fp.suffix.lower() == ".html" and "connect-src 'none'" not in txt:
                findings.append({
                    "rule": "EXPORT_HTML_MISSING_CSP_LOCK",
                    "file": rel,
                    "line": 1,
                    "preview": "HTML export missing connect-src 'none' Content-Security-Policy",
                })
            is_public_artifact = ("public" in fp.name.lower()) or ("notebooklm" in rel.lower())
            if is_public_artifact and leak_pattern is not None:
                m = leak_pattern.search(txt)
                if m:
                    findings.append({
                        "rule": "PUBLIC_EXPORT_LIVING_PII_LEAK",
                        "file": rel,
                        "line": 1,
                        "preview": _redact_preview(m.group(0)),
                    })
    return findings


def install_hooks(repo_root: Path) -> dict[str, Any]:
    hooks_dir = repo_root / ".githooks"
    if not hooks_dir.is_dir():
        return {"ok": False, "error": f"Missing {hooks_dir}"}
    for name in ("pre-commit", "pre-push"):
        hp = hooks_dir / name
        if hp.is_file() and os.name != "nt":
            hp.chmod(0o755)
    if not _git_available(repo_root):
        return {"ok": True, "installed": False, "detail": "Not a git repository yet (.githooks ready when git init runs)"}
    proc = subprocess.run(
        ["git", "config", "--local", "core.hooksPath", ".githooks"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    ok = proc.returncode == 0
    return {"ok": ok, "installed": ok, "hooks_path": ".githooks", "stderr": proc.stderr.strip()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lineage Kit Defense-in-Depth Data-Leak Guard & Privacy Auditor")
    parser.add_argument("--repo-root", type=Path, default=SCRIPT_DIR.parent, help="Repository root path")
    parser.add_argument(
        "--mode",
        choices=("staged", "pre-push", "working-tree", "history", "exports", "all"),
        default="all",
        help="Scan surface mode",
    )
    parser.add_argument("--cutoff-years", type=int, default=MIN_SAFE_CUTOFF_YEARS, help="Living-person privacy cutoff (>=105)")
    parser.add_argument("--allow-unsafe-cutoff", action="store_true", help="Override 105-year minimum cutoff check")
    parser.add_argument("--install-hooks", action="store_true", help="Configure git core.hooksPath=.githooks")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    if args.install_hooks:
        res = install_hooks(repo_root)
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            status = "OK" if res["ok"] else "ERROR"
            print(f"[{status}] Git leak-guard hooks: {res.get('hooks_path') or res.get('detail') or res.get('error')}")
        return 0 if res["ok"] else 1

    findings: list[dict[str, Any]] = []
    if args.mode == "staged":
        findings.extend(scan_staged(repo_root))
    elif args.mode == "pre-push":
        stdin_data = sys.stdin.read() if not sys.stdin.isatty() else ""
        findings.extend(scan_pre_push(repo_root, stdin_data))
    elif args.mode == "working-tree":
        findings.extend(scan_working_tree(repo_root))
    elif args.mode == "history":
        findings.extend(scan_history(repo_root))
    elif args.mode == "exports":
        findings.extend(scan_exports_privacy(repo_root, args.cutoff_years, args.allow_unsafe_cutoff))
    elif args.mode == "all":
        findings.extend(scan_working_tree(repo_root))
        findings.extend(scan_history(repo_root))
        findings.extend(scan_exports_privacy(repo_root, args.cutoff_years, args.allow_unsafe_cutoff))

    report = {
        "ok": len(findings) == 0,
        "mode": args.mode,
        "cutoff_years": args.cutoff_years,
        "findings_count": len(findings),
        "findings": findings,
    }
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if report["ok"]:
            print(f"[OK  ] leak-scan ({args.mode}): 0 privacy/secret/GEDCOM leaks detected (cutoff={args.cutoff_years}y)")
        else:
            print(f"[BLOCK] leak-scan ({args.mode}): {len(findings)} violation(s) blocked:", file=sys.stderr)
            for f in findings[:25]:
                print(f"  - {f['rule']} | {f['file']}:{f['line']} | {f['preview']}", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
