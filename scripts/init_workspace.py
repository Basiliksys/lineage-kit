#!/usr/bin/env python3
"""Initialize a clean private genealogy workspace outside the Lineage Kit repository."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[1]


def build_starter_gedcom(root_name: str, place: str, sex: str = "M") -> str:
    parts = [p for p in root_name.replace("/", " ").strip().split() if p]
    surname = parts[-1] if len(parts) > 1 else "Прізвище"
    given = " ".join(parts[:-1]) if len(parts) > 1 else (parts[0] if parts else "Дослідник")
    today_ged = date.today().strftime("%d %b %Y").upper()
    sex_val = sex if sex in ("M", "F", "U") else "M"
    return (
        "0 HEAD\n"
        "1 SOUR LineageKit\n"
        "2 NAME Lineage Kit\n"
        "2 VERS 1.0.0\n"
        f"1 DATE {today_ged}\n"
        "1 SUBM @SUBM1@\n"
        "1 GEDC\n"
        "2 VERS 5.5.1\n"
        "2 FORM LINEAGE-LINKED\n"
        "1 CHAR UTF-8\n"
        "0 @SUBM1@ SUBM\n"
        f"1 NAME {root_name}\n"
        "0 @I1@ INDI\n"
        f"1 NAME {given} /{surname}/\n"
        f"2 GIVN {given}\n"
        f"2 SURN {surname}\n"
        "2 TYPE birth\n"
        f"1 SEX {sex_val}\n"
        "1 BIRT\n"
        f"2 PLAC {place}\n"
        "0 TRLR\n"
    )


def create_private_workspace(
    target_dir: Path,
    root_name: str = "Олександр Петрович Коваленко",
    place: str = "с. Калинівка, Ukraine",
    sex: str = "M",
    force: bool = False,
) -> dict[str, str]:
    target = target_dir.expanduser().resolve()
    if target == KIT_ROOT.resolve():
        raise ValueError("Choose a workspace directory outside the lineage-kit checkout (or run `python lineage.py init`).")

    for sub in ("data", "data/cache", "scans", "exports", "reports", "backups", "sources/templates", "scripts/templates", "references", "heraldry", ".githooks"):
        (target / sub).mkdir(parents=True, exist_ok=True)

    # Copy core scripts (excluding test suites & __pycache__), heraldry, references, and privacy guardrails
    shutil.copytree(
        KIT_ROOT / "scripts",
        target / "scripts",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("test_*.py", "__pycache__", "*.pyc"),
    )
    if (KIT_ROOT / "heraldry").is_dir():
        shutil.copytree(KIT_ROOT / "heraldry", target / "heraldry", dirs_exist_ok=True)
    if (KIT_ROOT / "references").is_dir():
        shutil.copytree(KIT_ROOT / "references", target / "references", dirs_exist_ok=True)
    if (KIT_ROOT / ".githooks").is_dir():
        shutil.copytree(KIT_ROOT / ".githooks", target / ".githooks", dirs_exist_ok=True)
    for top_file in ("AGENTS.md", "lineage.py", ".gitignore", ".cursorignore", ".claudeignore", ".aiexclude"):
        if (KIT_ROOT / top_file).is_file():
            shutil.copy2(KIT_ROOT / top_file, target / top_file)
    if (KIT_ROOT / "sources" / "templates" / "metric_record.md").is_file():
        shutil.copy2(KIT_ROOT / "sources" / "templates" / "metric_record.md", target / "sources" / "templates" / "metric_record.md")

    ged_file = target / "data" / "family.ged"
    if force or not ged_file.exists():
        ged_file.write_text(build_starter_gedcom(root_name, place, sex=sex), encoding="utf-8", newline="\n")

    ev_file = target / "data" / "evidence.jsonl"
    if force or not ev_file.exists():
        ev_file.write_text("", encoding="utf-8", newline="\n")

    cand_file = target / "data" / "candidates.json"
    if force or not cand_file.exists():
        cand_file.write_text(
            json.dumps({"schema_version": 2, "candidates": [], "rejected_matches": []}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    queue_file = target / "data" / "frontier_queue.json"
    if force or not queue_file.exists():
        surname_tok = (root_name.replace("/", " ").split() or ["Коваленко"])[-1]
        queue_file.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "leads": [
                        {
                            "id": "L001",
                            "tier": "direct_discover",
                            "branch": "paternal",
                            "target_ids": ["@I1@"],
                            "place": place,
                            "surnames": [surname_tok],
                            "repository": "Local Archive",
                            "collection": "Add archival call numbers here",
                            "status": "Pending",
                            "next_step": "Gather family documents and identify historical parish.",
                            "updated_at": date.today().isoformat(),
                        }
                    ],
                    "checked_scopes": [],
                    "attention_queue": [],
                },
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    gaz_file = target / "data" / "gazetteer_and_variants.md"
    if force or not gaz_file.exists():
        gaz_file.write_text(
            "# Gazetteer & Spelling Variants\n\n"
            "| Modern Place | Historical Variants | Admin Division | Parish / Notes |\n"
            "|---|---|---|---|\n"
            f"| {place} | — | Fill pre-1918 / Soviet division | Add parish church |\n",
            encoding="utf-8",
            newline="\n",
        )

    log_file = target / "data" / "research_log.md"
    if force or not log_file.exists():
        log_file.write_text("# Research Log\n\nPrivate workspace initialized.\n", encoding="utf-8", newline="\n")

    py = sys.executable
    env = dict(os.environ, PYTHONUTF8="1", LINEAGE_DATA_DIR=str(target / "data"), LINEAGE_EXPORTS_DIR=str(target / "exports"))
    for cmd in (
        [py, str(target / "scripts" / "gedcom_tools.py"), "validate", str(ged_file)],
        [py, str(target / "scripts" / "build_tree.py"), "--gedcom", str(ged_file)],
    ):
        res = subprocess.run(cmd, cwd=str(target), env=env, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"Workspace bootstrap command failed: {res.stderr or res.stdout}")

    parts = [p for p in root_name.replace("/", " ").strip().split() if p]
    ged_name = f"{' '.join(parts[:-1])} /{parts[-1]}/" if len(parts) > 1 else root_name
    return {"workspace": str(target), "gedcom": str(ged_file), "root_person": ged_name, "place": place}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-dir", type=Path, required=True, help="Directory for the new private genealogy workspace")
    parser.add_argument("--root-name", default="Олександр Петрович Коваленко", help="Full name of the root individual (@I1@)")
    parser.add_argument("--place", default="с. Калинівка, Ukraine", help="Default birthplace for the root individual")
    parser.add_argument("--sex", choices=("M", "F", "U"), default="M", help="Sex tag for @I1@")
    parser.add_argument("--force", action="store_true", help="Overwrite existing starter data files")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    try:
        res = create_private_workspace(args.target_dir, args.root_name, args.place, sex=args.sex, force=args.force)
    except ValueError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"[OK] Initialized clean genealogy workspace at: {res['workspace']}")
        print(f"     Open {Path(res['workspace']) / 'exports' / 'family_tree_private.html'} in your browser.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
