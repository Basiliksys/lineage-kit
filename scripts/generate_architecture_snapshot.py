#!/usr/bin/env python3
"""Generate a compact, privacy-safe Markdown architecture snapshot for Google Drive / mobile Gemini.

Strictly stdlib-only and aggregate-only: NEVER reads `.env` or prints living relatives' names,
dates, local usernames, or API secrets.
"""

from __future__ import annotations

import argparse
import ast
import collections
import datetime as dt
import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _py_summary(path: Path) -> str:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        doc = ast.get_docstring(tree) or ""
        first = doc.strip().splitlines()[0].strip() if doc.strip() else ""
        return first[:120]
    except Exception:  # noqa: BLE001
        return ""


def _ps1_summary(path: Path) -> str:
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"\.SYNOPSIS\s*\r?\n\s*(.+)", txt)
        if m:
            return m.group(1).strip()[:120]
    except Exception:  # noqa: BLE001
        pass
    return ""


def _git_recent_commits(repo_root: Path, limit: int = 10) -> list[str]:
    if not (repo_root / ".git").exists():
        return []
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), "log", f"-n{limit}", "--oneline"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if res.returncode == 0:
            return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    except Exception:  # noqa: BLE001
        pass
    return []


def _collect_metrics(repo_root: Path) -> list[str]:
    lines: list[str] = []
    data_dir = repo_root / "data"

    ged_path = data_dir / "family.ged"
    if ged_path.is_file():
        ged_txt = ged_path.read_text(encoding="utf-8", errors="replace")
        indi = len(re.findall(r"^0\s+@I\d+@\s+INDI\b", ged_txt, re.M))
        fam = len(re.findall(r"^0\s+@F\d+@\s+FAM\b", ged_txt, re.M))
        lines.append(f"- **GEDCOM (`data/family.ged`):** {indi} INDI, {fam} FAM")

    ev_path = data_dir / "evidence.jsonl"
    if ev_path.is_file():
        ev_rows = [ln for ln in ev_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        lines.append(f"- **Evidence (`data/evidence.jsonl`):** {len(ev_rows)} record(s)")

    cand_path = data_dir / "candidates.json"
    if cand_path.is_file():
        try:
            raw = json.loads(cand_path.read_text(encoding="utf-8", errors="replace"))
            cands = raw.get("candidates", raw) if isinstance(raw, dict) else raw
            if isinstance(cands, list):
                st = collections.Counter(str(c.get("status", "unknown")) for c in cands if isinstance(c, dict))
                st_str = ", ".join(f"{k}: {v}" for k, v in sorted(st.items()))
                lines.append(f"- **Candidates (`data/candidates.json`):** {len(cands)} total ({st_str})")
        except Exception:  # noqa: BLE001
            pass

    fq_path = data_dir / "frontier_queue.json"
    if fq_path.is_file():
        try:
            fq = json.loads(fq_path.read_text(encoding="utf-8", errors="replace"))
            leads = fq.get("leads", [])
            scopes = fq.get("checked_scopes", [])
            lst = collections.Counter(str(x.get("status", "unknown")) for x in leads if isinstance(x, dict))
            sst = collections.Counter(str(x.get("status", "unknown")) for x in scopes if isinstance(x, dict))
            lines.append(
                f"- **Frontier (`data/frontier_queue.json`):** {len(leads)} lead(s) "
                f"({', '.join(f'{k}: {v}' for k, v in sorted(lst.items()))}); "
                f"{len(scopes)} scope(s) ({', '.join(f'{k}: {v}' for k, v in sorted(sst.items()))})"
            )
        except Exception:  # noqa: BLE001
            pass

    hr_path = repo_root / "reports" / "lineage_health_report.json"
    if hr_path.is_file():
        try:
            hr = json.loads(hr_path.read_text(encoding="utf-8", errors="replace"))
            s = hr.get("summary", {})
            lines.append(
                f"- **Health Report (`reports/lineage_health_report.json`):** "
                f"score {s.get('health_score', 'n/a')}/100, GPS {s.get('avg_completeness_pct', 'n/a')}%, "
                f"ERR={s.get('errors', 'n/a')}, WARN={s.get('warnings', 'n/a')}, "
                f"BrickWalls={s.get('brick_walls_count', 'n/a')}"
            )
        except Exception:  # noqa: BLE001
            pass

    return lines


def _dir_inventory(repo_root: Path, rel_dirs: tuple[str, ...]) -> list[str]:
    lines: list[str] = []
    for rel in rel_dirs:
        p = repo_root / rel
        if not p.is_dir():
            continue
        files = sorted(f.name for f in p.iterdir() if f.is_file() and not f.name.startswith("."))
        if files:
            lines.append(f"- **`{rel}/`** ({len(files)}): " + ", ".join(f"`{n}`" for n in files))
    return lines


def build_snapshot(repo_root: Path, compact: bool = False) -> str:
    now_local = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    out: list[str] = [
        "# Lineage Kit — Live Architecture Snapshot",
        "",
        f"- **Updated:** {now_local} (`{now_utc}`)",
        "- **Scope:** Code, docs, rules, lessons, aggregate metrics, and redacted exports (no `.git`, `.venv`, `scans`, `.env`, or living-person PII).",
        "",
    ]

    commits = _git_recent_commits(repo_root, limit=5 if compact else 10)
    if commits:
        out.append("## Recent Git Commits")
        out.append("")
        for c in commits:
            out.append(f"- `{c}`")
        out.append("")

    metrics = _collect_metrics(repo_root)
    if metrics:
        out.append("## Aggregate Workspace Metrics")
        out.append("")
        out.extend(metrics)
        out.append("")

    scripts_dir = repo_root / "scripts"
    if not compact and scripts_dir.is_dir():
        out.append("## Scripts Inventory (`scripts/`)")
        out.append("")
        out.append("| File | Purpose |")
        out.append("|---|---|")
        for f in sorted(scripts_dir.iterdir(), key=lambda p: p.name.lower()):
            if not f.is_file() or f.name.startswith("."):
                continue
            if f.suffix == ".py":
                desc = _py_summary(f)
            elif f.suffix == ".ps1":
                desc = _ps1_summary(f)
            else:
                continue
            out.append(f"| `{f.name}` | {desc or '—'} |")
        out.append("")

    dirs_lines = _dir_inventory(
        repo_root,
        ("docs", "references", "lessons", "reports", "exports/notebooklm"),
    )
    if dirs_lines:
        out.append("## Key Directories")
        out.append("")
        out.extend(dirs_lines)
        out.append("")

    digest_path = repo_root / "lessons" / "active_lessons_digest.md"
    if digest_path.is_file():
        digest = digest_path.read_text(encoding="utf-8", errors="replace").strip()
        if digest:
            out.append("## Active Lessons Digest (`lessons/active_lessons_digest.md`)")
            out.append("")
            out.append(digest)
            out.append("")

    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate privacy-safe Markdown architecture snapshot")
    parser.add_argument("--repo", default=str(REPO_ROOT), help="Repository root path")
    parser.add_argument("--out", required=True, help="Output Markdown file path")
    parser.add_argument("--compact", action="store_true", help="Omit static scripts inventory table (~75% fewer tokens)")
    args = parser.parse_args()

    repo_root = Path(args.repo).resolve()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    content = build_snapshot(repo_root, compact=args.compact)
    out_path.write_text(content, encoding="utf-8", newline="\n")
    print(f"OK: wrote architecture snapshot ({len(content.encode('utf-8'))} B) -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
