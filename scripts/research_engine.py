#!/usr/bin/env python3
"""Lossless, token-efficient genealogy research engine & deterministic Verification Gate.

Subcommands:
  brief        Build a compact Sprint Brief (<=4500 chars) for one lead or target individual
  add-evidence Append a verbatim archival record to data/evidence.jsonl (exact JDN OS->NS conversion)
  stage        Create/update a staging candidate in data/candidates.json and run the Verification Gate
  gate         Run deterministic anti-trap checks (chronology, biology, homonyms, independence, calendar, rejected)
  reject       Mark a candidate as rejected-match and record it in the anti-regression registry
  promote      Preview or (--confirm) atomically merge a verified candidate into data/family.ged with rollback
  filter-html  Strip HTML boilerplate outside the LLM, preserve whole <tr> rows/links, normalized Cyrillic match
  cache-put    Save raw HTML/text to data/cache/ so filter-html can re-query offline at 0 cost
  sources      Query installed genealogy-research skill catalog + local gazetteer
  media-audit  Build SHA-256/MD5/dimensions manifest for scans/ and flag duplicate files
  doctor       Fast health check of GEDCOM, JSON/JSONL, opencode.json, MCP server, and cache
  checkpoint   Run validate -> gate --all -> sync-log -> redact -> build_tree.py in one shot
  add-lead     Append a new lead L### to data/frontier_queue.json
  log-scope    Record a checked collection scope (incl. Unverified-Empty / Blocked) into data/frontier_queue.json
  sync-log     Regenerate data/research_log.md (leads, checked scopes, attention queue)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections import deque
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from gedcom_tools import (  # noqa: E402
    Node,
    configure_utf8_stdio,
    convert_julian_to_gregorian,
    parse_gedcom,
    validate_records,
)

YEAR_RE = re.compile(r"\b(\d{4})\b")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIER_ORDER = {"direct_discover": 0, "direct_enrich": 1, "side_discover": 2, "side_enrich": 3}

REPO_ROOT = SCRIPT_DIR.parent
_WRITE_DATA_DIR = Path(os.environ.get("LINEAGE_DATA_DIR", "data"))
_READ_DATA_DIR = (
    _WRITE_DATA_DIR
    if (_WRITE_DATA_DIR / "family.ged").is_file() or not (REPO_ROOT / "sample_data" / "family.ged").is_file()
    else (REPO_ROOT / "sample_data")
)

DEFAULT_GEDCOM = _WRITE_DATA_DIR / "family.ged"
DEFAULT_EVIDENCE = _WRITE_DATA_DIR / "evidence.jsonl"
DEFAULT_CANDIDATES = _WRITE_DATA_DIR / "candidates.json"
DEFAULT_PROMOTED_ARCHIVE = _WRITE_DATA_DIR / "promoted_candidates_archive.jsonl"
DEFAULT_QUEUE = _WRITE_DATA_DIR / "frontier_queue.json"
DEFAULT_GAZETTEER = _WRITE_DATA_DIR / "gazetteer_and_variants.md"
DEFAULT_LOG_MD = _WRITE_DATA_DIR / "research_log.md"
DEFAULT_CACHE_DIR = _WRITE_DATA_DIR / "cache"
DEFAULT_SCANS_DIR = Path("scans")
DEFAULT_MEDIA_MANIFEST = _WRITE_DATA_DIR / "media_manifest.json"

READ_DEFAULT_GEDCOM = _READ_DATA_DIR / "family.ged"
READ_DEFAULT_EVIDENCE = _READ_DATA_DIR / "evidence.jsonl"
READ_DEFAULT_CANDIDATES = _READ_DATA_DIR / "candidates.json"
READ_DEFAULT_QUEUE = _READ_DATA_DIR / "frontier_queue.json"
READ_DEFAULT_GAZETTEER = _READ_DATA_DIR / "gazetteer_and_variants.md" 


# ---------------------------------------------------------------------------
# Atomic IO helpers
# ---------------------------------------------------------------------------

import contextlib as _contextlib


_INPROC_FILE_LOCK = threading.RLock()


@_contextlib.contextmanager
def _file_lock(target_path: Path):
    """Cross-platform stdlib advisory file lock (msvcrt on Windows, fcntl on POSIX)."""
    lock_path = target_path.parent / f".{target_path.name}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _INPROC_FILE_LOCK, open(lock_path, "a+", encoding="utf-8") as lf:
        if sys.platform == "win32":
            import msvcrt  # type: ignore[import-not-found]
            lf.seek(0)
            msvcrt.locking(lf.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lf.seek(0)
                msvcrt.locking(lf.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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


def load_evidence(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line:
            out.append(json.loads(line))
    return out


def append_evidence(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(path):
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")



def safe_json_for_html_script(data: Any) -> str:
    """Serialize JSON safely for inline HTML <script> embedding (blocks </script>, <!--, U+2028/U+2029)."""
    return (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
        .replace("\u2028", r"\u2028")
        .replace("\u2029", r"\u2029")
    )


def load_candidates(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"version": 1, "candidates": [], "rejected_matches": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("version", 1)
    data.setdefault("candidates", [])
    data.setdefault("rejected_matches", [])
    return data


def save_candidates(path: Path, data: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def load_queue(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"version": 1, "leads": [], "checked_scopes": [], "attention_queue": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("version", 1)
    data.setdefault("leads", [])
    data.setdefault("checked_scopes", [])
    data.setdefault("attention_queue", [])
    return data


def save_queue(path: Path, data: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def next_seq_id(prefix: str, existing_ids: list[str], width: int = 4) -> str:
    nums = []
    for eid in existing_ids:
        m = re.fullmatch(rf"{re.escape(prefix)}(\d+)", eid)
        if m:
            nums.append(int(m.group(1)))
    nxt = (max(nums) + 1) if nums else 1
    return f"{prefix}{nxt:0{width}d}"


def child_val(node: Node, tag: str) -> str:
    for ch in node.children:
        if ch.tag == tag:
            return ch.value.strip()
    return ""


def child_first(node: Node, tag: str) -> Node | None:
    for ch in node.children:
        if ch.tag == tag:
            return ch
    return None


# ---------------------------------------------------------------------------
# Cyrillic normalization, surname stemming, and patronymic extraction
# ---------------------------------------------------------------------------

_CYR_MAP = str.maketrans({
    "ё": "е",
    "є": "е",
    "ѣ": "е",
    "ї": "и",
    "і": "и",
    "ы": "и",
    "й": "и",
    "ѵ": "и",
    "ґ": "г",
    "ѳ": "ф",
})


def norm_token(s: str) -> str:
    low = (s or "").lower().translate(_CYR_MAP)
    low = low.replace("ъ", "").replace("ь", "").replace("'", "").replace("’", "").replace("`", "").replace("/", " ")
    return " ".join(low.split())


def stem_surname(s: str) -> str:
    """Fold gendered Slavic surname endings for comparison (e.g., Коваленкова -> коваленк)."""
    tok = norm_token(s)
    if len(tok) <= 3:
        return tok
    for fem, masc in (
        ("чукова", "чук"), ("юкова", "юк"), ("укова", "ук"), ("енкова", "енко"),
        ("иева", ""), ("ієва", ""), ("єва", ""),
        ("ска", "ски"), ("ська", "ски"), ("цка", "цки"), ("цька", "цки"),
        ("ова", "ов"), ("ева", "ев"), ("ина", "ин"), ("ая", ""),
    ):
        if tok.endswith(fem) and len(tok) - len(fem) >= 2:
            return tok[: -len(fem)] + masc
    for masc_end, masc in (
        ("скии", "ски"), ("цкии", "цки"), ("ови", "ов"), ("еви", "ев"),
        ("ии", ""), ("ия", ""),
    ):
        if tok.endswith(masc_end) and len(tok) - len(masc_end) >= 2:
            return tok[: -len(masc_end)] + masc
    # Adjectival Ukrainian feminine surnames (e.g. Біла / Чорна -> бил / чорн)
    if (
        tok.endswith("а")
        and len(tok) >= 4
        and not tok.endswith(("ова", "ева", "ина", "ска", "цка", "енка", "ка"))
        and tok[-2] in "лнртмвдсзбпгжчшщ"
    ):
        return tok[:-1]
    return tok


def split_name_parts(full_name: str, surname_hint: str = "") -> tuple[str, str, str]:
    """Return normalized (first_given, patronymic, surname_stem)."""
    raw = (full_name or "").strip()
    if "/" in raw:
        m = re.search(r"/([^/]+)/", raw)
        surn = m.group(1).strip() if m else surname_hint
        given_str = raw.replace(f"/{surn}/", " ").strip()
    else:
        tokens = raw.split()
        if surname_hint:
            surn = surname_hint
            given_str = " ".join(t for t in tokens if stem_surname(t) != stem_surname(surname_hint))
        elif len(tokens) >= 2:
            surn = tokens[-1]
            given_str = " ".join(tokens[:-1])
        else:
            surn = ""
            given_str = raw
    g_tokens = [norm_token(t) for t in given_str.split() if norm_token(t)]
    first_given = g_tokens[0] if g_tokens else ""
    patronymic = g_tokens[1] if len(g_tokens) >= 2 else ""
    return first_given, patronymic, stem_surname(surn)


def extract_year_int(val: str | int | None) -> int | None:
    if val is None:
        return None
    if isinstance(val, int):
        return val
    m = YEAR_RE.search(str(val))
    return int(m.group(1)) if m else None


def parse_gedcom_summary(gedcom_path: Path) -> tuple[list[Node], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    records, errors = parse_gedcom(gedcom_path)
    if errors:
        raise ValueError(f"GEDCOM parse errors in {gedcom_path}: {errors[0]}")
    indis: dict[str, dict[str, Any]] = {}
    fams: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.tag == "INDI" and rec.xref:
            names = [c.value.replace("/", " ").strip() for c in rec.children if c.tag == "NAME"]
            primary_name = " ".join(names[0].split()) if names else rec.xref
            surn = ""
            for c in rec.children:
                if c.tag == "NAME":
                    surn = child_val(c, "SURN")
                    if not surn and "/" in c.value:
                        m = re.search(r"/([^/]+)/", c.value)
                        surn = m.group(1).strip() if m else ""
                    break
            birt = child_first(rec, "BIRT")
            deat = child_first(rec, "DEAT")
            resi = child_first(rec, "RESI")
            birt_date = child_val(birt, "DATE") if birt else ""
            deat_date = child_val(deat, "DATE") if deat else ""
            birt_place = child_val(birt, "PLAC") if birt else ""
            resi_place = child_val(resi, "PLAC") if resi else ""
            indis[rec.xref] = {
                "id": rec.xref,
                "name": primary_name,
                "all_names": [" ".join(n.split()) for n in names],
                "surname": surn,
                "sex": child_val(rec, "SEX") or "U",
                "birth_date": birt_date,
                "birth_year": extract_year_int(birt_date),
                "death_date": deat_date,
                "death_year": extract_year_int(deat_date),
                "deceased": deat is not None,
                "place": birt_place or resi_place,
                "famc": [c.value.strip() for c in rec.children if c.tag == "FAMC"],
                "fams": [c.value.strip() for c in rec.children if c.tag == "FAMS"],
            }
        elif rec.tag == "FAM" and rec.xref:
            fams[rec.xref] = {
                "id": rec.xref,
                "husb": child_val(rec, "HUSB") or None,
                "wife": child_val(rec, "WIFE") or None,
                "children": [c.value.strip() for c in rec.children if c.tag == "CHIL"],
            }
    return records, indis, fams


# ---------------------------------------------------------------------------
# Verification Gate & strict evidence status calculation
# ---------------------------------------------------------------------------

def compute_evidence_status(linked_ev: list[dict[str, Any]]) -> tuple[str, int, bool]:
    """Compute (status, distinct_positive_groups, derivative_only_flag)."""
    pos_ev = [e for e in linked_ev if e.get("utility") != "negative"]
    groups = {e.get("independence_group", "").strip() for e in pos_ev if e.get("independence_group", "").strip()}
    distinct = len(groups)
    has_authoritative = any(
        e.get("source_form") == "original"
        or (e.get("info_quality") == "primary" and e.get("utility") == "direct")
        for e in pos_ev
    )
    derivative_only = bool(pos_ev) and not has_authoritative
    if distinct >= 2 and has_authoritative:
        return "corroborated", distinct, False
    if distinct >= 1 and has_authoritative:
        return "single-source", distinct, False
    return "hypothesis", distinct, derivative_only


def is_pre_1918_date(date_str: str) -> bool:
    s = (date_str or "").strip()
    if ISO_DATE_RE.match(s):
        return s < "1918-02-15"
    yr = extract_year_int(s)
    return yr is not None and yr < 1918


def _patronymics_conflict(p1: str, p2: str) -> bool:
    return bool(p1 and p2 and p1 != p2)


def run_gate_for_candidate(
    cand: dict[str, Any],
    indis: dict[str, dict[str, Any]],
    fams: dict[str, dict[str, Any]],
    ev_by_id: dict[str, dict[str, Any]],
    all_candidates: list[dict[str, Any]],
    rejected_matches: list[dict[str, Any]],
) -> dict[str, Any]:
    checks: list[dict[str, str]] = []
    proposed = cand.get("proposed") or {}
    ev_ids = cand.get("evidence_ids") or []
    linked_ev = [ev_by_id[eid] for eid in ev_ids if eid in ev_by_id]

    p_name = str(proposed.get("name") or "").strip()
    p_surn = str(proposed.get("maiden_surname") or proposed.get("surname") or "").strip()
    p_sex = str(proposed.get("sex") or "").upper()
    p_birth_str = str(proposed.get("birth_date") or proposed.get("birth_year") or "")
    p_death_str = str(proposed.get("death_date") or proposed.get("death_year") or "")
    p_birth = extract_year_int(p_birth_str)
    p_death = extract_year_int(p_death_str)
    p_relation = str(proposed.get("relation") or "").lower()
    target_id = cand.get("target_id") or ""
    target = indis.get(target_id) if target_id else None

    if cand.get("kind") == "new_person" and not p_name:
        checks.append({"rule": "schema", "level": "BLOCK", "message": "new_person candidate is missing proposed.name."})

    # 1. Chronology & biology
    if p_birth is not None and p_death is not None:
        if p_birth > p_death:
            checks.append({"rule": "chronology", "level": "BLOCK", "message": f"Birth year ({p_birth}) is after death year ({p_death})."})
        elif p_death - p_birth > 110:
            checks.append({"rule": "chronology", "level": "BLOCK", "message": f"Lifespan ({p_death - p_birth} yrs) exceeds 110 years."})

    if target and p_relation in ("father", "mother", "parent"):
        # Check occupied slot conflict in target's FAMC
        if cand.get("kind") == "new_person":
            for fid in target.get("famc") or []:
                fam = fams.get(fid)
                if not fam:
                    continue
                if (p_relation == "father" or (p_relation == "parent" and p_sex == "M")) and fam.get("husb"):
                    checks.append({"rule": "slot_conflict", "level": "BLOCK", "message": f"Target {target_id} family {fid} already has HUSB {fam['husb']}."})
                if (p_relation == "mother" or (p_relation == "parent" and p_sex == "F")) and fam.get("wife"):
                    checks.append({"rule": "slot_conflict", "level": "BLOCK", "message": f"Target {target_id} family {fid} already has WIFE {fam['wife']}."})

        if p_birth is not None and target.get("birth_year") is not None:
            t_birth = target["birth_year"]
            age_at_child = t_birth - p_birth
            if p_relation == "mother" or p_sex == "F":
                if age_at_child < 14 or age_at_child > 55:
                    checks.append({"rule": "biology", "level": "BLOCK", "message": f"Mother age at {target_id} birth would be {age_at_child} (expected 14–55)."})
            else:
                if age_at_child < 14 or age_at_child > 75:
                    checks.append({"rule": "biology", "level": "BLOCK", "message": f"Father age at {target_id} birth would be {age_at_child} (expected 14–75)."})

        # Child born after parent's death
        if p_death is not None and target.get("birth_year") is not None:
            is_mother = (p_relation == "mother" or p_sex == "F")
            if is_mother and target["birth_year"] > p_death:
                checks.append({"rule": "biology", "level": "BLOCK", "message": f"Child {target_id} born ({target['birth_year']}) after mother's death ({p_death})."})
            elif not is_mother and target["birth_year"] > p_death + 1:
                checks.append({"rule": "biology", "level": "BLOCK", "message": f"Child {target_id} born ({target['birth_year']}) more than 1 year after father's death ({p_death})."})

        # Pre-1920 parent without deceased flag would be hidden as Living
        if target.get("birth_year") is not None and target["birth_year"] < 1920 and not (p_death or proposed.get("deceased")):
            checks.append({"rule": "deceased_flag", "level": "WARN", "message": f"Parent of pre-1920 individual ({target_id}, b. {target['birth_year']}) lacks death date/deceased=true."})

    if target and p_relation == "child":
        if p_birth is not None and target.get("birth_year") is not None:
            t_age = p_birth - target["birth_year"]
            max_age = 55 if target.get("sex") == "F" else 75
            if t_age < 14 or t_age > max_age:
                checks.append({"rule": "biology", "level": "BLOCK", "message": f"Parent {target_id} age at child birth would be {t_age} (expected 14–{max_age})."})
        if p_birth is not None and target.get("death_year") is not None:
            if target.get("sex") == "F" and p_birth > target["death_year"]:
                checks.append({"rule": "biology", "level": "BLOCK", "message": f"Child born ({p_birth}) after mother {target_id} died ({target['death_year']})."})
            elif target.get("sex") != "F" and p_birth > target["death_year"] + 1:
                checks.append({"rule": "biology", "level": "BLOCK", "message": f"Child born ({p_birth}) more than 1 year after father {target_id} died ({target['death_year']})."})

    # 2. Homonym detector (normalized Cyrillic + surname stem + patronymic)
    cand_given, cand_patr, cand_surn = split_name_parts(p_name, p_surn)
    if cand_given and cand_surn and cand.get("kind") == "new_person":
        for iid, person in indis.items():
            for nm in person["all_names"]:
                eg, ep, es = split_name_parts(nm, person["surname"])
                if eg == cand_given and es == cand_surn and not _patronymics_conflict(cand_patr, ep):
                    yr_diff = abs(p_birth - person["birth_year"]) if (p_birth and person["birth_year"]) else None
                    if yr_diff is None or yr_diff <= 5:
                        checks.append({
                            "rule": "homonym",
                            "level": "WARN",
                            "message": f"Potential homonym with existing {iid} ({person['name']}, b. {person['birth_year'] or '?'}). Verify patronymic/spouse/godparents before promoting.",
                        })
                        break
        for other in all_candidates:
            if other.get("id") == cand.get("id") or other.get("status") in ("rejected-match", "promoted"):
                continue
            op = other.get("proposed") or {}
            og, opatr, os_ = split_name_parts(str(op.get("name") or ""), str(op.get("maiden_surname") or op.get("surname") or ""))
            ob = extract_year_int(op.get("birth_date") or op.get("birth_year"))
            if og == cand_given and os_ == cand_surn and not _patronymics_conflict(cand_patr, opatr):
                yr_diff = abs(p_birth - ob) if (p_birth and ob) else None
                if yr_diff is None or yr_diff <= 5:
                    checks.append({
                        "rule": "homonym",
                        "level": "WARN",
                        "message": f"Potential duplicate with open candidate {other['id']} ({op.get('name')}).",
                    })

    # 3. Independence groups & derivative-only guard
    status, distinct, derivative_only = compute_evidence_status(linked_ev)
    pos_ev = [e for e in linked_ev if e.get("utility") != "negative"]
    if len(pos_ev) > distinct:
        checks.append({
            "rule": "independence",
            "level": "WARN",
            "message": f"{len(pos_ev)} positive evidence records collapse into {distinct} unique independence group(s) (mirrors count as 1 source).",
        })
    if derivative_only:
        checks.append({
            "rule": "evidence_quality",
            "level": "WARN",
            "message": "Derivative/secondary sources only — verify on primary scan before upgrading above hypothesis.",
        })
    if not pos_ev:
        checks.append({
            "rule": "evidence",
            "level": "WARN",
            "message": "No positive linked evidence records yet; candidate remains hypothesis.",
        })

    # 4. Pre-1918 calendar style check
    if any(is_pre_1918_date(ds) for ds in (p_birth_str, p_death_str) if ds):
        has_style_note = any(
            tok in (str(cand.get("notes") or "") + " " + str(proposed.get("notes") or "")).lower()
            for tok in ("ст. ст", "н. ст", "julian", "gregorian", "ст.ст", "н.ст")
        )
        has_ev_style = any(e.get("date_old_style") or e.get("date_new_style") for e in linked_ev)
        if not (has_style_note or has_ev_style):
            checks.append({
                "rule": "calendar",
                "level": "WARN",
                "message": "Pre-1918 date lacks explicit Julian (ст. ст.) / Gregorian (н. ст.) style annotation.",
            })

    # 5. Anti-regression against rejected_matches (no None == None trap, respects distinct patronymics)
    p_place = norm_token(str(proposed.get("birth_place") or proposed.get("place") or ""))
    cand_ev_set = set(ev_ids)
    for rej in rejected_matches:
        rp_given, rp_patr, rp_surn = split_name_parts(str(rej.get("name") or ""), str(rej.get("surname") or ""))
        if not (cand_given and cand_surn and rp_given == cand_given and rp_surn == cand_surn):
            continue
        if _patronymics_conflict(cand_patr, rp_patr):
            continue
        r_birth = extract_year_int(rej.get("birth_year"))
        r_place = norm_token(str(rej.get("place") or ""))
        r_ev_set = set(rej.get("evidence_ids") or [])

        same_year = (p_birth is not None and r_birth is not None and abs(p_birth - r_birth) <= 2)
        same_patr = bool(cand_patr and rp_patr and cand_patr == rp_patr)
        shared_ev = bool(cand_ev_set and r_ev_set and (cand_ev_set & r_ev_set))
        same_place = bool(p_place and r_place and p_place == r_place)

        if shared_ev or same_year or (same_patr and (same_place or not p_place or not r_place)):
            checks.append({
                "rule": "anti_regression",
                "level": "BLOCK",
                "message": f"Matches previously rejected record {rej.get('candidate_id', '?')}: {rej.get('reason', 'no reason')}",
            })

    # Preserve manual contradicted status
    effective_status = "contradicted" if cand.get("status") == "contradicted" else status
    has_block = any(c["level"] == "BLOCK" for c in checks)
    has_warn = any(c["level"] == "WARN" for c in checks)
    verdict = "BLOCK" if has_block else ("WARN" if has_warn else "PASS")
    return {
        "verdict": verdict,
        "computed_status": effective_status,
        "distinct_groups": distinct,
        "checks": checks,
        "checked_at": dt.date.today().isoformat(),
    }


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------

def cmd_brief(args: argparse.Namespace) -> int:
    queue = load_queue(args.queue)
    _, indis, fams = parse_gedcom_summary(args.gedcom)
    cands_data = load_candidates(args.candidates)
    ev_by_id = {e["id"]: e for e in load_evidence(args.evidence) if "id" in e}

    lead = None
    if args.lead:
        lead = next((l for l in queue["leads"] if l["id"] == args.lead), None)
        if not lead:
            print(f"ERROR: lead {args.lead} not found in {args.queue}", file=sys.stderr)
            return 1
    elif not args.target:
        pending = [l for l in queue["leads"] if l.get("status") == "Pending"]
        pending.sort(key=lambda l: TIER_ORDER.get(l.get("tier", "side_enrich"), 9))
        lead = pending[0] if pending else None

    target_ids: list[str] = []
    lead_keywords: set[str] = set()
    branch = ""
    if args.target:
        target_ids = [args.target]
    elif lead:
        target_ids = list(lead.get("target_ids") or [])
        branch = str(lead.get("branch") or "")
        for s in lead.get("surnames") or []:
            lead_keywords.add(s)
        if lead.get("place"):
            lead_keywords.add(lead["place"])

    # Collect local subgraph (±2 hops)
    subgraph: set[str] = set()
    q: deque[tuple[str, int]] = deque((tid, 0) for tid in target_ids if tid in indis)
    while q:
        cid, depth = q.popleft()
        if cid in subgraph or depth > 2:
            continue
        subgraph.add(cid)
        p = indis[cid]
        for fid in p["famc"] + p["fams"]:
            fam = fams.get(fid)
            if not fam:
                continue
            for nxt in ([fam["husb"], fam["wife"]] + fam["children"]):
                if nxt and nxt in indis and nxt not in subgraph:
                    q.append((nxt, depth + 1))

    # Strict gazetteer keyword scope: never pollute maternal brief with paternal surnames
    gz_keywords: set[str] = set(lead_keywords)
    if not gz_keywords and args.target and args.target in indis and indis[args.target]["surname"]:
        gz_keywords.add(indis[args.target]["surname"])

    # Header section (always kept)
    header_lines: list[str] = ["# Sprint Brief"]
    if lead:
        header_lines.append(f"- Lead: **{lead['id']}** ({lead.get('tier', '')}) | Branch: `{branch}` | Status: `{lead.get('status')}`")
        header_lines.append(f"- Repository: {lead.get('repository', '')} | Collection: {lead.get('collection', '')}")
        header_lines.append(f"- Next step: {lead.get('next_step', '')}")
    elif target_ids:
        header_lines.append(f"- Target(s): {', '.join(target_ids)}")

    # Reserved footer sections (NEVER truncated away)
    reserved_lines: list[str] = []
    kw_norm = [norm_token(k) for k in gz_keywords if len(k) >= 3]
    scopes = [
        s for s in queue["checked_scopes"]
        if not lead or s.get("lead_id") == lead["id"] or any(k in norm_token(str(s)) for k in kw_norm)
    ]
    if scopes and not getattr(args, "no_scopes", False):
        dedup_scopes = []
        seen_scope_keys = set()
        for s in reversed(scopes):
            skey = (s.get("repo"), s.get("collection"), s.get("years"), s.get("query"))
            if skey in seen_scope_keys:
                continue
            seen_scope_keys.add(skey)
            dedup_scopes.append(s)
            if len(dedup_scopes) >= 5:
                break
        dedup_scopes.reverse()
        reserved_lines.append(f"\n## Already Checked Scopes (showing {len(dedup_scopes)}/{len(scopes)} unique — do not repeat)")
        for s in dedup_scopes:
            reserved_lines.append(f"- [{s.get('status')}] {s.get('repo')} | {s.get('collection')} | {s.get('years')} | q=`{s.get('query')}` -> {s.get('hits')} hit(s)")

    rejs = cands_data["rejected_matches"]
    if rejs:
        reserved_lines.append(f"\n## Rejected Matches ({len(rejs)} — do not re-investigate)")
        for r in rejs[-6:]:
            reserved_lines.append(f"- `{r.get('candidate_id')}` {r.get('name')} ({r.get('birth_year') or '?'}) — {r.get('reason')}")

    att = queue["attention_queue"]
    if att:
        reserved_lines.append(f"\n## Blocked / Attention Queue ({len(att)})")
        for a in att[-5:]:
            reserved_lines.append(f"- {a.get('url')} ({a.get('reason', 'gated')})")

    # Middle flexible sections (subgraph, gazetteer, open candidates)
    mid_lines: list[str] = ["", "## Local Subgraph (±2 hops)"]
    if not subgraph:
        mid_lines.append("- (no matching individuals found)")
    else:
        for iid in sorted(subgraph):
            p = indis[iid]
            dt_str = f"b. {p['birth_year'] or '?'}" + (" | DECEASED" if p["deceased"] else " | living")
            pl = f" | {p['place']}" if p["place"] else ""
            mid_lines.append(f"- `{iid}` {p['name']} ({p['sex']}, {dt_str}{pl})")

    if args.gazetteer.is_file() and kw_norm:
        gz_matches: list[str] = []
        for raw in args.gazetteer.read_text(encoding="utf-8").splitlines():
            s = raw.strip()
            if s.startswith("|") and "---" not in s and "Modern Place" not in s and "Standardized Form" not in s:
                if any(k in norm_token(s) for k in kw_norm):
                    gz_matches.append(s)
        if gz_matches:
            mid_lines.append("")
            mid_lines.append("## Relevant Variants (Gazetteer)")
            mid_lines.extend(gz_matches[:8])

    open_cands = [
        c for c in cands_data["candidates"]
        if c.get("status") not in ("promoted", "rejected-match")
        and (not branch or c.get("branch") == branch or c.get("target_id") in subgraph)
    ]
    mid_lines.append("")
    mid_lines.append(f"## Open Candidates ({len(open_cands)})")
    if not open_cands:
        mid_lines.append("- (none)")
    else:
        for c in open_cands[:10]:
            pr = c.get("proposed") or {}
            verdict = (c.get("gate_result") or {}).get("verdict", "?")
            mid_lines.append(f"- `{c['id']}` [{c.get('status')} | gate:{verdict}] {pr.get('name', '?')} -> {c.get('target_id', '?')} (ev: {','.join(c.get('evidence_ids') or [])})")
            for eid in (c.get("evidence_ids") or [])[:2]:
                if eid in ev_by_id:
                    e = ev_by_id[eid]
                    mid_lines.append(f"    - `{eid}` {e.get('repository', '')} {e.get('citation', '')} [grp:{e.get('independence_group', '')}]")

    header_txt = "\n".join(header_lines)
    reserved_txt = "\n".join(reserved_lines)
    mid_txt = "\n".join(mid_lines)

    budget_for_mid = max(200, args.max_chars - len(header_txt) - len(reserved_txt) - 100)
    if len(mid_txt) > budget_for_mid:
        mid_txt = mid_txt[:budget_for_mid].rstrip() + "\n... [subgraph/variants trimmed]"

    text = "\n".join(part for part in (header_txt, mid_txt, reserved_txt) if part)
    est_tokens = max(1, round(len(text) / 3.8))
    text += f"\n\n---\nBrief size: {len(text)} chars (~{est_tokens} tokens)"
    print(text)
    return 0


def cmd_add_evidence(args: argparse.Namespace) -> int:
    old_date = args.old_date or ""
    new_date = args.new_date or ""
    if old_date and not new_date:
        try:
            new_date, _ = convert_julian_to_gregorian(old_date)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    args.evidence_file.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(args.evidence_file):
        ev_list = load_evidence(args.evidence_file)
        eid = next_seq_id("E", [e.get("id", "") for e in ev_list])
        item = {
            "id": eid,
            "created_at": dt.date.today().isoformat(),
            "repository": args.repo,
            "citation": args.citation,
            "independence_group": args.group,
            "source_form": args.form,
            "info_quality": args.quality,
            "utility": args.utility,
            "date_old_style": old_date,
            "date_new_style": new_date,
            "verbatim_quote": args.quote,
            "url_or_scan": args.url or "",
            "notes": args.notes or "",
        }
        with args.evidence_file.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    date_info = f" | OS {old_date} -> NS {new_date}" if old_date else ""
    if not (args.url or "").strip():
        print("[WARN] add-evidence: --url is empty; attach scan path or URL for full traceability.", file=sys.stderr)
    print(f"ADDED EVIDENCE: {eid} [{args.repo} | grp={args.group}{date_info}]")
    return 0


def cmd_stage(args: argparse.Namespace) -> int:
    if args.payload_stdin:
        raw_json = sys.stdin.read()
    elif args.payload_json and args.payload_json.startswith("@"):
        raw_json = Path(args.payload_json[1:]).read_text(encoding="utf-8")
    elif args.payload_json:
        raw_json = args.payload_json
    else:
        print("ERROR: provide --payload-json or --payload-stdin", file=sys.stderr)
        return 1

    proposed = json.loads(raw_json)
    ev_by_id = {e["id"]: e for e in load_evidence(args.evidence_file) if "id" in e}
    ev_ids = [x.strip() for x in (args.evidence or "").split(",") if x.strip()]
    missing = [eid for eid in ev_ids if eid not in ev_by_id]
    if missing:
        print(f"ERROR: unknown evidence ID(s): {', '.join(missing)}", file=sys.stderr)
        return 1

    with _file_lock(args.candidates_file):
        return _cmd_stage_locked(args, proposed, ev_by_id, ev_ids)


def _cmd_stage_locked(args: argparse.Namespace, proposed: dict[str, Any], ev_by_id: dict[str, Any], ev_ids: list[str]) -> int:
    cands_data = load_candidates(args.candidates_file)
    _, indis, fams = parse_gedcom_summary(args.gedcom)

    if args.id:
        cand = next((c for c in cands_data["candidates"] if c["id"] == args.id), None)
        if not cand:
            print(f"ERROR: candidate {args.id} not found", file=sys.stderr)
            return 1
        cand["kind"] = args.kind
        cand["branch"] = args.branch
        cand["target_id"] = args.target or ""
        cand["proposed"] = proposed
        cand["evidence_ids"] = list(dict.fromkeys(ev_ids))
        if args.notes is not None:
            cand["notes"] = args.notes
        cand["updated_at"] = dt.date.today().isoformat()
    else:
        archived_ids = _load_promoted_archive_ids(args.candidates_file.parent / "promoted_candidates_archive.jsonl")
        cid = next_seq_id("C", [c.get("id", "") for c in cands_data["candidates"]] + list(archived_ids))
        cand = {
            "id": cid,
            "kind": args.kind,
            "branch": args.branch,
            "target_id": args.target or "",
            "proposed": proposed,
            "evidence_ids": list(dict.fromkeys(ev_ids)),
            "status": "hypothesis",
            "distinct_groups": 0,
            "notes": args.notes or "",
            "created_at": dt.date.today().isoformat(),
            "updated_at": dt.date.today().isoformat(),
            "gate_result": None,
        }
        cands_data["candidates"].append(cand)

    gate_res = run_gate_for_candidate(
        cand, indis, fams, ev_by_id, cands_data["candidates"], cands_data["rejected_matches"]
    )
    cand["status"] = gate_res["computed_status"]
    cand["distinct_groups"] = gate_res["distinct_groups"]
    cand["gate_result"] = gate_res

    save_candidates(args.candidates_file, cands_data)
    print(f"STAGED: {cand['id']} | status={cand['status']} | distinct_groups={cand['distinct_groups']} | gate={gate_res['verdict']}")
    for ch in gate_res["checks"]:
        print(f"  [{ch['level']}] ({ch['rule']}) {ch['message']}")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    cands_data = load_candidates(args.candidates_file)
    ev_by_id = {e["id"]: e for e in load_evidence(args.evidence_file) if "id" in e}
    _, indis, fams = parse_gedcom_summary(args.gedcom)

    if args.all:
        targets = [c for c in cands_data["candidates"] if c.get("status") not in ("promoted", "rejected-match")]
    else:
        if not args.candidate_id:
            print("ERROR: provide a candidate ID (e.g. C0001) or --all", file=sys.stderr)
            return 1
        found = next((c for c in cands_data["candidates"] if c["id"] == args.candidate_id), None)
        if not found:
            print(f"ERROR: candidate {args.candidate_id} not found", file=sys.stderr)
            return 1
        targets = [found]

    if not targets:
        print("GATE: 0 open candidates to check.")
        return 0

    blocked = 0
    for cand in targets:
        res = run_gate_for_candidate(
            cand, indis, fams, ev_by_id, cands_data["candidates"], cands_data["rejected_matches"]
        )
        cand["status"] = res["computed_status"]
        cand["distinct_groups"] = res["distinct_groups"]
        cand["gate_result"] = res
        if res["verdict"] == "BLOCK":
            blocked += 1
        print(f"GATE {cand['id']}: {res['verdict']} | status={cand['status']} | groups={res['distinct_groups']}")
        for ch in res["checks"]:
            print(f"  [{ch['level']}] ({ch['rule']}) {ch['message']}")

    save_candidates(args.candidates_file, cands_data)
    return 2 if blocked else 0


def cmd_reject(args: argparse.Namespace) -> int:
    cands_data = load_candidates(args.candidates_file)
    cand = next((c for c in cands_data["candidates"] if c["id"] == args.candidate_id), None)
    if not cand:
        print(f"ERROR: candidate {args.candidate_id} not found", file=sys.stderr)
        return 1
    proposed = cand.get("proposed") or {}
    cand["status"] = "rejected-match"
    cand["rejected_reason"] = args.reason
    cand["updated_at"] = dt.date.today().isoformat()
    cands_data["rejected_matches"].append({
        "candidate_id": cand["id"],
        "name": proposed.get("name", ""),
        "surname": proposed.get("maiden_surname") or proposed.get("surname") or "",
        "birth_year": extract_year_int(proposed.get("birth_date") or proposed.get("birth_year")),
        "place": proposed.get("birth_place") or proposed.get("place") or "",
        "evidence_ids": cand.get("evidence_ids") or [],
        "reason": args.reason,
        "rejected_at": dt.date.today().isoformat(),
    })
    save_candidates(args.candidates_file, cands_data)
    print(f"REJECTED: {cand['id']} logged to rejected_matches ({args.reason})")
    return 0


def _iso_to_ged_date(val: str, calendar_style: str = "") -> str:
    months = ["", "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
    s = (val or "").strip()
    prefix = ""
    if s.startswith(("@#DJULIAN@", "@#DGREGORIAN@")):
        return s
    style = (calendar_style or "").strip().lower()
    if style in ("julian", "old", "old_style", "os"):
        prefix = "@#DJULIAN@ "
    elif style in ("gregorian", "new", "new_style", "ns"):
        prefix = "@#DGREGORIAN@ "
    if ISO_DATE_RE.match(s):
        y, m, d = map(int, s.split("-"))
        return f"{prefix}{d:02d} {months[m]} {y}"
    return f"{prefix}{s}" if prefix and s else s


def _next_xref(prefix: str, existing: list[str]) -> str:
    nums = []
    for x in existing:
        m = re.fullmatch(rf"@{re.escape(prefix)}(\d+)@", x)
        if m:
            nums.append(int(m.group(1)))
    return f"@{prefix}{(max(nums) + 1) if nums else 1}@"


def _ensure_sour_record(records: list[Node], existing_xrefs: list[str], ev: dict[str, Any], insert_idx: int) -> tuple[str, int]:
    """Reuse existing @S...@ record if TITL + Independence-Group match."""
    titl = f"{ev.get('repository', '')} {ev.get('citation', '')}".strip()
    grp = f"Independence-Group: {ev.get('independence_group', '')}"
    for r in records:
        if r.tag == "SOUR" and r.xref:
            if child_val(r, "TITL") == titl and any(c.tag == "NOTE" and c.value.strip() == grp for c in r.children):
                return r.xref, insert_idx
    sx = _next_xref("S", existing_xrefs)
    existing_xrefs.append(sx)
    snode = Node(level=0, tag="SOUR", xref=sx)
    snode.children.append(Node(level=1, tag="TITL", value=titl))
    snode.children.append(Node(level=1, tag="NOTE", value=grp))
    records.insert(insert_idx, snode)
    return sx, insert_idx + 1


def _has_child_value(node: Node, tag: str, value: str) -> bool:
    return any(ch.tag == tag and ch.value.strip() == value for ch in node.children)


def _link_pair(
    records: list[Node],
    existing_xrefs: list[str],
    trlr_idx: int,
    node_a: Node,
    node_b: Node,
    relation: str,
    family_id: str = "",
) -> int:
    """Link node_b relative to node_a (relation: father|mother|parent|child|spouse|sibling)."""
    rel = relation.lower()
    a_id = node_a.xref or ""
    b_id = node_b.xref or ""
    b_sex = child_val(node_b, "SEX").upper()
    a_sex = child_val(node_a, "SEX").upper()

    if rel in ("father", "mother", "parent"):
        famc_ref = child_val(node_a, "FAMC")
        fam_node = next((r for r in records if r.tag == "FAM" and r.xref == famc_ref), None) if famc_ref else None
        if not fam_node:
            famc_ref = _next_xref("F", existing_xrefs)
            existing_xrefs.append(famc_ref)
            fam_node = Node(level=0, tag="FAM", xref=famc_ref)
            fam_node.children.append(Node(level=1, tag="CHIL", value=a_id))
            node_a.children.append(Node(level=1, tag="FAMC", value=famc_ref))
            records.insert(trlr_idx, fam_node)
            trlr_idx += 1
        role_tag = "WIFE" if (rel == "mother" or (rel == "parent" and b_sex == "F")) else "HUSB"
        if child_first(fam_node, role_tag):
            raise ValueError(f"Family {famc_ref} already has {role_tag}; refusing duplicate slot.")
        fam_node.children.append(Node(level=1, tag=role_tag, value=b_id))
        if not _has_child_value(node_b, "FAMS", famc_ref):
            node_b.children.append(Node(level=1, tag="FAMS", value=famc_ref))

    elif rel == "sibling":
        famc_ref = child_val(node_a, "FAMC")
        fam_node = next((r for r in records if r.tag == "FAM" and r.xref == famc_ref), None) if famc_ref else None
        if not fam_node:
            famc_ref = _next_xref("F", existing_xrefs)
            existing_xrefs.append(famc_ref)
            fam_node = Node(level=0, tag="FAM", xref=famc_ref)
            fam_node.children.append(Node(level=1, tag="CHIL", value=a_id))
            node_a.children.append(Node(level=1, tag="FAMC", value=famc_ref))
            records.insert(trlr_idx, fam_node)
            trlr_idx += 1
        if not _has_child_value(fam_node, "CHIL", b_id):
            fam_node.children.append(Node(level=1, tag="CHIL", value=b_id))
        if not _has_child_value(node_b, "FAMC", famc_ref):
            node_b.children.append(Node(level=1, tag="FAMC", value=famc_ref))

    elif rel == "spouse":
        fams_ref = _next_xref("F", existing_xrefs)
        existing_xrefs.append(fams_ref)
        fam_node = Node(level=0, tag="FAM", xref=fams_ref)
        if b_sex == "F" or (a_sex == "M" and b_sex != "M"):
            fam_node.children.append(Node(level=1, tag="HUSB", value=a_id))
            fam_node.children.append(Node(level=1, tag="WIFE", value=b_id))
        else:
            fam_node.children.append(Node(level=1, tag="HUSB", value=b_id))
            fam_node.children.append(Node(level=1, tag="WIFE", value=a_id))
        node_a.children.append(Node(level=1, tag="FAMS", value=fams_ref))
        node_b.children.append(Node(level=1, tag="FAMS", value=fams_ref))
        records.insert(trlr_idx, fam_node)
        trlr_idx += 1

    elif rel == "child":
        fam_node = None
        if family_id:
            fam_node = next((r for r in records if r.tag == "FAM" and r.xref == family_id), None)
        if not fam_node:
            a_fams = [c.value.strip() for c in node_a.children if c.tag == "FAMS"]
            if len(a_fams) == 1:
                fam_node = next((r for r in records if r.tag == "FAM" and r.xref == a_fams[0]), None)
        if not fam_node:
            fams_ref = _next_xref("F", existing_xrefs)
            existing_xrefs.append(fams_ref)
            fam_node = Node(level=0, tag="FAM", xref=fams_ref)
            role_tag = "WIFE" if a_sex == "F" else "HUSB"
            fam_node.children.append(Node(level=1, tag=role_tag, value=a_id))
            node_a.children.append(Node(level=1, tag="FAMS", value=fams_ref))
            records.insert(trlr_idx, fam_node)
            trlr_idx += 1
        if not _has_child_value(fam_node, "CHIL", b_id):
            fam_node.children.append(Node(level=1, tag="CHIL", value=b_id))
        if not _has_child_value(node_b, "FAMC", fam_node.xref or ""):
            node_b.children.append(Node(level=1, tag="FAMC", value=fam_node.xref or ""))

    else:
        raise ValueError(f"Unsupported relation {relation!r} (expected father/mother/parent/sibling/spouse/child)")

    return trlr_idx


def _upsert_event(indi: Node, tag: str, date_val: str | None, place_val: str | None, *, replace_y: bool = False) -> None:
    if not date_val and not place_val:
        return
    ev_node = child_first(indi, tag)
    if not ev_node:
        ev_node = Node(level=1, tag=tag)
        indi.children.append(ev_node)
    elif replace_y and ev_node.value.strip().upper() == "Y":
        ev_node.value = ""
    if date_val:
        dnode = child_first(ev_node, "DATE")
        ged_d = _iso_to_ged_date(str(date_val))
        if dnode:
            dnode.value = ged_d
        else:
            ev_node.children.append(Node(level=2, tag="DATE", value=ged_d))
    if place_val:
        pnode = child_first(ev_node, "PLAC")
        if pnode:
            pnode.value = str(place_val)
        else:
            ev_node.children.append(Node(level=2, tag="PLAC", value=str(place_val)))


def _apply_bio_fields(indi: Node, proposed: dict[str, Any]) -> None:
    """Preserve occupation, estate, religion, education, military, cause of death, and facts."""
    def _has_tag_val(tag: str, val: str) -> bool:
        return any(c.tag == tag and c.value.strip() == val for c in indi.children)

    for key, tag in (
        ("occupation", "OCCU"),
        ("social_status", "CAST"),
        ("caste", "CAST"),
        ("religion", "RELI"),
        ("education", "EDUC"),
    ):
        raw = proposed.get(key)
        if raw:
            val = str(raw).strip()
            if val and not _has_tag_val(tag, val):
                indi.children.append(Node(level=1, tag=tag, value=val))

    if proposed.get("military"):
        mval = str(proposed["military"]).strip()
        if mval and not _has_tag_val("MILT", mval):
            mnode = Node(level=1, tag="MILT", value=mval)
            if proposed.get("military_date"):
                mnode.children.append(Node(level=2, tag="DATE", value=_iso_to_ged_date(str(proposed["military_date"]))))
            if proposed.get("military_place"):
                mnode.children.append(Node(level=2, tag="PLAC", value=str(proposed["military_place"]).strip()))
            indi.children.append(mnode)

    if proposed.get("cause_of_death"):
        caus = str(proposed["cause_of_death"]).strip()
        if caus:
            deat_node = child_first(indi, "DEAT")
            if not deat_node:
                deat_node = Node(level=1, tag="DEAT")
                indi.children.append(deat_node)
            cnode = child_first(deat_node, "CAUS")
            if cnode:
                cnode.value = caus
            else:
                deat_node.children.append(Node(level=2, tag="CAUS", value=caus))

    for list_key in ("facts", "events"):
        items = proposed.get(list_key)
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                ev_type = str(item.get("type") or "Факт").strip()
                ev_val = str(item.get("value") or "").strip()
                enode = Node(level=1, tag="EVEN", value=ev_val)
                enode.children.append(Node(level=2, tag="TYPE", value=ev_type))
                if item.get("date"):
                    enode.children.append(Node(level=2, tag="DATE", value=_iso_to_ged_date(str(item["date"]))))
                if item.get("place"):
                    enode.children.append(Node(level=2, tag="PLAC", value=str(item["place"]).strip()))
                if item.get("note"):
                    enode.children.append(Node(level=2, tag="NOTE", value=str(item["note"]).strip()))
                indi.children.append(enode)

    if proposed.get("notes"):
        nval = str(proposed["notes"]).strip()
        if nval and not _has_tag_val("NOTE", nval):
            indi.children.append(Node(level=1, tag="NOTE", value=nval))


def cmd_promote(args: argparse.Namespace) -> int:
    cands_data = load_candidates(args.candidates_file)
    ev_by_id = {e["id"]: e for e in load_evidence(args.evidence_file) if "id" in e}
    records, indis, fams = parse_gedcom_summary(args.gedcom)

    cand = next((c for c in cands_data["candidates"] if c["id"] == args.candidate_id), None)
    if not cand:
        print(f"ERROR: candidate {args.candidate_id} not found", file=sys.stderr)
        return 1
    if cand.get("status") == "promoted":
        print(f"Candidate {cand['id']} is already promoted.")
        return 0
    if cand.get("status") == "rejected-match":
        print(f"ERROR: candidate {cand['id']} is marked rejected-match.", file=sys.stderr)
        return 1

    gate_res = run_gate_for_candidate(
        cand, indis, fams, ev_by_id, cands_data["candidates"], cands_data["rejected_matches"]
    )
    cand["gate_result"] = gate_res
    cand["status"] = gate_res["computed_status"]
    cand["distinct_groups"] = gate_res["distinct_groups"]

    print(f"PROMOTE CHECK {cand['id']}: gate={gate_res['verdict']} | status={cand['status']} | groups={gate_res['distinct_groups']}")
    for ch in gate_res["checks"]:
        print(f"  [{ch['level']}] ({ch['rule']}) {ch['message']}")

    if gate_res["verdict"] == "BLOCK":
        save_candidates(args.candidates_file, cands_data)
        print("REFUSED: Verification Gate returned BLOCK. Resolve blockers before promoting.", file=sys.stderr)
        return 2

    if gate_res["verdict"] == "WARN" and not getattr(args, "force_warn", False):
        save_candidates(args.candidates_file, cands_data)
        print(
            "REFUSED: Verification Gate returned WARN (single-source or uncorroborated). "
            "Add a second independent source or pass --force-warn after Antigravity audit approval.",
            file=sys.stderr,
        )
        return 3

    proposed = cand.get("proposed") or {}
    if not args.confirm:
        print("\nPREVIEW ONLY (no changes written to GEDCOM). Proposed payload:")
        print(json.dumps(proposed, ensure_ascii=False, separators=(",", ":")))
        print(f"\nRe-run with --confirm to apply to {args.gedcom}.")
        return 0

    trlr_idx = next((i for i, r in enumerate(records) if r.tag == "TRLR"), len(records))
    existing_xrefs = [r.xref for r in records if r.xref]

    sour_refs: list[str] = []
    for eid in cand.get("evidence_ids") or []:
        ev = ev_by_id.get(eid)
        if not ev:
            continue
        sx, trlr_idx = _ensure_sour_record(records, existing_xrefs, ev, trlr_idx)
        if sx not in sour_refs:
            sour_refs.append(sx)

    promoted_xref = ""
    try:
        if cand["kind"] == "new_person":
            new_xref = _next_xref("I", existing_xrefs)
            existing_xrefs.append(new_xref)
            promoted_xref = new_xref
            inode = Node(level=0, tag="INDI", xref=new_xref)
            raw_name = str(proposed.get("name") or "Unknown")
            surn = str(proposed.get("maiden_surname") or proposed.get("surname") or "")
            if "/" not in raw_name and surn:
                givn = re.sub(rf"(?:^|\s){re.escape(surn)}(?:\s|$)", " ", raw_name).strip()
                ged_name = f"{givn} /{surn}/".strip()
            else:
                ged_name = raw_name
                givn = " ".join(re.sub(r"/[^/]*/", " ", raw_name).split())
                if not surn and "/" in raw_name:
                    m = re.search(r"/([^/]+)/", raw_name)
                    surn = m.group(1).strip() if m else ""
            nnode = Node(level=1, tag="NAME", value=ged_name)
            if givn:
                nnode.children.append(Node(level=2, tag="GIVN", value=givn))
            if surn:
                nnode.children.append(Node(level=2, tag="SURN", value=surn))
                nnode.children.append(Node(level=2, tag="TYPE", value="birth"))
            inode.children.append(nnode)

            sex = str(proposed.get("sex") or "").upper()
            if sex in ("M", "F"):
                inode.children.append(Node(level=1, tag="SEX", value=sex))

            _upsert_event(inode, "BIRT", proposed.get("birth_date") or proposed.get("birth_year"), proposed.get("birth_place") or proposed.get("place"))
            d_date = proposed.get("death_date") or proposed.get("death_year")
            d_place = proposed.get("death_place")
            if d_date or d_place:
                _upsert_event(inode, "DEAT", d_date, d_place, replace_y=True)
            elif proposed.get("deceased"):
                inode.children.append(Node(level=1, tag="DEAT", value="Y"))
            if proposed.get("resi_place"):
                _upsert_event(inode, "RESI", None, proposed.get("resi_place"))
            _apply_bio_fields(inode, proposed)
            for assoc in (proposed.get("associates") or []):
                if isinstance(assoc, dict):
                    axref = str(assoc.get("xref") or "").strip()
                    arole = str(assoc.get("role") or "associate").strip()
                    aname = str(assoc.get("name") or "").strip()
                    if axref:
                        anode = Node(level=1, tag="ASSO", value=axref)
                        anode.children.append(Node(level=2, tag="RELA", value=arole))
                        if aname:
                            anode.children.append(Node(level=2, tag="NOTE", value=aname))
                        inode.children.append(anode)

            inode.children.append(Node(level=1, tag="NOTE", value=f"Evidence: {cand['status']} ({cand['id']})"))
            for sx in sour_refs:
                inode.children.append(Node(level=1, tag="SOUR", value=sx))

            relation = str(proposed.get("relation") or "").lower()
            target_id = cand.get("target_id") or ""
            target_node = next((r for r in records if r.tag == "INDI" and r.xref == target_id), None)
            if target_node and relation:
                trlr_idx = _link_pair(
                    records, existing_xrefs, trlr_idx, target_node, inode, relation,
                    family_id=str(proposed.get("family_id") or ""),
                )
            records.insert(trlr_idx, inode)

        elif cand["kind"] == "update_person":
            target_id = cand.get("target_id") or ""
            target_node = next((r for r in records if r.tag == "INDI" and r.xref == target_id), None)
            if not target_node:
                raise ValueError(f"target_id {target_id} not found in {args.gedcom}")
            promoted_xref = target_id
            _upsert_event(target_node, "BIRT", proposed.get("birth_date") or proposed.get("birth_year"), proposed.get("birth_place") or proposed.get("place"))
            d_date = proposed.get("death_date") or proposed.get("death_year")
            d_place = proposed.get("death_place")
            if d_date or d_place:
                _upsert_event(target_node, "DEAT", d_date, d_place, replace_y=True)
            elif proposed.get("deceased") and not child_first(target_node, "DEAT"):
                target_node.children.append(Node(level=1, tag="DEAT", value="Y"))
            if proposed.get("resi_place"):
                _upsert_event(target_node, "RESI", None, proposed.get("resi_place"))
            _apply_bio_fields(target_node, proposed)
            if proposed.get("maiden_surname"):
                ms = str(proposed["maiden_surname"]).strip()
                first_name = child_first(target_node, "NAME")
                givn = (child_val(first_name, "GIVN") or re.sub(r"/[^/]*/", "", first_name.value).strip()) if first_name else ""
                mnode = Node(level=1, tag="NAME", value=f"{givn} /{ms}/".strip())
                if givn:
                    mnode.children.append(Node(level=2, tag="GIVN", value=givn))
                mnode.children.append(Node(level=2, tag="SURN", value=ms))
                mnode.children.append(Node(level=2, tag="TYPE", value="birth"))
                # Insert maiden surname as primary NAME
                idx_n = next((i for i, c in enumerate(target_node.children) if c.tag == "NAME"), 0)
                target_node.children.insert(idx_n, mnode)
            if proposed.get("married_surname"):
                ms = str(proposed["married_surname"]).strip()
                first_name = child_first(target_node, "NAME")
                givn = child_val(first_name, "GIVN") if first_name else ""
                mnode = Node(level=1, tag="NAME", value=f"{givn} /{ms}/".strip())
                if givn:
                    mnode.children.append(Node(level=2, tag="GIVN", value=givn))
                mnode.children.append(Node(level=2, tag="SURN", value=ms))
                mnode.children.append(Node(level=2, tag="TYPE", value="married"))
                target_node.children.append(mnode)
            target_node.children.append(Node(level=1, tag="NOTE", value=f"Evidence: {cand['status']} ({cand['id']})"))
            for sx in sour_refs:
                if not _has_child_value(target_node, "SOUR", sx):
                    target_node.children.append(Node(level=1, tag="SOUR", value=sx))

        elif cand["kind"] == "link_family":
            target_id = cand.get("target_id") or ""
            second_id = str(proposed.get("second_id") or "")
            relation = str(proposed.get("relation") or "")
            node_a = next((r for r in records if r.tag == "INDI" and r.xref == target_id), None)
            node_b = next((r for r in records if r.tag == "INDI" and r.xref == second_id), None)
            if not node_a or not node_b:
                raise ValueError(f"link_family requires valid target_id ({target_id}) and second_id ({second_id}).")
            promoted_xref = f"{target_id}<->{second_id}"
            trlr_idx = _link_pair(
                records, existing_xrefs, trlr_idx, node_a, node_b, relation,
                family_id=str(proposed.get("family_id") or ""),
            )
        else:
            raise ValueError(f"Unsupported promote kind {cand['kind']!r}")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    # Validate in-memory before writing; keep backup for atomic rollback
    out_text = "\n".join(ln for rec in records for ln in rec.to_lines()) + "\n"
    backup_path = args.gedcom.with_name(f".{args.gedcom.name}.bak")
    shutil.copy2(args.gedcom, backup_path)
    try:
        _atomic_write_text(args.gedcom, out_text)
        v_records, v_parse_err = parse_gedcom(args.gedcom)
        v_errors = validate_records(v_records, v_parse_err)
        if v_errors:
            raise RuntimeError(f"Post-write GEDCOM validation failed: {v_errors[0]}")
    except Exception as exc:
        shutil.copy2(backup_path, args.gedcom)
        print(f"ROLLBACK: restored {args.gedcom} from backup due to error: {exc}", file=sys.stderr)
        return 2
    finally:
        if backup_path.exists():
            backup_path.unlink()

    cand["status"] = "promoted"
    cand["promoted_at"] = dt.date.today().isoformat()
    cand["promoted_xref"] = promoted_xref
    save_candidates(args.candidates_file, cands_data)
    print(f"PROMOTED: {cand['id']} -> {promoted_xref} in {args.gedcom}")

    if not args.no_rebuild and args.gedcom.resolve() == DEFAULT_GEDCOM.resolve():
        py = sys.executable
        subprocess.run([py, str(SCRIPT_DIR / "gedcom_tools.py"), "validate", str(args.gedcom)], check=True)
        subprocess.run([py, str(SCRIPT_DIR / "gedcom_tools.py"), "redact", str(args.gedcom), "exports/family_public.ged"], check=True)
        subprocess.run([py, str(SCRIPT_DIR / "build_tree.py")], check=True)
    return 0


class _NoiseStrippingParser(HTMLParser):
    """Strips script/style/nav/footer/header noise and keeps each <tr> as a single line."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._tr_depth = 0
        self._current_href: str | None = None
        self._cells: list[str] = []
        self._cell_buf: list[str] = []
        self._buf: list[str] = []
        self.lines: list[str] = []

    def _flush_line(self) -> None:
        text = " ".join("".join(self._buf).split())
        if text:
            self.lines.append(text)
        self._buf = []

    def _flush_cell(self) -> None:
        text = " ".join("".join(self._cell_buf).split())
        if text:
            self._cells.append(text)
        self._cell_buf = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "tr":
            if self._tr_depth == 0:
                self._flush_line()
                self._cells = []
                self._cell_buf = []
            self._tr_depth += 1
        elif t in ("td", "th") and self._tr_depth > 0:
            self._flush_cell()
        elif self._tr_depth > 0 and t in ("br", "p", "div", "li"):
            self._cell_buf.append(" ")
        elif t in ("p", "li", "div", "h1", "h2", "h3", "h4", "br"):
            self._flush_line()
        if t == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("#", "javascript:")):
                self._current_href = href

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "a" and self._current_href:
            target = self._cell_buf if self._tr_depth > 0 else self._buf
            target.append(f" ({self._current_href})")
            self._current_href = None
        if t in ("td", "th") and self._tr_depth > 0:
            self._flush_cell()
        elif t == "tr" and self._tr_depth > 0:
            self._tr_depth -= 1
            if self._tr_depth == 0:
                self._flush_cell()
                if self._cells:
                    self.lines.append(" | ".join(self._cells))
                self._cells = []
        elif self._tr_depth == 0 and t in ("p", "li", "div", "h1", "h2", "h3", "h4"):
            self._flush_line()

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            target = self._cell_buf if self._tr_depth > 0 else self._buf
            target.append(html.unescape(data))

    def close(self) -> None:
        super().close()
        if self._tr_depth > 0:
            self._flush_cell()
            if self._cells:
                self.lines.append(" | ".join(self._cells))
        self._flush_line()


