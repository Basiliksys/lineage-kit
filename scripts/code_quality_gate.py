#!/usr/bin/env python3
"""Zero-dependency Recursive AST, Security, Skill, HTML & PowerShell Quality Gate for Lineage Kit.

Recursively audits Python modules, HTML deliverables, PowerShell scripts, and Agent Skills:
  - Python AST: no bare except:, no mutable default args, no shell=True, no unencoded open()/read_text()/write_text(),
    no bare contextlib.closing(sqlite3.connect(...)) without commit/transaction, no NUL bytes, valid syntax.
  - Skills (.agents/skills/, .opencode/skills/): zero stray .pyc/.pyo bytecode (PEP 552 hygiene),
    no broken relative script references inside SKILL.md.
  - Secrets: blocks committed Google/OpenAI/GitHub/PEM key patterns.
  - PowerShell: Set-StrictMode, ErrorActionPreference Stop, UTF-8 no-BOM helper.
  - HTML: CSP meta tag, prefers-reduced-motion, @media print, aria-live region, phonetic search, hash deep-link, fan export.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

SKIP_DIR_NAMES: frozenset[str] = frozenset({
    ".git",
    "__pycache__",
    "node_modules",
    "scans",
    "temp",
    "tmp",
    "exports",
    "sample_data",
    "tools",
    "backups",
    "inbox",
})

SKILL_ROOT_NAMES: tuple[str, ...] = (".agents/skills", ".opencode/skills")

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SEC_GOOGLE_API_KEY", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("SEC_OPENAI_KEY", re.compile(r"\bsk-(?:proj-)?[0-9A-Za-z\-_]{24,}")),
    ("SEC_GITHUB_PAT", re.compile(r"\bghp_[0-9A-Za-z]{36}\b")),
    ("SEC_PRIVATE_KEY", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)

SKILL_REF_RE = re.compile(
    r"`([A-Za-z0-9_.\-/]+?\.(?:py|ps1|sh|js|md|json|yaml|yml))`"
)


def _should_skip_dir(name: str) -> bool:
    low = name.lower()
    return low in SKIP_DIR_NAMES or low.startswith(".venv") or low == "cache"


HARDCODED_USER_PATH_RE = re.compile(r"(?i)\b[a-z]:[/\\]+users[/\\]+(?![\$<\{]|public\b|default\b)[a-z0-9._-]+")
STATIC_NTFY_TOPIC_RE = re.compile(r"https?://ntfy\.sh/(?![\$\{<])[A-Za-z0-9_-]{4,}")


def _is_direct_sqlite_connect(expr: ast.AST) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    f = expr.func
    return (
        (isinstance(f, ast.Attribute) and f.attr == "connect" and isinstance(f.value, ast.Name) and f.value.id == "sqlite3")
        or (isinstance(f, ast.Name) and f.id == "connect")
    )


def _is_closing_sqlite_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func_name = (
        node.func.id
        if isinstance(node.func, ast.Name)
        else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
    )
    if func_name != "closing" or not node.args:
        return False
    inner = node.args[0]
    if not isinstance(inner, ast.Call):
        return False
    if isinstance(inner.func, ast.Attribute) and inner.func.attr == "connect":
        if isinstance(inner.func.value, ast.Name) and inner.func.value.id == "sqlite3":
            return True
    return False


def _body_mutates_sqlite(body: list[ast.stmt], alias: str) -> bool:
    for stmt in body:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                if sub.func.attr in ("execute", "executemany", "executescript"):
                    if isinstance(sub.func.value, ast.Name) and sub.func.value.id == alias:
                        for arg in sub.args[:1]:
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                sql = arg.value.upper()
                                if any(k in sql for k in ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER")):
                                    return True
    return False


def _body_commits_sqlite(with_node: ast.With, item_idx: int, alias: str) -> bool:
    # Check `with closing(...) as conn, conn:`
    for later in with_node.items[item_idx + 1 :]:
        if isinstance(later.context_expr, ast.Name) and later.context_expr.id == alias:
            return True
    for stmt in with_node.body:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.With):
                for item in sub.items:
                    if isinstance(item.context_expr, ast.Name) and item.context_expr.id == alias:
                        return True
            elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                if sub.func.attr == "commit" and isinstance(sub.func.value, ast.Name) and sub.func.value.id == alias:
                    return True
    return False


def audit_python_file(path: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    raw = path.read_bytes()
    if b"\x00" in raw:
        findings.append({"file": path.name, "line": 0, "rule": "NUL_BYTE", "detail": "File contains NUL byte"})
        return findings
    src = raw.decode("utf-8")
    try:
        tree = ast.parse(src, filename=path.name)
    except SyntaxError as exc:
        findings.append({"file": path.name, "line": exc.lineno or 0, "rule": "SYNTAX_ERROR", "detail": str(exc)})
        return findings

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            findings.append({"file": path.name, "line": node.lineno, "rule": "BARE_EXCEPT", "detail": "bare except:"})
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    findings.append({
                        "file": path.name,
                        "line": node.lineno,
                        "rule": "MUTABLE_DEFAULT",
                        "detail": f"def {node.name}() has mutable default",
                    })
        elif isinstance(node, ast.With):
            for idx, item in enumerate(node.items):
                if _is_direct_sqlite_connect(item.context_expr):
                    findings.append({
                        "file": path.name,
                        "line": node.lineno,
                        "rule": "PY_SQLITE_WITH_CONNECT_NO_CLOSE",
                        "detail": "with sqlite3.connect(...) does NOT close connection on exit (leaks Windows 11 WAL lock); wrap in contextlib.closing()",
                    })
                if _is_closing_sqlite_call(item.context_expr) and isinstance(item.optional_vars, ast.Name):
                    alias = item.optional_vars.id
                    if _body_mutates_sqlite(node.body, alias) and not _body_commits_sqlite(node, idx, alias):
                        findings.append({
                            "file": path.name,
                            "line": node.lineno,
                            "rule": "PY_SQLITE_CLOSING_NO_COMMIT",
                            "detail": f"closing(sqlite3.connect()) mutates DB via '{alias}' without 'with {alias}:' or .commit()",
                        })
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    findings.append({
                        "file": path.name,
                        "line": node.lineno,
                        "rule": "SUBPROCESS_SHELL_TRUE",
                        "detail": "subprocess call with shell=True",
                    })
            if isinstance(node.func, ast.Name) and node.func.id == "open":
                kw_names = {k.arg for k in node.keywords}
                mode_val = None
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    mode_val = str(node.args[1].value)
                for k in node.keywords:
                    if k.arg == "mode" and isinstance(k.value, ast.Constant):
                        mode_val = str(k.value.value)
                is_binary = mode_val is not None and "b" in mode_val
                if not is_binary and "encoding" not in kw_names:
                    findings.append({
                        "file": path.name,
                        "line": node.lineno,
                        "rule": "OPEN_NO_ENCODING",
                        "detail": f"open() without explicit encoding (mode={mode_val})",
                    })
            elif isinstance(node.func, ast.Attribute) and node.func.attr in ("read_text", "write_text"):
                kw_names = {k.arg for k in node.keywords}
                if "encoding" not in kw_names:
                    findings.append({
                        "file": path.name,
                        "line": node.lineno,
                        "rule": "PATH_NO_ENCODING",
                        "detail": f".{node.func.attr}() without explicit encoding",
                    })

    # Secret & portability pattern guards (skip this gate file and test files that construct negative fixtures)
    if path.name != "code_quality_gate.py":
        for rule_id, pat in SECRET_PATTERNS:
            if pat.search(src):
                findings.append({
                    "file": path.name,
                    "line": 1,
                    "rule": rule_id,
                    "detail": f"Potential hardcoded secret matched {rule_id}",
                })
        if not path.name.startswith("test_"):
            for lineno, ln in enumerate(src.splitlines(), start=1):
                if HARDCODED_USER_PATH_RE.search(ln):
                    findings.append({
                        "file": path.name,
                        "line": lineno,
                        "rule": "HARDCODED_USER_PATH",
                        "detail": "Hardcoded Windows user profile path breaks portability",
                    })
                if STATIC_NTFY_TOPIC_RE.search(ln):
                    findings.append({
                        "file": path.name,
                        "line": lineno,
                        "rule": "STATIC_NTFY_TOPIC",
                        "detail": "Static unauthenticated ntfy.sh topic URL",
                    })
    return findings


def audit_powershell_file(path: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    txt = path.read_text(encoding="utf-8")
    checks = [
        ("PS_STRICT_MODE", "Set-StrictMode", "Missing Set-StrictMode"),
        ("PS_ERROR_ACTION_STOP", "ErrorActionPreference", "Missing $ErrorActionPreference = 'Stop'"),
        ("PS_UTF8_NOBOM", "UTF8Encoding", "Missing cross-version UTF-8 no-BOM writer"),
    ]
    for rule, needle, msg in checks:
        if needle not in txt:
            findings.append({"file": path.name, "line": 1, "rule": rule, "detail": msg})
    if re.search(r"with\s+sqlite3\.connect\(", txt):
        findings.append({
            "file": path.name,
            "line": 1,
            "rule": "PS_SQLITE_WITH_CONNECT_NO_CLOSE",
            "detail": "Embedded Python uses 'with sqlite3.connect(...)' without contextlib.closing()",
        })
    for lineno, ln in enumerate(txt.splitlines(), start=1):
        if HARDCODED_USER_PATH_RE.search(ln):
            findings.append({"file": path.name, "line": lineno, "rule": "HARDCODED_USER_PATH", "detail": "Hardcoded Windows user profile path"})
        if STATIC_NTFY_TOPIC_RE.search(ln):
            findings.append({"file": path.name, "line": lineno, "rule": "STATIC_NTFY_TOPIC", "detail": "Static ntfy.sh topic URL"})
    return findings


def audit_tree_html(path: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    txt = path.read_text(encoding="utf-8")
    required = [
        ("HTML_CSP", "Content-Security-Policy", "Missing Content-Security-Policy meta tag"),
        ("HTML_CSP_CONNECT_NONE", "connect-src 'none'", "Missing connect-src 'none' network exfiltration lock"),
        ("HTML_REDUCED_MOTION", "prefers-reduced-motion", "Missing prefers-reduced-motion media query"),
        ("HTML_PRINT_CSS", "@media print", "Missing @media print stylesheet"),
        ("HTML_ARIA_LIVE", 'aria-live="polite"', "Missing aria-live polite status region"),
        ("HTML_TRANSLIT_SEARCH", "phoneticSkeleton", "Missing bidirectional Cyrillic/Latin phonetic search"),
        ("HTML_HASH_DEEPLINK", "applyUrlHash", "Missing URL hash deep-linking"),
        ("HTML_FAN_EXPORT", "exportFanChart", "Missing SVG/PNG Fan Chart export"),
    ]
    for rule, needle, msg in required:
        if needle not in txt:
            findings.append({"file": path.name, "line": 1, "rule": rule, "detail": msg})
    return findings


DOC_PY_CMD_RE = re.compile(
    r"(?:python3?|py\s+-3|python\.exe)\s+(?:-X\s+utf8\s+)?([A-Za-z0-9_./\\-]+\.py)\b"
)


def audit_markdown_docs(repo_dir: Path) -> tuple[int, list[dict[str, Any]]]:
    """Verify every Python CLI command in README/QUICKSTART/AGENTS/docs points to an existing script."""
    findings: list[dict[str, Any]] = []
    md_files: list[Path] = []
    for p in sorted(repo_dir.glob("*.md")):
        md_files.append(p)
    docs_dir = repo_dir / "docs"
    if docs_dir.is_dir():
        md_files.extend(sorted(docs_dir.glob("*.md")))
    for md in md_files:
        txt = md.read_text(encoding="utf-8")
        rel = md.relative_to(repo_dir).as_posix()
        for lineno, ln in enumerate(txt.splitlines(), start=1):
            for m in DOC_PY_CMD_RE.finditer(ln):
                raw_script = m.group(1).replace("\\", "/").lstrip("./")
                if "<" in raw_script or "*" in raw_script:
                    continue
                if not (repo_dir / raw_script).is_file():
                    findings.append({
                        "file": rel,
                        "line": lineno,
                        "rule": "DOC_BROKEN_SCRIPT_PATH",
                        "detail": f"Documented CLI script '{raw_script}' does not exist relative to repo root",
                    })
    return len(md_files), findings


def audit_skills_dir(repo_dir: Path) -> tuple[int, list[dict[str, Any]]]:
    """Audit .agents/skills/ and .opencode/skills/ for stray bytecode and broken refs."""
    findings: list[dict[str, Any]] = []
    skills_checked = 0
    for rel_root in SKILL_ROOT_NAMES:
        sroot = repo_dir / rel_root
        if not sroot.is_dir():
            continue
        # 1. PEP 552 hygiene: flag ANY .pyc/.pyo inside skill folders (even in __pycache__)
        for pyc in sorted(sroot.rglob("*.py[co]")):
            findings.append({
                "file": pyc.relative_to(repo_dir).as_posix(),
                "line": 0,
                "rule": "SKILL_STRAY_PYC",
                "detail": "Stray Python bytecode inside skill directory (PEP 552 hygiene)",
            })
        # 2. Check every SKILL.md for broken relative script/doc references
        for skill_md in sorted(sroot.rglob("SKILL.md")):
            skills_checked += 1
            txt = skill_md.read_text(encoding="utf-8")
            rel_md = skill_md.relative_to(repo_dir).as_posix()
            for lineno, line in enumerate(txt.splitlines(), start=1):
                for m in SKILL_REF_RE.finditer(line):
                    ref = m.group(1)
                    if (
                        "/" not in ref
                        or ref.startswith(("http://", "https://", "scans/", "data/cache/"))
                        or "<" in ref
                        or "*" in ref
                    ):
                        continue
                    sample_equiv = (repo_dir / "sample_data" / ref[5:]) if ref.startswith("data/") else None
                    if not (skill_md.parent / ref).exists() and not (repo_dir / ref).exists() and not (sample_equiv is not None and sample_equiv.exists()):
                        findings.append({
                            "file": rel_md,
                            "line": lineno,
                            "rule": "SKILL_BROKEN_REF",
                            "detail": f"Referenced path '{ref}' does not exist relative to skill or repo root",
                        })
    return skills_checked, findings


def _collect_files(repo_dir: Path, recursive: bool = True) -> tuple[list[Path], list[Path], list[Path]]:
    py_files: list[Path] = []
    ps_files: list[Path] = []
    html_files: list[Path] = []
    html_names = {"tree_template.html", "family_tree_private.html"}

    if not recursive:
        py_files = sorted(repo_dir.glob("*.py"))
        ps_files = sorted(repo_dir.glob("*.ps1"))
        html_files = [repo_dir / n for n in sorted(html_names) if (repo_dir / n).is_file()]
        return py_files, ps_files, html_files

    def _walk(cur: Path) -> None:
        for entry in sorted(cur.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir():
                if not _should_skip_dir(entry.name):
                    _walk(entry)
            elif entry.is_file():
                suf = entry.suffix.lower()
                if suf == ".py":
                    py_files.append(entry)
                elif suf == ".ps1":
                    ps_files.append(entry)
                elif entry.name in html_names:
                    html_files.append(entry)

    _walk(repo_dir)
    return py_files, ps_files, html_files


def run_quality_gate(repo_dir: Path, *, recursive: bool = True) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    py_files, ps_files, html_files = _collect_files(repo_dir, recursive=recursive)

    for f in py_files:
        findings.extend(audit_python_file(f))
    for f in ps_files:
        # Exclude legacy standalone launcher helpers if they are minimal 1-file wrappers
        findings.extend(audit_powershell_file(f))
    for f in html_files:
        findings.extend(audit_tree_html(f))

    skills_checked, skill_findings = audit_skills_dir(repo_dir)
    findings.extend(skill_findings)

    return {
        "ok": len(findings) == 0,
        "files_checked": {
            "python": len(py_files),
            "powershell": len(ps_files),
            "html": len(html_files),
            "skills": skills_checked,
        },
        "findings_count": len(findings),
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run zero-dependency recursive AST/Security/Skill/UI quality gate.")
    parser.add_argument("--dir", type=Path, default=Path("."), help="Directory to audit")
    parser.add_argument("--non-recursive", action="store_true", help="Only audit top-level directory")
    args = parser.parse_args(argv)
    report = run_quality_gate(args.dir.resolve(), recursive=not args.non_recursive)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
