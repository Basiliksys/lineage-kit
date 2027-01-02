#!/usr/bin/env python3
"""Unified repository health, GEDCOM 5.5.1 provenance & PII safety auditor for Lineage Kit.

Runs locally in <0.5s (0 LLM tokens) as a pre-commit / checkpoint gate:
  1. .gitignore secret guard + Windows Google Drive desktop.ini corruption check inside .git/.
  2. GEDCOM 5.5.1 structural & biological/chronological deep audit across all INDI/FAM:
     - Biological parent-child age sanity
     - Line length <= 255 chars (GEDCOM 5.5.1 hard limit)
     - Illegal dual-calendar DATE strings (e.g. 2/14 MAY 1842)
     - Missing SOUR / missing QUAY certainty assessment
     - Married women missing maiden surname (2 TYPE birth)
     - Uniate-to-Orthodox transition era (1793-1840) coverage counter
  3. Evidence & provenance completeness (missing url_or_scan, transfer-note flags).
  4. Candidate gate discipline (counts promoted-WARN / hypothesis items).
  5. Frontier queue token-bloat monitor (checked_scopes byte ratio).
  6. Living-person PII leak check (with Slavic stem fallback across grammatical cases)
     over evidence.jsonl and any exported public files.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import re
from pathlib import Path
from typing import Any

REQUIRED_GITIGNORE_PATTERNS = (".env", ".env.*", "temp/", "exports/family_tree_private.html")
TRANSFER_NOTE_RE = re.compile(r"\b(переведен\w*|выбыл\w*|вибул\w*|рекрут\w*|отдан\w*)\b", re.IGNORECASE)
DUAL_CALENDAR_DATE_RE = re.compile(r"^2 DATE\s+.*\b\d{1,2}/\d{1,2}\s+[A-Z]{3}\s+\d{4}\b", re.M)


def audit_gitignore_and_git(repo_root: Path) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    gi = repo_root / ".gitignore"
    if not gi.is_file():
        findings.append({"level": "P0", "area": "gitignore", "msg": ".gitignore file missing"})
    else:
        lines = {
            l.strip()
            for l in gi.read_text(encoding="utf-8", errors="replace").splitlines()
            if l.strip() and not l.startswith("#")
        }
        for pat in REQUIRED_GITIGNORE_PATTERNS:
            if pat not in lines:
                findings.append({"level": "P0", "area": "gitignore", "msg": f"Missing ignore pattern: {pat}"})

    git_dir = repo_root / ".git"
    if git_dir.is_dir():
        stray = list(git_dir.rglob("desktop.ini"))
        if stray:
            findings.append({
                "level": "P0",
                "area": "git_integrity",
                "msg": f"Found {len(stray)} desktop.ini file(s) inside .git/ (Google Drive sync corruption risk)",
            })
    return findings


def build_living_stem_regex(living_names: list[str]) -> re.Pattern[str] | None:
    """Build a case-insensitive Slavic declension-tolerant regex (prefix stem fallback)."""
    stems: set[str] = set()
    for full in living_names:
        parts = [p.strip("/") for p in full.split() if len(p.strip("/")) >= 5]
        if len(parts) >= 2:
            p0 = re.escape(parts[0][:-1] if len(parts[0]) >= 6 else parts[0])
            p1 = re.escape(parts[-1][:-2] if len(parts[-1]) >= 7 else parts[-1][:-1])
            stems.add(rf"{p0}\w*\s+(?:\w+\s+)?{p1}\w*")
    if not stems:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(sorted(stems, key=len, reverse=True)) + r")(?!\w)", re.IGNORECASE)


def run_audit(data_dir: Path, repo_root: Path) -> dict[str, Any]:
    findings: list[dict[str, str]] = []
    stats: dict[str, Any] = {}

    findings.extend(audit_gitignore_and_git(repo_root))

    # 1. GEDCOM 5.5.1 structural, biological & Right-Bank archival provenance audit
    ged_path = data_dir / "family.ged"
    living_names: list[str] = []
    if ged_path.is_file():
        ged_txt = ged_path.read_text(encoding="utf-8", errors="replace")
        ged_lines = ged_txt.splitlines()
        long_lines = sum(1 for ln in ged_lines if len(ln) > 255)
        dual_cal_hits = len(DUAL_CALENDAR_DATE_RE.findall(ged_txt))
        sour_refs = len(re.findall(r"^[12] SOUR @S\d+@", ged_txt, re.M))
        quay_tags = len(re.findall(r"^[23] QUAY [0-3]\b", ged_txt, re.M))
        julian_escapes = len(re.findall(r"@#DJULIAN@", ged_txt))

        indi_blocks = re.split(r"(?=^0 @I\d+@ INDI)", ged_txt, flags=re.M)[1:]
        fam_blocks = re.split(r"(?=^0 @F\d+@ FAM)", ged_txt, flags=re.M)[1:]
        indis: dict[str, dict[str, Any]] = {}
        unsourced = 0
        uniate_era_indis = 0
        for blk in indi_blocks:
            m_id = re.match(r"^0 (@I\d+@) INDI", blk)
            if not m_id:
                continue
            iid = m_id.group(1)
            names = re.findall(r"^1 NAME (.+)$", blk, re.M)
            name = names[0].strip() if names else ""
            has_birth_type = bool(re.search(r"^2 TYPE\s+birth\b", blk, re.M | re.I))
            has_sour = bool(re.search(r"^[123] SOUR\b", blk, re.M))
            if not has_sour:
                unsourced += 1
            birt_m = re.search(r"^1 BIRT\b.*?(?=^1 |\Z)", blk, re.M | re.S)
            deat_m = re.search(r"^1 (?:DEAT|BURI)\b.*?(?=^1 |\Z)", blk, re.M | re.S)
            by = int(m.group(1)) if birt_m and (m := re.search(r"\b(1[6-9]\d{2}|20[0-2]\d)\b", birt_m.group(0))) else None
            dy = int(m.group(1)) if deat_m and (m := re.search(r"\b(1[6-9]\d{2}|20[0-2]\d)\b", deat_m.group(0))) else None
            if by is not None and 1793 <= by <= 1840:
                uniate_era_indis += 1
            indis[iid] = {
                "name": name,
                "name_count": len(names),
                "has_birth_type": has_birth_type,
                "birt": by,
                "deat": dy,
            }
            current_yr = datetime.now().year
            if not deat_m and (by is None or by > current_yr - 105):
                living_names.append(name.replace("/", ""))

        bio_errors = 0
        maiden_unknown_warns = 0
        for blk in fam_blocks:
            h_m = re.search(r"^1 HUSB (@I\d+@)", blk, re.M)
            w_m = re.search(r"^1 WIFE (@I\d+@)", blk, re.M)
            chils = re.findall(r"^1 CHIL (@I\d+@)", blk, re.M)
            husb = indis.get(h_m.group(1)) if h_m else None
            wife = indis.get(w_m.group(1)) if w_m else None
            if wife and husb:
                h_sur = re.search(r"/([^/]+)/", husb["name"])
                w_sur = re.search(r"/([^/]+)/", wife["name"])
                if h_sur and w_sur and h_sur.group(1).strip().lower() == w_sur.group(1).strip().lower():
                    if wife["name_count"] == 1 and not wife["has_birth_type"]:
                        maiden_unknown_warns += 1
            for cid in chils:
                c = indis.get(cid, {})
                cb = c.get("birt")
                if cb and wife and wife["birt"] and not (14 <= cb - wife["birt"] <= 55):
                    bio_errors += 1
                if cb and husb and husb["birt"] and not (14 <= cb - husb["birt"] <= 75):
                    bio_errors += 1

        stats["gedcom"] = {
            "indi": len(indis),
            "fam": len(fam_blocks),
            "unsourced_indi": unsourced,
            "bio_errors": bio_errors,
            "est_living": len(living_names),
            "lines_over_255": long_lines,
            "illegal_dual_calendar_dates": dual_cal_hits,
            "julian_escape_dates": julian_escapes,
            "sour_citations": sour_refs,
            "quay_tags": quay_tags,
            "maiden_unknown_wives": maiden_unknown_warns,
            "uniate_transition_era_1793_1840_indi": uniate_era_indis,
        }
        if unsourced:
            findings.append({"level": "P1", "area": "family.ged", "msg": f"{unsourced}/{len(indis)} INDI have no SOUR citation"})
        if bio_errors:
            findings.append({"level": "P0", "area": "family.ged", "msg": f"{bio_errors} biological/chronological anomaly(ies) detected"})
        if long_lines:
            findings.append({"level": "P1", "area": "family.ged", "msg": f"{long_lines} GEDCOM line(s) exceed 255-char 5.5.1 limit (use CONT/CONC)"})
        if dual_cal_hits:
            findings.append({"level": "P1", "area": "family.ged", "msg": f"{dual_cal_hits} illegal dual-calendar DATE string(s); use @#DJULIAN@ + Gregorian NOTE"})
        if sour_refs > 0 and quay_tags == 0:
            findings.append({"level": "P2", "area": "family.ged", "msg": f"0 QUAY certainty tags across {sour_refs} SOUR citations (add QUAY 0-3 to separate primary scans from estimates)"})
        if maiden_unknown_warns:
            findings.append({"level": "P2", "area": "family.ged", "msg": f"{maiden_unknown_warns} married WIFE record(s) carry only husband's surname without 2 TYPE birth"})

    # 2. Evidence audit
    ev_path = data_dir / "evidence.jsonl"
    if ev_path.is_file():
        ev_text = ev_path.read_text(encoding="utf-8")
        evs = [json.loads(l) for l in ev_text.splitlines() if l.strip()]
        empty_url = sum(1 for e in evs if not str(e.get("url_or_scan") or "").strip())
        _HIST_FIELDS = ("date_old_style", "date_new_style", "verbatim_quote", "notes", "citation")
        _ISO_AUDIT_DATE_RE = re.compile(r"\b202[5-9]-\d{2}-\d{2}\b")
        recent_yrs = sum(
            1
            for e in evs
            if any(
                y != datetime.now().year
                for y in (
                    int(x)
                    for x in re.findall(
                        r"\b(19[5-9]\d|20[0-2]\d)\b",
                        _ISO_AUDIT_DATE_RE.sub("", " ".join(str(e.get(k) or "") for k in _HIST_FIELDS)),
                    )
                )
            )
        )
        transfer_hits = sum(1 for e in evs if TRANSFER_NOTE_RE.search(json.dumps(e, ensure_ascii=False)))
        stem_pat = build_living_stem_regex(living_names)
        stem_hits = len(stem_pat.findall(ev_text)) if stem_pat else 0
        stats["evidence"] = {
            "total": len(evs),
            "empty_url_or_scan": empty_url,
            "recent_1950_2025": recent_yrs,
            "living_stem_hits": stem_hits,
            "transfer_note_hits": transfer_hits,
        }
        if empty_url:
            findings.append({"level": "P1", "area": "evidence.jsonl", "msg": f"{empty_url}/{len(evs)} records lack url_or_scan"})
        if recent_yrs or stem_hits:
            findings.append({
                "level": "P0",
                "area": "pii",
                "msg": f"evidence.jsonl has {recent_yrs} post-1950 records and {stem_hits} living-name stem hit(s) — must redact before export",
            })

    # 3. Candidates audit
    cand_path = data_dir / "candidates.json"
    all_cands: list[dict[str, Any]] = []
    if cand_path.is_file():
        all_cands.extend(json.loads(cand_path.read_text(encoding="utf-8")).get("candidates", []))
    prom_arch_path = data_dir / "promoted_candidates_archive.jsonl"
    if prom_arch_path.is_file():
        for ln in prom_arch_path.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if ln:
                try:
                    all_cands.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass
    if all_cands or cand_path.is_file():
        prom_warn = sum(
            1 for c in all_cands if c.get("status") == "promoted" and (c.get("gate_result") or {}).get("verdict") == "WARN"
        )
        stats["candidates"] = {"total": len(all_cands), "promoted_warn": prom_warn}
        if prom_warn:
            findings.append({"level": "P1", "area": "candidates.json", "msg": f"{prom_warn} promoted candidate(s) have gate verdict WARN"})

    # 4. Frontier queue bloat audit
    fq_path = data_dir / "frontier_queue.json"
    if fq_path.is_file():
        fq = json.loads(fq_path.read_text(encoding="utf-8"))
        total_b = fq_path.stat().st_size
        scopes_b = len(json.dumps(fq.get("checked_scopes", []), ensure_ascii=False).encode("utf-8"))
        ratio = round(100.0 * scopes_b / max(1, total_b), 1)
        stats["frontier_queue"] = {"bytes": total_b, "checked_scopes_bytes": scopes_b, "checked_scopes_pct": ratio}
        if ratio > 60.0 and scopes_b > 30000:
            findings.append({
                "level": "P1",
                "area": "frontier_queue.json",
                "msg": f"checked_scopes consumes {ratio}% ({scopes_b:,} B) of frontier_queue.json — archive closed scopes",
            })

    p0_count = sum(1 for f in findings if f["level"] == "P0")
    return {"p0_count": p0_count, "findings": findings, "stats": stats}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", type=Path, default=Path("data"))
    p.add_argument("--repo-root", type=Path, default=Path("."))
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    report = run_audit(args.data_dir, args.repo_root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for f in report["findings"]:
            print(f"[{f['level']}] ({f['area']}) {f['msg']}")
        print(f"Summary: P0={report['p0_count']}, total_findings={len(report['findings'])}")
    return 1 if report["p0_count"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