def cmd_filter_html(args: argparse.Namespace) -> int:
    if args.cache_key:
        c_path = args.cache_dir / f"{args.cache_key}.txt"
        if not c_path.is_file():
            print(f"ERROR: cache key {args.cache_key!r} not found at {c_path}", file=sys.stderr)
            return 1
        raw_html = c_path.read_text(encoding="utf-8", errors="replace")
    elif args.file == "-" or not args.file:
        raw_html = sys.stdin.read()
    else:
        raw_html = Path(args.file).read_text(encoding="utf-8", errors="replace")

    parser = _NoiseStrippingParser()
    parser.feed(raw_html)
    parser.close()

    if args.no_normalize:
        keywords = [k.strip().lower() for k in args.keywords.split(",") if k.strip()]
        match_fn = lambda ln: any(kw in ln.lower() for kw in keywords)
    else:
        keywords = [norm_token(k) for k in args.keywords.split(",") if norm_token(k)]
        match_fn = lambda ln: any(kw in norm_token(ln) for kw in keywords)

    matched_idx: set[int] = set()
    for i, line in enumerate(parser.lines):
        if match_fn(line):
            for j in range(max(0, i - args.context_lines), min(len(parser.lines), i + args.context_lines + 1)):
                matched_idx.add(j)

    out_lines: list[str] = []
    seen: set[str] = set()
    for i in sorted(matched_idx):
        ln = parser.lines[i]
        if ln not in seen:
            seen.add(ln)
            out_lines.append(ln)

    body = "\n".join(out_lines)
    if len(body) > args.max_chars:
        body = body[: args.max_chars].rstrip() + "\n... [truncated]"

    orig_len = max(1, len(raw_html))
    saved_pct = (1 - (len(body) / orig_len)) * 100
    print(f"# Filtered HTML ({len(raw_html)} -> {len(body)} chars, {saved_pct:.1f}% saved, {len(out_lines)} lines)")
    print(body)
    return 0


