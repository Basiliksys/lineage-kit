#!/usr/bin/env python3
"""Initialize a clean private genealogy workspace from Lineage Kit templates."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[1]


def build_starter_gedcom(root_name: str, place: str) -> str:
    parts = root_name.strip().split()
    surname = parts[-1] if len(parts) > 1 else "Прізвище"
    given = " ".join(parts[:-1]) if len(parts) > 1 else root_name.strip()
    today_ged = date.today().strftime("%d %b %Y").upper()
    return (
        "0 HEAD\n"
        "1 SOUR LineageKit\n"
        "2 NAME Lineage Kit\n"
        "2 VERS 1.0\n"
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
        "1 SEX M\n"
        "1 BIRT\n"
        f"2 PLAC {place}\n"
        "0 TRLR\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-dir", type=Path, required=True, help="Directory for the new private genealogy workspace")
    parser.add_argument("--root-name", default="Олександр Петрович Коваленко", help="Full name of the root individual (@I1@)")
    parser.add_argument("--place", default="с. Калинівка, Ukraine", help="Default birthplace for the root individual")
    parser.add_argument("--force", action="store_true", help="Overwrite existing starter data files")
    args = parser.parse_args(argv)

    target = args.target_dir.expanduser().resolve()
    if target == KIT_ROOT.resolve():
        print("ERROR: Choose a workspace directory outside the lineage-kit checkout.", file=sys.stderr)
        return 2

    for sub in ["data", "scans", "exports", "sources/templates", "scripts/templates", "references"]:
        (target / sub).mkdir(parents=True, exist_ok=True)

    # Copy scripts & references into standalone workspace
    shutil.copytree(KIT_ROOT / "scripts", target / "scripts", dirs_exist_ok=True)
    shutil.copytree(KIT_ROOT / "references", target / "references", dirs_exist_ok=True)
    shutil.copy2(KIT_ROOT / "sources" / "templates" / "metric_record.md", target / "sources" / "templates" / "metric_record.md")
    shutil.copy2(KIT_ROOT / "AGENTS.md", target / "AGENTS.md")

    ged_file = target / "data" / "family.ged"
    if args.force or not ged_file.exists():
        ged_file.write_text(build_starter_gedcom(args.root_name, args.place), encoding="utf-8")

    ev_file = target / "data" / "evidence.jsonl"
    if args.force or not ev_file.exists():
        ev_file.write_text("", encoding="utf-8")

    cand_file = target / "data" / "candidates.json"
    if args.force or not cand_file.exists():
        cand_file.write_text(
            json.dumps({"version": 1, "candidates": [], "rejected_matches": []}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    queue_file = target / "data" / "frontier_queue.json"
    if args.force or not queue_file.exists():
        queue_file.write_text(
            json.dumps(
                {
                    "version": 1,
                    "leads": [
                        {
                            "id": "L001",
                            "tier": "direct_discover",
                            "branch": "paternal",
                            "target_ids": ["@I1@"],
                            "place": args.place,
                            "surnames": [args.root_name.split()[-1]],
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
        )

    gaz_file = target / "data" / "gazetteer_and_variants.md"
    if args.force or not gaz_file.exists():
        gaz_file.write_text(
            "# Gazetteer & Spelling Variants\n\n"
            "| Modern Place | Historical Variants | Admin Division | Parish / Notes |\n"
            "|---|---|---|---|\n"
            f"| {args.place} | — | Fill pre-1918 / Soviet division | Add parish church |\n",
            encoding="utf-8",
        )

    # Validate and build initial offline HTML trees
    py = sys.executable
    for cmd in [
        [py, str(target / "scripts" / "gedcom_tools.py"), "validate", str(ged_file)],
        [py, str(target / "scripts" / "build_tree.py"), "--gedcom", str(ged_file)],
    ]:
        res = subprocess.run(cmd, cwd=target, check=False)
        if res.returncode != 0:
            return res.returncode

    print(f"[OK] Initialized clean genealogy workspace at: {target}")
    print(f"     Open {target / 'exports' / 'family_tree_private.html'} in your browser.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
