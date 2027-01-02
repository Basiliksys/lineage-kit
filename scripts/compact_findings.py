#!/usr/bin/env python3
"""Losslessly archive older sections of oversized inbox/*/findings.md files.

Keeps the preamble + newest `## ` sections within `--max-kb` (default 25 KB) in
`findings.md` and appends older sections to sibling `findings_archive.md`.
Dry-run by default; pass `--apply` to write changes.
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def split_markdown_sections(text: str) -> tuple[str, list[str]]:
    """Return (preamble, list_of_h2_sections)."""
    parts = re.split(r"(?=^##\s+)", text, flags=re.M)
    if not parts:
        return "", []
    if parts[0].lstrip().startswith("## "):
        return "", [p for p in parts if p.strip()]
    return parts[0].rstrip(), [p.rstrip() for p in parts[1:] if p.strip()]


def plan_compaction(path: Path, max_bytes: int) -> dict:
    raw = path.read_text(encoding="utf-8", errors="replace")
    cur_bytes = len(raw.encode("utf-8"))
    if cur_bytes <= max_bytes:
        return {"path": path, "skip": True, "cur_bytes": cur_bytes, "new_bytes": cur_bytes, "archived_count": 0}

    preamble, sections = split_markdown_sections(raw)
    if len(sections) <= 1:
        return {"path": path, "skip": True, "cur_bytes": cur_bytes, "new_bytes": cur_bytes, "archived_count": 0}

    pointer = (
        "\n> *Older sections archived losslessly to `findings_archive.md` "
        "(searchable via `scripts/lineage_fts_index.py search`).*\n"
    )
    base_bytes = len((preamble + "\n" + pointer).encode("utf-8"))
    kept_rev: list[str] = []
    used = base_bytes
    for sec in reversed(sections):
        sec_b = len((sec + "\n\n").encode("utf-8"))
        if kept_rev and used + sec_b > max_bytes:
            break
        kept_rev.append(sec)
        used += sec_b

    kept = list(reversed(kept_rev))
    archived = sections[: len(sections) - len(kept)]
    if not archived:
        return {"path": path, "skip": True, "cur_bytes": cur_bytes, "new_bytes": cur_bytes, "archived_count": 0}

    new_text = ((preamble + "\n") if preamble else "") + pointer + "\n" + "\n\n".join(kept) + "\n"
    return {
        "path": path,
        "skip": False,
        "cur_bytes": cur_bytes,
        "new_bytes": len(new_text.encode("utf-8")),
        "archived_count": len(archived),
        "kept_count": len(kept),
        "new_text": new_text,
        "archived_text": "\n\n".join(archived) + "\n",
    }


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.parent / f".{path.name}.tmp"
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive older ## sections from oversized inbox/*/findings.md")
    parser.add_argument("--file", type=Path, default=None, help="Target single findings.md file")
    parser.add_argument("--inbox", type=Path, default=REPO_ROOT / "inbox", help="Inbox root directory")
    parser.add_argument("--max-kb", type=int, default=25, help="Target max size in KB per active findings.md")
    parser.add_argument("--apply", action="store_true", help="Write changes (default is dry-run)")
    args = parser.parse_args()

    targets = [args.file] if args.file else sorted(args.inbox.glob("*/findings.md"))
    if not targets:
        print("No findings.md files found.")
        return 0

    max_bytes = max(4, int(args.max_kb)) * 1024
    tot_before = tot_after = 0
    for p in targets:
        if not p.is_file():
            continue
        plan = plan_compaction(p, max_bytes)
        tot_before += plan["cur_bytes"]
        tot_after += plan["new_bytes"]
        rel = p.name if args.file else f"{p.parent.name}/{p.name}"
        if plan["skip"]:
            print(f"[SKIP]  {rel:34s} {plan['cur_bytes']/1024:6.1f} KB (within budget or <=1 section)")
            continue
        action = "ARCHIVE" if args.apply else "DRY-RUN"
        print(
            f"[{action}] {rel:34s} {plan['cur_bytes']/1024:6.1f} KB -> {plan['new_bytes']/1024:5.1f} KB "
            f"(archive {plan['archived_count']} section(s), keep {plan['kept_count']})"
        )
        if args.apply:
            arch_path = p.parent / "findings_archive.md"
            prev = arch_path.read_text(encoding="utf-8", errors="replace") if arch_path.is_file() else ""
            sep = "\n\n" if prev.strip() else ""
            _atomic_write(arch_path, prev + sep + plan["archived_text"])
            _atomic_write(p, plan["new_text"])

    saved_kb = (tot_before - tot_after) / 1024
    print(f"TOTAL: {tot_before/1024:.1f} KB -> {tot_after/1024:.1f} KB (potential savings: {saved_kb:.1f} KB, ~{int(saved_kb*320)} tok)")
    if not args.apply and saved_kb > 0:
        print("Pass --apply to write changes (lossless; older sections go to findings_archive.md).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