def cmd_cache_put(args: argparse.Namespace) -> int:
    if args.stdin:
        raw = sys.stdin.read()
    elif args.file:
        raw = Path(args.file).read_text(encoding="utf-8", errors="replace")
    else:
        print("ERROR: provide a file path or --stdin", file=sys.stderr)
        return 1
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{args.url}\n{raw}".encode("utf-8")).hexdigest()[:16]
    blob_path = args.cache_dir / f"{key}.txt"
    _atomic_write_text(blob_path, raw)
    idx_path = args.cache_dir / "index.json"
    idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.is_file() else {}
    idx[key] = {
        "key": key,
        "url": args.url,
        "saved_at": dt.date.today().isoformat(),
        "chars": len(raw),
    }
    _atomic_write_text(idx_path, json.dumps(idx, ensure_ascii=False, indent=2) + "\n")
    print(f"CACHED: key={key} chars={len(raw)} url={args.url}")
    return 0


def cmd_sources(args: argparse.Namespace) -> int:
    q = args.query.strip()
    parts: list[str] = []
    skill_script = REPO_ROOT / ".opencode" / "skills" / "genealogy-research" / "scripts" / "find_sources.py"
    if skill_script.is_file():
        res = subprocess.run(
            [sys.executable, str(skill_script), "--query", q],
            capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT),
        )
        if res.returncode == 0 and res.stdout.strip():
            parts.append("## Skill Source Catalog\n" + res.stdout.strip()[:2800])
        elif res.stdout.strip():
            parts.append("## Skill Source Catalog\n" + res.stdout.strip()[:1200])
    if args.gazetteer.is_file():
        kw_low = [norm_token(k) for k in re.split(r"[|,]", q) if norm_token(k)]
        matches = []
        for raw in args.gazetteer.read_text(encoding="utf-8").splitlines():
            s = raw.strip()
            if s.startswith("|") and "---" not in s and any(k in norm_token(s) for k in kw_low):
                matches.append(s)
        if matches:
            parts.append("## Local Gazetteer Matches\n" + "\n".join(matches[:10]))
    if not parts:
        print(f"No sources found for {q!r}.")
        return 0
    print("\n\n".join(parts))
    return 0


