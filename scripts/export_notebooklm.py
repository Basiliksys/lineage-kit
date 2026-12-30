#!/usr/bin/env python3
"""Build privacy-safe NotebookLM upload bundle under exports/notebooklm/.

Redacts living relatives not only in family_public.txt (GEDCOM), but also across
evidence.txt (JSONL) and research_log.md using Ukrainian oblique-case name
patterns from gedcom_tools.py, and verifies zero living-person leaks post-export.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gedcom_tools as gt  # noqa: E402

GEDCOM_TOOLS = SCRIPTS_DIR / "gedcom_tools.py"
import os as _os
_NLM_DATA_DIR = Path(_os.environ["LINEAGE_DATA_DIR"]).resolve() if _os.environ.get("LINEAGE_DATA_DIR") else (
    (REPO_ROOT / "data") if (REPO_ROOT / "data" / "family.ged").is_file() else (REPO_ROOT / "sample_data")
)
_NLM_EXPORTS_DIR = Path(_os.environ["LINEAGE_EXPORTS_DIR"]).resolve() if _os.environ.get("LINEAGE_EXPORTS_DIR") else (REPO_ROOT / "exports")
DEFAULT_SRC_GED = _NLM_DATA_DIR / "family.ged"
DEFAULT_PUBLIC_GED = _NLM_EXPORTS_DIR / "family_public.ged"
DEFAULT_EVIDENCE = _NLM_DATA_DIR / "evidence.jsonl"
DEFAULT_LOG = _NLM_DATA_DIR / "research_log.md"
DEFAULT_GAZETTEER = _NLM_DATA_DIR / "gazetteer_and_variants.md"
DEFAULT_OUT_DIR = _NLM_EXPORTS_DIR / "notebooklm"


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _scrub_evidence_jsonl(
    src_path: Path,
    dst_path: Path,
    living_ids: set[str],
    name_pattern: object | None,
) -> int:
    """Copy evidence.jsonl to dst_path while filtering/redacting living-person records."""
    redacted_lines = 0
    out_lines: list[str] = []
    for raw_line in src_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            clean_line = name_pattern.sub("[REDACTED]", line) if name_pattern is not None else line
            out_lines.append(clean_line)
            continue

        linked = set(rec.get("person_ids") or [])
        if rec.get("target_id"):
            linked.add(str(rec["target_id"]))
        # Drop records exclusively tied to living individuals or private family_archive living entries
        if linked and linked.issubset(living_ids):
            redacted_lines += 1
            continue

        serialized = json.dumps(rec, ensure_ascii=False)
        if name_pattern is not None and name_pattern.search(serialized):
            serialized = name_pattern.sub("[REDACTED]", serialized)
            redacted_lines += 1
        out_lines.append(serialized)

    dst_path.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8", newline="\n")
    return redacted_lines


def _scrub_markdown(src_path: Path, dst_path: Path, name_pattern: object | None) -> int:
    text = src_path.read_text(encoding="utf-8")
    if name_pattern is None:
        dst_path.write_text(text, encoding="utf-8", newline="\n")
        return 0
    scrubbed, count = name_pattern.subn("[REDACTED]", text)
    dst_path.write_text(scrubbed, encoding="utf-8", newline="\n")
    return count


def export_bundle(
    src_ged: Path = DEFAULT_SRC_GED,
    public_ged: Path = DEFAULT_PUBLIC_GED,
    evidence_path: Path = DEFAULT_EVIDENCE,
    log_path: Path = DEFAULT_LOG,
    gazetteer_path: Path = DEFAULT_GAZETTEER,
    out_dir: Path = DEFAULT_OUT_DIR,
    redact_cutoff: int = 105,
    allow_unsafe_cutoff: bool = False,
) -> tuple[list[Path], str]:
    if redact_cutoff < 105 and not allow_unsafe_cutoff:
        raise ValueError(f"Unsafe living-person cutoff {redact_cutoff} < 105 years (pass allow_unsafe_cutoff=True to override).")
    public_ged.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    res = subprocess.run(
        [
            sys.executable,
            str(GEDCOM_TOOLS),
            "redact",
            str(src_ged),
            str(public_ged),
            "--cutoff-years",
            str(redact_cutoff),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"redact failed: {res.stderr.strip() or res.stdout.strip()}")
    redact_msg = res.stdout.strip()

    records, parse_errs = gt.parse_gedcom(src_ged)
    if parse_errs:
        raise RuntimeError(f"Cannot compute living-person scrub patterns: {len(parse_errs)} GEDCOM parse error(s)")
    current_year = dt.date.today().year
    living_ids = {
        rec.xref
        for rec in records
        if rec.tag == "INDI" and rec.xref and gt.is_living(rec, current_year, redact_cutoff)
    }
    name_pattern = gt.collect_living_name_patterns(records, living_ids)

    written: list[Path] = []
    # 1. Public GEDCOM
    dst_ged = out_dir / "family_public.txt"
    shutil.copyfile(public_ged, dst_ged)
    written.append(dst_ged)

    # 2. Scrubbed evidence.jsonl -> evidence.txt
    if not evidence_path.exists():
        raise FileNotFoundError(f"Missing source file: {evidence_path}")
    dst_ev = out_dir / "evidence.txt"
    _scrub_evidence_jsonl(evidence_path, dst_ev, living_ids, name_pattern)
    written.append(dst_ev)

    # 3. Scrubbed research_log.md
    if not log_path.exists():
        raise FileNotFoundError(f"Missing source file: {log_path}")
    dst_log = out_dir / "research_log.md"
    _scrub_markdown(log_path, dst_log, name_pattern)
    written.append(dst_log)

    # 4. Gazetteer (scrubbed as defense-in-depth)
    if not gazetteer_path.exists():
        raise FileNotFoundError(f"Missing source file: {gazetteer_path}")
    dst_gaz = out_dir / "gazetteer_and_variants.md"
    _scrub_markdown(gazetteer_path, dst_gaz, name_pattern)
    written.append(dst_gaz)

    # 5. Mandatory post-export isolation verification
    if name_pattern is not None:
        for path in written:
            blob = path.read_text(encoding="utf-8")
            m = name_pattern.search(blob)
            if m:
                raise RuntimeError(
                    f"Privacy isolation check failed: living-person token leaked into {path.name}: {m.group(0)!r}"
                )

    return written, redact_msg


def main() -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--cutoff-years", "--cutoff", dest="cutoff_years", type=int, default=105)
    parser.add_argument("--allow-unsafe-cutoff", action="store_true", help="Allow cutoff < 105 years")
    args = parser.parse_args()

    written, redact_msg = export_bundle(out_dir=args.out_dir, redact_cutoff=args.cutoff_years, allow_unsafe_cutoff=args.allow_unsafe_cutoff)
    print(redact_msg, flush=True)
    print(f"NOTEBOOKLM BUNDLE READY: {args.out_dir}", flush=True)
    for path in written:
        kb = path.stat().st_size / 1024
        print(f"  - {path.name} ({kb:.1f} KB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