def cmd_media_audit(args: argparse.Namespace) -> int:
    scans_dir = args.scans_dir
    files: list[dict[str, Any]] = []
    by_sha: dict[str, list[str]] = {}
    pil_image = None
    try:
        from PIL import Image  # type: ignore
        pil_image = Image
    except Exception:
        pass

    if scans_dir.is_dir():
        for p in sorted(scans_dir.rglob("*")):
            if not p.is_file() or p.name == ".gitkeep":
                continue
            raw = p.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            md5 = hashlib.md5(raw).hexdigest()
            rel = p.relative_to(scans_dir).as_posix()
            entry: dict[str, Any] = {"path": rel, "bytes": len(raw), "sha256": sha, "md5": md5}
            if pil_image and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"):
                try:
                    with pil_image.open(p) as im:
                        entry["width"], entry["height"] = im.size
                except Exception:
                    pass
            files.append(entry)
            by_sha.setdefault(sha, []).append(rel)

    duplicates = [paths for paths in by_sha.values() if len(paths) > 1]
    manifest = {
        "generated_at": dt.date.today().isoformat(),
        "scans_dir": str(scans_dir.as_posix()),
        "file_count": len(files),
        "duplicate_groups": duplicates,
        "files": files,
    }
    _atomic_write_text(args.out, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(f"MEDIA AUDIT: {len(files)} file(s), {len(duplicates)} duplicate group(s) -> {args.out}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    checks: list[tuple[str, bool, str]] = []

    # 1. GEDCOM
    try:
        recs, perr = parse_gedcom(args.gedcom)
        errs = validate_records(recs, perr)
        n_indi = sum(1 for r in recs if r.tag == "INDI")
        n_fam = sum(1 for r in recs if r.tag == "FAM")
        checks.append(("data/family.ged", not errs, f"{n_indi} INDI, {n_fam} FAM, {len(errs)} error(s)"))
    except Exception as exc:
        checks.append(("data/family.ged", False, str(exc)))

    # 2. evidence.jsonl
    try:
        evs = load_evidence(args.evidence)
        checks.append(("data/evidence.jsonl", True, f"{len(evs)} record(s)"))
    except Exception as exc:
        checks.append(("data/evidence.jsonl", False, str(exc)))

    # 3. candidates.json & frontier_queue.json
    try:
        cd = load_candidates(args.candidates)
        checks.append(("data/candidates.json", True, f"{len(cd['candidates'])} candidate(s), {len(cd['rejected_matches'])} rejected"))
    except Exception as exc:
        checks.append(("data/candidates.json", False, str(exc)))

    try:
        q = load_queue(args.queue)
        checks.append(("data/frontier_queue.json", True, f"{len(q['leads'])} lead(s), {len(q['checked_scopes'])} scope(s), {len(q['attention_queue'])} blocked"))
    except Exception as exc:
        checks.append(("data/frontier_queue.json", False, str(exc)))

    # 4. opencode.json & enabled local MCP commands
    oc_path = args.opencode_json
    try:
        oc = json.loads(oc_path.read_text(encoding="utf-8"))
        servers = (oc.get("mcp") or {}).get("servers") or {}
        missing_paths: list[str] = []
        enabled_names: list[str] = []
        portable_mode = bool(getattr(args, "portable", False)) or (
            not bool(getattr(args, "strict_paths", False))
            and (sys.platform != "win32" or os.environ.get("CI") == "true" or os.environ.get("LINEAGE_DOCTOR_PORTABLE") == "1")
        )
        foreign_paths: list[str] = []
        for sname, cfg in servers.items():
            if cfg.get("disabled"):
                continue
            enabled_names.append(sname)
            if cfg.get("type") == "local":
                base_cwd = (oc_path.parent / (cfg.get("cwd") or ".")).resolve()
                for raw_arg in (cfg.get("command") or [])[:2]:
                    arg = re.sub(r"\{env:([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: os.environ.get(m.group(1), ""), str(raw_arg)).strip()
                    if not arg:
                        if "{env:" in str(raw_arg) and portable_mode:
                            foreign_paths.append(f"{sname}:{raw_arg}")
                        elif "{env:" in str(raw_arg):
                            missing_paths.append(f"{sname}:{raw_arg}")
                        continue
                    if ":" in arg or "/" in arg or "\\" in arg:
                        is_win_target = bool(re.match(r"^[A-Za-z]:[\\/]", arg)) or arg.lower().endswith(".exe") or "/scripts/" in arg.lower().replace("\\", "/") and arg.lower().endswith("python.exe")
                        cand_path = Path(arg) if (Path(arg).is_absolute() or re.match(r"^[A-Za-z]:[\\/]", arg)) else (base_cwd / arg)
                        if not cand_path.exists():
                            if portable_mode and ((is_win_target and sys.platform != "win32") or (not is_win_target and sys.platform == "win32")):
                                foreign_paths.append(f"{sname}:{raw_arg}")
                            else:
                                missing_paths.append(f"{sname}:{raw_arg}")
        detail_parts = [f"enabled=[{', '.join(enabled_names)}]"]
        if missing_paths:
            detail_parts.append(f"missing={missing_paths}")
        if foreign_paths:
            detail_parts.append(f"foreign_host_warn={len(foreign_paths)}")
        checks.append(("opencode.json", not missing_paths, " ".join(detail_parts)))
    except Exception as exc:
        checks.append(("opencode.json", False, str(exc)))

    # 5. lineage_mcp.py syntax compile
    mcp_py = SCRIPT_DIR / "lineage_mcp.py"
    try:
        py_compile.compile(str(mcp_py), doraise=True)
        checks.append(("scripts/lineage_mcp.py", True, "compiles cleanly"))
    except Exception as exc:
        checks.append(("scripts/lineage_mcp.py", False, str(exc)))

    # 6. Exports privacy audit (check generated public exports for living-person leaks)
    exports_dir = REPO_ROOT / "exports"
    if exports_dir.is_dir():
        try:
            ged_recs, _ = parse_gedcom(args.gedcom)
            from gedcom_tools import collect_living_name_patterns, is_living as _is_living
            cur_yr = dt.date.today().year
            liv_ids = {r.xref for r in ged_recs if r.tag == "INDI" and r.xref and _is_living(r, cur_yr, 105)}
            liv_pat = collect_living_name_patterns(ged_recs, liv_ids)
            leaked_files: list[str] = []
            public_targets = [
                exports_dir / "family_public.ged",
                exports_dir / "family_tree_public.html",
            ]
            nlm_dir = exports_dir / "notebooklm"
            if nlm_dir.is_dir():
                public_targets.extend(sorted(nlm_dir.glob("*")))
            reports_dir = REPO_ROOT / "reports"
            if reports_dir.is_dir():
                public_targets.extend(sorted(p for p in reports_dir.glob("*") if p.is_file()))
            checked_pub = 0
            for pf in public_targets:
                if pf.is_file():
                    checked_pub += 1
                    if liv_pat and liv_pat.search(pf.read_text(encoding="utf-8", errors="replace")):
                        leaked_files.append(pf.relative_to(REPO_ROOT).as_posix())
            checks.append((
                "exports/ privacy",
                not leaked_files,
                f"{checked_pub} public file(s) clean" if not leaked_files else f"LEAK in {leaked_files}",
            ))
        except Exception as exc:
            checks.append(("exports/ privacy", False, str(exc)))

    # 7. Cache stats
    c_files = list(args.cache_dir.glob("*.txt")) if args.cache_dir.is_dir() else []
    c_kb = sum(p.stat().st_size for p in c_files) / 1024
    checks.append(("data/cache/", True, f"{len(c_files)} cached page(s), {c_kb:.1f} KB"))

    failed = 0
    for name, ok, detail in checks:
        status = "OK  " if ok else "FAIL"
        if not ok:
            failed += 1
        print(f"[{status}] {name}: {detail}")
    return 1 if failed else 0


def cmd_checkpoint(args: argparse.Namespace) -> int:
    if not args.gedcom.is_file() and (REPO_ROOT / "sample_data" / "family.ged").is_file():
        args.gedcom.parent.mkdir(parents=True, exist_ok=True)
        for sp in (REPO_ROOT / "sample_data").iterdir():
            if sp.is_file() and not (args.gedcom.parent / sp.name).exists():
                shutil.copy2(sp, args.gedcom.parent / sp.name)
    py = sys.executable
    steps = [
        ("validate", [py, str(SCRIPT_DIR / "gedcom_tools.py"), "validate", str(args.gedcom)], (0,)),
        ("export-gedcom7", [py, str(SCRIPT_DIR / "gedcom_fix_provenance.py"), str(args.gedcom), "--export-gedcom7", str(args.gedcom.parent / "family_gedcom7.ged")], (0,)),
        ("gate --all", [py, str(SCRIPT_DIR / "research_engine.py"), "gate", "--all"], (0, 2)),
    ]
    if args.gedcom.resolve() == DEFAULT_GEDCOM.resolve():
        steps.append(("archive-promoted", [py, str(SCRIPT_DIR / "research_engine.py"), "archive-promoted"], (0,)))
    steps.extend([
        ("sync-log", [py, str(SCRIPT_DIR / "research_engine.py"), "sync-log"], (0,)),
        ("redact", [py, str(SCRIPT_DIR / "gedcom_tools.py"), "redact", str(args.gedcom), "exports/family_public.ged"], (0,)),
        ("build_tree", [py, str(SCRIPT_DIR / "build_tree.py")], (0,)),
        ("analyze-reports", [py, str(SCRIPT_DIR / "lineage_analyzer.py"), str(args.gedcom), "--out-dir", "reports"], (0,)),
    ])
    if args.gedcom.resolve() == DEFAULT_GEDCOM.resolve():
        for opt_label, opt_script, opt_args in (
            ("export-notebooklm", SCRIPT_DIR / "export_notebooklm.py", []),
            ("fts-index", SCRIPT_DIR / "lineage_fts_index.py", ["build", "--data-dir", str(args.gedcom.parent)]),
            ("resume-brief", SCRIPT_DIR / "generate_resume_brief.py", []),
        ):
            if opt_script.is_file():
                steps.append((opt_label, [py, str(opt_script), *opt_args], (0,)))
    for label, cmd, ok_codes in steps:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT))
        if r.returncode not in ok_codes:
            print(f"CHECKPOINT FAILED at [{label}] (exit {r.returncode}):\n{r.stdout}\n{r.stderr}", file=sys.stderr)
            return r.returncode
        summary = (r.stdout.strip().splitlines()[0] if r.stdout.strip() else "ok")
        note = " (WARN: blocked candidate(s) in staging)" if (label == "gate --all" and r.returncode == 2) else ""
        print(f"[OK] {label}: {summary}{note}")
    return 0


def cmd_add_lead(args: argparse.Namespace) -> int:
    with _file_lock(args.queue):
        return _cmd_add_lead_locked(args)


def _cmd_add_lead_locked(args: argparse.Namespace) -> int:
    queue = load_queue(args.queue)
    lid = next_seq_id("L", [l.get("id", "") for l in queue["leads"]], width=3)
    entry = {
        "id": lid,
        "tier": args.tier,
        "branch": args.branch,
        "target_ids": [t.strip() for t in (args.targets or "").split(",") if t.strip()],
        "place": args.place or "",
        "surnames": [s.strip() for s in (args.surnames or "").split(",") if s.strip()],
        "repository": args.repo,
        "collection": args.collection,
        "status": "Pending",
        "next_step": args.next_step,
        "updated_at": dt.date.today().isoformat(),
    }
    queue["leads"].append(entry)
    save_queue(args.queue, queue)
    print(f"ADDED LEAD: {lid} [{args.tier} | {args.branch}] {args.repo} — {args.collection}")
    return 0


def cmd_log_scope(args: argparse.Namespace) -> int:
    with _file_lock(args.queue):
        return _cmd_log_scope_locked(args)


def _cmd_log_scope_locked(args: argparse.Namespace) -> int:
    queue = load_queue(args.queue)
    entry = {
        "date": dt.date.today().isoformat(),
        "lead_id": args.lead,
        "repo": args.repo,
        "collection": args.collection,
        "years": args.years,
        "roles": args.roles,
        "query": args.query,
        "hits": args.hits,
        "status": args.status,
    }
    queue["checked_scopes"].append(entry)
    lead = next((l for l in queue["leads"] if l["id"] == args.lead), None)
    if lead:
        lead["status"] = args.status
        lead["updated_at"] = entry["date"]
    if args.blocked_url:
        queue["attention_queue"].append({
            "lead_id": args.lead,
            "url": args.blocked_url,
            "reason": args.blocked_reason or "login/CAPTCHA/geo-blocked",
            "added_at": entry["date"],
        })
    save_queue(args.queue, queue)
    print(f"LOGGED SCOPE: {args.lead} | {args.repo} | {args.status} | hits={args.hits}")
    return 0


def cmd_archive_scopes(args: argparse.Namespace) -> int:
    queue = load_queue(args.queue)
    scopes = list(queue.get("checked_scopes") or [])
    closed = [s for s in scopes if s.get("status") in ("Positive", "Negative")]
    active = [s for s in scopes if s.get("status") not in ("Positive", "Negative")]
    keep_n = max(0, int(args.keep_recent))
    if keep_n > 0:
        to_archive = closed[:-keep_n] if len(closed) > keep_n else []
        kept_closed = closed[-keep_n:]
    else:
        to_archive = closed
        kept_closed = []

    if not to_archive:
        print(f"ARCHIVE SCOPES: nothing to archive (closed={len(closed)}, keep_recent={keep_n}, active={len(active)})")
        return 0

    if args.dry_run:
        print(f"DRY RUN: would archive {len(to_archive)} scope(s) -> {args.archive_path}; keep {len(kept_closed)} closed + {len(active)} active")
        return 0

    archive_path: Path = args.archive_path
    existing_keys: set[tuple[str, str, str, str, str, str]] = set()
    existing_lines: list[str] = []
    if archive_path.is_file():
        for ln in archive_path.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            existing_lines.append(ln)
            try:
                obj = json.loads(ln)
                existing_keys.add((
                    str(obj.get("date", "")),
                    str(obj.get("lead_id", "")),
                    str(obj.get("repo", "")),
                    str(obj.get("collection", "")),
                    str(obj.get("years", "")),
                    str(obj.get("query", "")),
                ))
            except Exception:  # noqa: BLE001
                pass

    added = 0
    for s in to_archive:
        key = (
            str(s.get("date", "")),
            str(s.get("lead_id", "")),
            str(s.get("repo", "")),
            str(s.get("collection", "")),
            str(s.get("years", "")),
            str(s.get("query", "")),
        )
        if key not in existing_keys:
            existing_keys.add(key)
            existing_lines.append(json.dumps(s, ensure_ascii=False))
            added += 1

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_arch = archive_path.parent / f".{archive_path.name}.tmp"
    tmp_arch.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")
    os.replace(tmp_arch, archive_path)

    queue["checked_scopes"] = active + kept_closed
    save_queue(args.queue, queue)
    print(f"ARCHIVED SCOPES: moved {len(to_archive)} ({added} new) -> {archive_path}; remaining={len(queue['checked_scopes'])} ({len(active)} active + {len(kept_closed)} recent closed)")
    return 0


def _load_promoted_archive_ids(archive_path: Path) -> set[str]:
    if not archive_path.is_file():
        return set()
    ids: set[str] = set()
    for ln in archive_path.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            cid = json.loads(ln).get("id")
            if cid:
                ids.add(str(cid))
        except Exception:  # noqa: BLE001
            pass
    return ids


def cmd_archive_promoted(args: argparse.Namespace) -> int:
    cands_path: Path = args.candidates
    archive_path: Path = args.archive_path
    with _file_lock(cands_path):
        cands_data = load_candidates(cands_path)
        all_cands = list(cands_data.get("candidates") or [])
        promoted = [c for c in all_cands if c.get("status") == "promoted"]
        active = [c for c in all_cands if c.get("status") != "promoted"]
        if not promoted:
            print(f"ARCHIVE PROMOTED: nothing to archive (active={len(active)})")
            return 0
        if args.dry_run:
            print(f"DRY RUN: would archive {len(promoted)} promoted candidate(s) -> {archive_path}; keep {len(active)} active")
            return 0
        existing_ids: set[str] = set()
        existing_lines: list[str] = []
        if archive_path.is_file():
            for ln in archive_path.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                existing_lines.append(ln)
                try:
                    cid = json.loads(ln).get("id")
                    if cid:
                        existing_ids.add(str(cid))
                except Exception:  # noqa: BLE001
                    pass
        before_kb = cands_path.stat().st_size / 1024 if cands_path.is_file() else 0.0
        added = 0
        for c in promoted:
            cid = str(c.get("id") or "")
            if cid not in existing_ids:
                existing_ids.add(cid)
                existing_lines.append(json.dumps(c, ensure_ascii=False))
                added += 1
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(archive_path, "\n".join(existing_lines) + "\n")
        cands_data["candidates"] = active
        save_candidates(cands_path, cands_data)
        after_kb = cands_path.stat().st_size / 1024 if cands_path.is_file() else 0.0
        print(f"ARCHIVED PROMOTED: moved {len(promoted)} ({added} new) -> {archive_path}; candidates.json {before_kb:.1f} KB -> {after_kb:.1f} KB; remaining={len(active)}")
    return 0


def cmd_sync_log(args: argparse.Namespace) -> int:
    queue = load_queue(args.queue)
    cands_data = load_candidates(args.candidates)
    open_c = sum(1 for c in cands_data["candidates"] if c.get("status") not in ("promoted", "rejected-match"))
    prom_c = sum(1 for c in cands_data["candidates"] if c.get("status") == "promoted")
    prom_c += len(_load_promoted_archive_ids(args.candidates.parent / "promoted_candidates_archive.jsonl"))
    rej_c = len(cands_data["rejected_matches"])

    lines = [
        "# Research Log",
        "",
        "Auto-synced from `data/frontier_queue.json` and `data/candidates.json` via `scripts/research_engine.py sync-log`.",
        f"Staging summary: **{open_c}** open candidate(s), **{prom_c}** promoted, **{rej_c}** rejected-match.",
        "",
        "## Leads",
        "",
        "| Date | Lead | Tier | Branch | Target | Repository/Portal | Collection/Fond-Opys-Sprava | Result | Next Step |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for l in sorted(queue["leads"], key=lambda x: (TIER_ORDER.get(x.get("tier", "side_enrich"), 9), x["id"])):
        t_str = ", ".join(l.get("target_ids") or [])
        lines.append(
            f"| {l.get('updated_at', '')} | {l['id']} | {l.get('tier', '')} | {l.get('branch', '')} | {t_str} | {l.get('repository', '')} | {l.get('collection', '')} | {l.get('status', 'Pending')} | {l.get('next_step', '')} |"
        )

    if queue["checked_scopes"]:
        lines.extend([
            "",
            "## Checked Scopes",
            "",
            "| Date | Lead | Repository | Collection | Years | Roles | Query | Hits | Status |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for s in queue["checked_scopes"]:
            lines.append(
                f"| {s.get('date', '')} | {s.get('lead_id', '')} | {s.get('repo', '')} | {s.get('collection', '')} | {s.get('years', '')} | {s.get('roles', '')} | `{s.get('query', '')}` | {s.get('hits', 0)} | {s.get('status', '')} |"
            )

    if queue["attention_queue"]:
        lines.extend([
            "",
            "## Attention Queue (Blocked / Gated)",
            "",
            "| Added | Lead | URL | Reason |",
            "|---|---|---|---|",
        ])
        for a in queue["attention_queue"]:
            lines.append(
                f"| {a.get('added_at', '')} | {a.get('lead_id', '')} | {a.get('url', '')} | {a.get('reason', '')} |"
            )

    _atomic_write_text(args.log_md, "\n".join(lines) + "\n")
    print(f"SYNCED: {args.log_md} ({len(queue['leads'])} leads, {len(queue['checked_scopes'])} scopes, {len(queue['attention_queue'])} blocked)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Lossless genealogy research engine & Verification Gate")
    sub = p.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("brief", help="Generate compact Sprint Brief for a lead or target")
    pb.add_argument("--lead", default=None)
    pb.add_argument("--target", default=None)
    pb.add_argument("--max-chars", type=int, default=4500)
    pb.add_argument("--no-scopes", action="store_true", help="Omit checked_scopes footer to minimize tokens")
    pb.add_argument("--gedcom", type=Path, default=READ_DEFAULT_GEDCOM)
    pb.add_argument("--queue", type=Path, default=READ_DEFAULT_QUEUE)
    pb.add_argument("--candidates", type=Path, default=READ_DEFAULT_CANDIDATES)
    pb.add_argument("--evidence", type=Path, default=READ_DEFAULT_EVIDENCE)
    pb.add_argument("--gazetteer", type=Path, default=READ_DEFAULT_GAZETTEER)
    pb.set_defaults(func=cmd_brief)

    pe = sub.add_parser("add-evidence", help="Append verbatim evidence record to evidence.jsonl")
    pe.add_argument("--repo", required=True)
    pe.add_argument("--citation", required=True)
    pe.add_argument("--group", required=True, help="Independence group ID")
    pe.add_argument("--form", choices=["original", "derivative", "authored"], required=True)
    pe.add_argument("--quality", choices=["primary", "secondary"], required=True)
    pe.add_argument("--utility", choices=["direct", "indirect", "negative"], required=True)
    pe.add_argument("--quote", required=True)
    pe.add_argument("--old-date", default="")
    pe.add_argument("--new-date", default="")
    pe.add_argument("--url", default="")
    pe.add_argument("--notes", default="")
    pe.add_argument("--evidence-file", type=Path, default=DEFAULT_EVIDENCE)
    pe.set_defaults(func=cmd_add_evidence)

    ps = sub.add_parser("stage", help="Create or update a staging candidate in candidates.json")
    ps.add_argument("--id", default=None, help="Existing candidate ID to update")
    ps.add_argument("--kind", choices=["new_person", "update_person", "link_family"], required=True)
    ps.add_argument("--branch", choices=["maternal", "paternal", "other"], required=True)
    ps.add_argument("--target", default="")
    p_grp = ps.add_mutually_exclusive_group(required=True)
    p_grp.add_argument("--payload-json", default=None, help="JSON string or @path/to/file.json")
    p_grp.add_argument("--payload-stdin", action="store_true", help="Read JSON payload from UTF-8 stdin")
    ps.add_argument("--evidence", default="", help="Comma-separated E#### IDs")
    ps.add_argument("--notes", default=None)
    ps.add_argument("--gedcom", type=Path, default=DEFAULT_GEDCOM)
    ps.add_argument("--candidates-file", type=Path, default=DEFAULT_CANDIDATES)
    ps.add_argument("--evidence-file", type=Path, default=DEFAULT_EVIDENCE)
    ps.set_defaults(func=cmd_stage)

    pg = sub.add_parser("gate", help="Run Verification Gate on one or all open candidates")
    pg.add_argument("candidate_id", nargs="?", default=None)
    pg.add_argument("--all", action="store_true")
    pg.add_argument("--gedcom", type=Path, default=READ_DEFAULT_GEDCOM)
    pg.add_argument("--candidates-file", type=Path, default=READ_DEFAULT_CANDIDATES)
    pg.add_argument("--evidence-file", type=Path, default=READ_DEFAULT_EVIDENCE)
    pg.set_defaults(func=cmd_gate)

    pr = sub.add_parser("reject", help="Mark candidate as rejected-match")
    pr.add_argument("candidate_id")
    pr.add_argument("--reason", required=True)
    pr.add_argument("--candidates-file", type=Path, default=DEFAULT_CANDIDATES)
    pr.set_defaults(func=cmd_reject)

    pp = sub.add_parser("promote", help="Preview or (--confirm) atomically merge candidate into canonical GEDCOM")
    pp.add_argument("candidate_id")
    pp.add_argument("--confirm", action="store_true")
    pp.add_argument("--force-warn", action="store_true", help="Allow promoting a WARN candidate after explicit audit approval")
    pp.add_argument("--no-rebuild", action="store_true")
    pp.add_argument("--gedcom", type=Path, default=DEFAULT_GEDCOM)
    pp.add_argument("--candidates-file", type=Path, default=DEFAULT_CANDIDATES)
    pp.add_argument("--evidence-file", type=Path, default=DEFAULT_EVIDENCE)
    pp.set_defaults(func=cmd_promote)

    pf = sub.add_parser("filter-html", help="Strip HTML noise and keep matching lines/rows/links")
    pf.add_argument("file", nargs="?", default="-")
    pf.add_argument("--keywords", required=True)
    pf.add_argument("--cache-key", default="")
    pf.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    pf.add_argument("--context-lines", type=int, default=0)
    pf.add_argument("--max-chars", type=int, default=4000)
    pf.add_argument("--no-normalize", action="store_true")
    pf.set_defaults(func=cmd_filter_html)

    pcp = sub.add_parser("cache-put", help="Cache raw HTML/text under data/cache/ for offline re-filtering")
    pcp.add_argument("file", nargs="?", default="")
    pcp.add_argument("--url", required=True)
    pcp.add_argument("--stdin", action="store_true")
    pcp.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    pcp.set_defaults(func=cmd_cache_put)

    psrc = sub.add_parser("sources", help="Query installed genealogy-research catalog + local gazetteer")
    psrc.add_argument("--query", required=True)
    psrc.add_argument("--gazetteer", type=Path, default=READ_DEFAULT_GAZETTEER)
    psrc.set_defaults(func=cmd_sources)

    pma = sub.add_parser("media-audit", help="Generate SHA-256/MD5/dimensions manifest for scans/")
    pma.add_argument("--scans-dir", type=Path, default=DEFAULT_SCANS_DIR)
    pma.add_argument("--out", type=Path, default=DEFAULT_MEDIA_MANIFEST)
    pma.set_defaults(func=cmd_media_audit)

    pdoc = sub.add_parser("doctor", help="Check workspace health (GEDCOM, JSON, opencode.json, MCP, cache)")
    pdoc.add_argument("--gedcom", type=Path, default=READ_DEFAULT_GEDCOM)
    pdoc.add_argument("--evidence", type=Path, default=READ_DEFAULT_EVIDENCE)
    pdoc.add_argument("--candidates", type=Path, default=READ_DEFAULT_CANDIDATES)
    pdoc.add_argument("--queue", type=Path, default=READ_DEFAULT_QUEUE)
    pdoc.add_argument("--opencode-json", type=Path, default=REPO_ROOT / "opencode.json")
    pdoc.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    pdoc.add_argument("--portable", action="store_true", help="Warn instead of fail on foreign-OS absolute paths in opencode.json")
    pdoc.add_argument("--strict-paths", action="store_true", help="Fail on any missing local path in opencode.json")
    pdoc.set_defaults(func=cmd_doctor)

    pck = sub.add_parser("checkpoint", help="Run validate -> gate --all -> sync-log -> redact -> build_tree")
    pck.add_argument("--gedcom", type=Path, default=DEFAULT_GEDCOM)
    pck.set_defaults(func=cmd_checkpoint)

    pal = sub.add_parser("add-lead", help="Add a new research lead L### to frontier_queue.json")
    pal.add_argument("--tier", choices=["direct_discover", "direct_enrich", "side_discover", "side_enrich"], required=True)
    pal.add_argument("--branch", choices=["maternal", "paternal", "other"], required=True)
    pal.add_argument("--targets", default="")
    pal.add_argument("--place", default="")
    pal.add_argument("--surnames", default="")
    pal.add_argument("--repo", required=True)
    pal.add_argument("--collection", required=True)
    pal.add_argument("--next-step", required=True)
    pal.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    pal.set_defaults(func=cmd_add_lead)

    pl = sub.add_parser("log-scope", help="Record checked collection scope in frontier_queue.json")
    pl.add_argument("--lead", required=True)
    pl.add_argument("--repo", required=True)
    pl.add_argument("--collection", required=True)
    pl.add_argument("--years", default="")
    pl.add_argument("--roles", default="")
    pl.add_argument("--query", default="")
    pl.add_argument("--hits", type=int, default=0)
    pl.add_argument("--status", choices=["Pending", "Positive", "Negative", "Unverified-Empty", "Blocked"], required=True)
    pl.add_argument("--blocked-url", default="")
    pl.add_argument("--blocked-reason", default="")
    pl.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    pl.set_defaults(func=cmd_log_scope)

    psl = sub.add_parser("sync-log", help="Sync data/research_log.md from frontier_queue.json")
    psl.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    psl.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    psl.add_argument("--log-md", type=Path, default=DEFAULT_LOG_MD)
    psl.set_defaults(func=cmd_sync_log)

    pas = sub.add_parser("archive-scopes", help="Archive closed Positive/Negative scopes to JSONL to keep frontier_queue compact")
    pas.add_argument("--keep-recent", type=int, default=20, help="Keep N most recent closed scopes in frontier_queue.json")
    pas.add_argument("--archive-path", type=Path, default=REPO_ROOT / "data" / "checked_scopes_archive.jsonl")
    pas.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    pas.add_argument("--dry-run", action="store_true")
    pas.set_defaults(func=cmd_archive_scopes)

    pap = sub.add_parser("archive-promoted", help="Archive promoted candidates to JSONL to keep candidates.json compact")
    pap.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    pap.add_argument("--archive-path", type=Path, default=DEFAULT_PROMOTED_ARCHIVE)
    pap.add_argument("--dry-run", action="store_true")
    pap.set_defaults(func=cmd_archive_promoted)

    return p


def main() -> int:
    configure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())


def validate_dual_date(old_style_iso: str, new_style_iso: str) -> dict:
    """Delegate exact Fliegel-Van Flandern JDN dual-date check to osint_query_expander."""
    import sys as _sys
    from pathlib import Path as _Path
    _here = str(_Path(__file__).resolve().parent)
    if _here not in _sys.path:
        _sys.path.insert(0, _here)
    import osint_query_expander as _oqe
    return _oqe.validate_dual_date(old_style_iso, new_style_iso)
