#!/usr/bin/env python3
"""Deterministic, zero-loss GEDCOM 5.5.1 normalizer, GEDCOM 7.0.18 exporter & privacy linter.

Zero guesswork policy:
  - Canonical `family.ged` stays on GEDCOM 5.5.1 (UTF-8, <=255 chars via lossless CONC).
  - Default mode is --dry-run (never modifies family.ged unless --apply is passed).
  - Sprint 3 additions:
    * `--export-gedcom7 <out.ged>`: deterministic GEDCOM 7.0.18 exporter (UTF-8 BOM,
      unfolds CONC, strips HEAD.CHAR & HEAD.GEDC.FORM, converts @#DJULIAN@ -> JULIAN).
    * `--lint-privacy`: living-person privacy linter enforcing 110-year birth cutoff
      without DEAT, Ukraine 75-year DRACS cutoff, and inflected Cyrillic stem leak scan
      across NOTE/DATA/TEXT/PAGE.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
from datetime import date, timedelta
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_GEDCOM_LINE = 255
SAFE_LINE_TARGET = 240  # Leaves headroom below 255 for CRLF/parser quirks
LIVING_CUTOFF_YEARS = 110
DRACS_CUTOFF_YEARS = 75

GED_LINE_RE = re.compile(r"^(\d+)\s+(?:(@[^@]+@)\s+)?([A-Z0-9_]+)(?:\s(.*))?$")
RNOKPP_WEIGHTS = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
RE_TEN_DIGITS = re.compile(r"(?<!\d)(\d{10})(?!\d)")


def _is_valid_rnokpp(code: str, max_date: date = date(2026, 12, 29)) -> bool:
    if len(code) != 10 or not code.isdigit() or len(set(code)) == 1:
        return False
    nums = [int(c) for c in code]
    if ((sum(d * w for d, w in zip(nums[:9], RNOKPP_WEIGHTS)) % 11) % 10) != nums[9]:
        return False
    days = int(code[:5])
    if days <= 0 or days > 50000:
        return False
    bdate = date(1899, 12, 31) + timedelta(days=days)
    return date(1900, 1, 1) <= bdate <= max_date


def wrap_gedcom_line(line: str, max_len: int = SAFE_LINE_TARGET) -> list[str]:
    """Losslessly wrap a single GEDCOM line exceeding max_len using CONC sub-tags."""
    if len(line) <= MAX_GEDCOM_LINE:
        return [line]
    m = GED_LINE_RE.match(line)
    if not m or m.group(4) is None:
        return [line]
    level = int(m.group(1))
    xref = f"{m.group(2)} " if m.group(2) else ""
    tag = m.group(3)
    value = m.group(4)

    first_prefix = f"{level} {xref}{tag} "
    conc_prefix = f"{level + 1} CONC "

    out: list[str] = []
    first_budget = max(20, max_len - len(first_prefix))
    conc_budget = max(20, max_len - len(conc_prefix))

    pos = 0
    is_first = True
    while pos < len(value):
        budget = first_budget if is_first else conc_budget
        prefix = first_prefix if is_first else conc_prefix
        remaining = value[pos:]
        if len(remaining) <= budget:
            out.append(prefix + remaining)
            break
        cut = budget
        space_idx = remaining.rfind(" ", 1, budget)
        if space_idx > budget // 2:
            cut = space_idx
        out.append(prefix + remaining[:cut])
        pos += cut
        is_first = False

    return out


def reconstruct_from_conc(lines: list[str]) -> str:
    """Reconstruct original payload from a wrapped [main, CONC...] sequence."""
    m0 = GED_LINE_RE.match(lines[0])
    assert m0 is not None
    level = int(m0.group(1))
    xref = f"{m0.group(2)} " if m0.group(2) else ""
    tag = m0.group(3)
    payload = m0.group(4) or ""
    for sub in lines[1:]:
        ms = GED_LINE_RE.match(sub)
        assert ms is not None and int(ms.group(1)) == level + 1 and ms.group(3) == "CONC"
        payload += ms.group(4) or ""
    return f"{level} {xref}{tag} {payload}"


def normalize_gedcom_text(ged_text: str) -> tuple[str, dict[str, Any]]:
    """Wrap all lines >255 chars and verify 100% lossless text reconstruction."""
    orig_lines = ged_text.splitlines()
    new_lines: list[str] = []
    wrapped_records: list[dict[str, Any]] = []

    for idx, line in enumerate(orig_lines, start=1):
        if len(line) > MAX_GEDCOM_LINE:
            chunks = wrap_gedcom_line(line)
            rebuilt = reconstruct_from_conc(chunks)
            if rebuilt != line:
                raise RuntimeError(f"Lossless round-trip check failed on line {idx}!")
            if any(len(c) > MAX_GEDCOM_LINE for c in chunks):
                raise RuntimeError(f"Wrapped chunk still exceeds {MAX_GEDCOM_LINE} chars on line {idx}!")
            wrapped_records.append({"line_no": idx, "orig_len": len(line), "chunks": len(chunks)})
            new_lines.extend(chunks)
        else:
            new_lines.append(line)

    trailing_nl = "\n" if ged_text.endswith("\n") else ""
    fixed_text = "\n".join(new_lines) + trailing_nl

    pre_1918_dates_without_julian = 0
    for ln in orig_lines:
        if ln.startswith("2 DATE ") and "@#DJULIAN@" not in ln:
            ym = re.search(r"\b(17\d{2}|18\d{2}|190\d|191[0-8])\b", ln)
            if ym:
                pre_1918_dates_without_julian += 1

    report = {
        "orig_line_count": len(orig_lines),
        "new_line_count": len(new_lines),
        "lines_wrapped": len(wrapped_records),
        "remaining_lines_over_255": sum(1 for l in new_lines if len(l) > MAX_GEDCOM_LINE),
        "lossless_verified": True,
        "pre_1918_dates_without_julian_escape": pre_1918_dates_without_julian,
        "wrapped_details": wrapped_records,
    }
    return fixed_text, report


_RE_DUAL_YEAR = re.compile(r"\b(\d{1,2}\s+[A-Z]{3}\s+)?(\d{4})/(\d{1,4})\b")
_RE_YEAR_ONLY = re.compile(r"\b(\d{4})\b")


def _convert_gedcom7_date(val: str) -> tuple[str, str | None]:
    """Convert GEDCOM 5.5.1 DATE value to strict GEDCOM 7.0.18 grammar."""
    raw = val.strip()
    phrase: str | None = None

    dm = _RE_DUAL_YEAR.search(raw)
    if dm:
        phrase = raw
        raw = _RE_DUAL_YEAR.sub(lambda m: f"{m.group(1) or ''}{m.group(2)}", raw)

    cal_map = {
        "@#DJULIAN@": "JULIAN",
        "@#DGREGORIAN@": "GREGORIAN",
        "@#DHEBREW@": "HEBREW",
        "@#DFRENCH R@": "FRENCH_R",
        "@#DROMAN@": "_ROMAN",
        "@#DUNKNOWN@": "_UNKNOWN",
    }
    leading_cal = ""
    for esc, cal in cal_map.items():
        if raw.startswith(esc):
            leading_cal = cal
            raw = raw[len(esc):].strip()
            break
    for esc, cal in cal_map.items():
        raw = raw.replace(esc, cal)

    def _with_cal(part: str, cal: str) -> str:
        p = part.strip()
        if not cal:
            return p
        if any(p.startswith(c + " ") for c in cal_map.values()):
            return p
        return f"{cal} {p}"

    m_bet = re.match(r"^BET\s+(.+?)\s+AND\s+(.+)$", raw, re.I)
    if m_bet:
        d1, d2 = m_bet.group(1).strip(), m_bet.group(2).strip()
        y1 = _RE_YEAR_ONLY.search(d1)
        y2 = _RE_YEAR_ONLY.search(d2)
        if y1 and y2 and int(y1.group(1)) > int(y2.group(1)):
            d1, d2 = d2, d1
        return f"BET {_with_cal(d1, leading_cal)} AND {_with_cal(d2, leading_cal)}", phrase

    m_ft = re.match(r"^FROM\s+(.+?)\s+TO\s+(.+)$", raw, re.I)
    if m_ft:
        return f"FROM {_with_cal(m_ft.group(1), leading_cal)} TO {_with_cal(m_ft.group(2), leading_cal)}", phrase

    m_mod = re.match(r"^(ABT|CAL|EST|BEF|AFT|FROM|TO)\s+(.+)$", raw, re.I)
    if m_mod:
        return f"{m_mod.group(1).upper()} {_with_cal(m_mod.group(2), leading_cal)}", phrase

    if leading_cal:
        return _with_cal(raw, leading_cal), phrase
    return raw, phrase


_EXT_MIME_FALLBACK = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".pdf": "application/pdf",
    ".svg": "image/svg+xml",
}


def _guess_gedcom7_mime(file_path: str, raw_form: str = "") -> str:
    rf = (raw_form or "").strip().lower()
    if "/" in rf:
        return rf
    if rf in ("jpg", "jpeg"):
        return "image/jpeg"
    if rf in ("png", "webp", "gif", "bmp"):
        return f"image/{rf}"
    if rf in ("tif", "tiff"):
        return "image/tiff"
    if rf == "pdf":
        return "application/pdf"
    ext = Path(file_path.strip()).suffix.lower()
    if ext in _EXT_MIME_FALLBACK:
        return _EXT_MIME_FALLBACK[ext]
    guessed = mimetypes.guess_type(file_path)[0]
    return guessed or "application/octet-stream"


def _lift_inline_obje_for_gedcom7(lines: list[str]) -> list[str]:
    """GEDCOM 7.0 forbids inline substructures `n OBJE` without a pointer; lift them to `0 @O#@ OBJE` with `2 FORM media/type`."""
    used_xrefs = {
        m.group(2)
        for ln in lines
        if (m := GED_LINE_RE.match(ln)) and m.group(2)
    }
    next_idx = 1

    def _alloc_obje_xref() -> str:
        nonlocal next_idx
        while f"@O{next_idx}@" in used_xrefs:
            next_idx += 1
        x = f"@O{next_idx}@"
        used_xrefs.add(x)
        next_idx += 1
        return x

    out: list[str] = []
    obje_records: list[str] = []
    i = 0
    while i < len(lines):
        m = GED_LINE_RE.match(lines[i])
        if (
            m
            and int(m.group(1)) >= 1
            and m.group(3) == "OBJE"
            and not (m.group(4) and re.fullmatch(r"@[^@]+@", m.group(4).strip()))
        ):
            base_lvl = int(m.group(1))
            oxref = _alloc_obje_xref()
            out.append(f"{base_lvl} OBJE {oxref}")
            rec_lines = [f"0 {oxref} OBJE"]
            i += 1
            sub_items: list[tuple[int, str, str | None]] = []
            while i < len(lines):
                ms = GED_LINE_RE.match(lines[i])
                if not ms or int(ms.group(1)) <= base_lvl:
                    break
                sub_items.append((int(ms.group(1)) - base_lvl, ms.group(3), ms.group(4)))
                i += 1
            # Normalize FILE + FORM under 0 @O#@ OBJE (GEDCOM 7.0 requires 2 FORM <IANA media type> under 1 FILE)
            j = 0
            while j < len(sub_items):
                rlvl, rtag, rval = sub_items[j]
                if rlvl == 1 and rtag == "FILE":
                    fpath = (rval or "").strip()
                    rec_lines.append(f"1 FILE {fpath}" if fpath else "1 FILE")
                    k = j + 1
                    seen_form = False
                    sibling_form = ""
                    file_children: list[str] = []
                    while k < len(sub_items) and sub_items[k][0] > 1:
                        clvl, ctag, cval = sub_items[k]
                        if clvl == 2 and ctag == "FORM":
                            seen_form = True
                            mime = _guess_gedcom7_mime(fpath, cval or "")
                            file_children.append(f"2 FORM {mime}")
                        else:
                            file_children.append(f"{clvl} {ctag} {cval}" if cval is not None else f"{clvl} {ctag}")
                        k += 1
                    if not seen_form:
                        for slvl, stag, sval in sub_items:
                            if slvl == 1 and stag == "FORM" and sval:
                                sibling_form = sval
                                break
                        file_children.insert(0, f"2 FORM {_guess_gedcom7_mime(fpath, sibling_form)}")
                    rec_lines.extend(file_children)
                    j = k
                    continue
                if rlvl == 1 and rtag == "FORM":
                    j += 1
                    continue
                rec_lines.append(f"{rlvl} {rtag} {rval}" if rval is not None else f"{rlvl} {rtag}")
                j += 1
            obje_records.extend(rec_lines)
            continue
        if m and int(m.group(1)) == 0 and m.group(3) == "TRLR":
            out.extend(obje_records)
            obje_records = []
        out.append(lines[i])
        i += 1
    if obje_records:
        out.extend(obje_records)
    return out


def export_gedcom7_text(ged_text: str) -> str:
    """Deterministic GEDCOM 5.5.1 -> GEDCOM 7.0.18 converter."""
    raw_lines = re.split(r"\r\n|\r|\n", ged_text.lstrip("\ufeff"))
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    unfolded: list[str] = []
    for ln in raw_lines:
        m = GED_LINE_RE.match(ln)
        if m and m.group(3) == "CONC" and unfolded:
            unfolded[-1] = unfolded[-1] + (m.group(4) or "")
        else:
            unfolded.append(ln)

    out: list[str] = []
    in_head = False
    in_gedc = False
    skip_subn_level: int | None = None

    for ln in unfolded:
        m = GED_LINE_RE.match(ln)
        if not m:
            out.append(ln)
            continue
        level = int(m.group(1))
        xref = m.group(2)
        tag = m.group(3)
        val = m.group(4)

        if skip_subn_level is not None:
            if level > skip_subn_level:
                continue
            skip_subn_level = None

        if level == 0:
            if tag == "SUBN":
                skip_subn_level = 0
                continue
            in_head = tag == "HEAD"
            in_gedc = False
            if tag == "NOTE" and xref:
                tag = "SNOTE"
        elif in_head and level == 1:
            in_gedc = tag == "GEDC"
            if tag in ("CHAR", "FILE", "SUBN"):
                continue
        elif in_head and in_gedc and level == 2:
            if tag == "VERS":
                out.append("2 VERS 7.0.18")
                continue
            if tag == "FORM":
                continue

        if tag == "MILT":
            xref_s = f"{xref} " if xref else ""
            out.append(f"{level} {xref_s}EVEN {val}" if val else f"{level} {xref_s}EVEN")
            out.append(f"{level + 1} TYPE Military service")
            continue

        if tag == "NOTE" and val and re.fullmatch(r"@[^@]+@", val.strip()):
            tag = "SNOTE"

        if tag == "SEX" and val:
            s_up = val.strip().upper()
            val = s_up[0] if s_up[:1] in ("M", "F", "X") else "U"

        if tag in ("RESN", "PEDI", "STAT") and val:
            val = val.strip().upper()

        if tag == "CONT" and (val is None or val == ""):
            out.append(f"{level} CONT")
            continue

        extra_phrase: str | None = None
        if val is not None:
            is_pointer = bool(re.fullmatch(r"@[^@]+@", val.strip()))
            if tag == "DATE":
                val, extra_phrase = _convert_gedcom7_date(val)
            elif not is_pointer:
                val = val.replace("@@", "@")
                if val.startswith("@"):
                    val = "@" + val
            xref_s = f"{xref} " if xref else ""
            out.append(f"{level} {xref_s}{tag} {val}")
            if extra_phrase is not None:
                out.append(f"{level + 1} PHRASE {extra_phrase}")
        else:
            xref_s = f"{xref} " if xref else ""
            out.append(f"{level} {xref_s}{tag}")

    out = _lift_inline_obje_for_gedcom7(out)
    return "\n".join(out) + "\n"


_UA_DIMINUTIVES: dict[str, tuple[str, ...]] = {
    "олександр": ("сашко", "саша", "лесь", "олекса"),
    "іван": ("іванко", "ваня", "івась"),
    "марія": ("марійка", "маруся", "маша"),
    "катерина": ("катя", "катруся"),
    "володимир": ("володя", "вова"),
    "наталія": ("наталя", "наталка", "наташа"),
    "тетяна": ("таня", "танюша"),
    "юрій": ("юра", "юрчик"),
    "ганна": ("анна", "галя", "ганнуся"),
    "ольга": ("ользі", "ольгу", "ольгою"),
    "параска": ("парасці", "парасю"),
    "петро": ("петру", "петрові", "петра"),
    "дмитро": ("дмитру", "дмитром"),
    "олена": ("оленка",),
    "микола": ("коля", "миколка"),
}


def _norm_ua_text(text: str) -> str:
    return re.sub(r"[’ʼ']", "", (text or "").casefold())


def _cyrillic_stem(word: str) -> str:
    w = re.sub(r"[^А-Яа-яЁёІіЇїЄєҐґ]", "", _norm_ua_text(word))
    if len(w) <= 4:
        return w
    return w[: max(4, len(w) - 2)]


def _given_variants(given: str) -> set[str]:
    base = re.sub(r"[^А-Яа-яЁёІіЇїЄєҐґ]", "", _norm_ua_text(given))
    if not base:
        return set()
    variants = {_cyrillic_stem(base), base}
    if len(base) >= 4 and base.endswith(("га", "ка", "ха")):
        alt = {"г": "з", "к": "ц", "х": "с"}[base[-2]]
        variants.add(base[:-2] + alt)
    for canon, dims in _UA_DIMINUTIVES.items():
        if base == canon or base in dims:
            variants.add(_cyrillic_stem(canon))
            variants.update(dims)
    return {v for v in variants if len(v) >= 4}


def lint_gedcom_privacy(ged_text: str, current_year: int = 2026) -> dict[str, Any]:
    """Audit a GEDCOM file for living persons (110-yr), DRACS 75-yr events (incl. FAM.MARR/DIV),
    standalone contact tags (PHON/EMAIL/FAX/WWW/ADDR), RNOKPP, and Ukrainian diminutive/stem leaks."""
    text = ged_text.lstrip("\ufeff")
    living_indis: list[dict[str, Any]] = []
    living_xrefs: set[str] = set()
    dracs_protected_events: list[dict[str, Any]] = []
    contact_leaks: list[dict[str, Any]] = []
    rnokpp_leaks: list[dict[str, Any]] = []
    stem_leaks: list[dict[str, Any]] = []

    indi_blocks = re.findall(r"(^0 (@I\d+@) INDI\b.*?)(?=^0 |\Z)", text, re.M | re.S)
    living_patterns: list[tuple[str, str, set[str], str]] = []

    for blk, xref in indi_blocks:
        has_deat = bool(re.search(r"^1 (DEAT|BURI)\b", blk, re.M))
        name_m = re.search(r"^1 NAME (.+)$", blk, re.M)
        full_name = name_m.group(1).strip() if name_m else ""
        birt_m = re.search(r"^1 BIRT\b(.*?)(?=^1 |\Z)", blk, re.M | re.S)
        birt_year = None
        if birt_m:
            ym = re.search(r"^2 DATE .*?\b(1[6-9]\d{2}|20\d{2})\b", birt_m.group(1), re.M)
            if ym:
                birt_year = int(ym.group(1))
                if (current_year - birt_year) < DRACS_CUTOFF_YEARS:
                    dracs_protected_events.append({"xref": xref, "event": "BIRT", "year": birt_year})

        is_living = False
        reason = ""
        if not has_deat:
            if birt_year is None:
                is_living = True
                reason = "no_DEAT_and_unknown_birth_year"
            elif (current_year - birt_year) < LIVING_CUTOFF_YEARS:
                is_living = True
                reason = f"born_{birt_year}_within_{LIVING_CUTOFF_YEARS}yr_cutoff"

        if is_living:
            living_xrefs.add(xref)
            living_indis.append({"xref": xref, "name": full_name, "birth_year": birt_year, "reason": reason})
            for cm in re.finditer(r"^[1-4] (ADDR|PHON|EMAIL|FAX|WWW)\b(.*)$", blk, re.M):
                contact_leaks.append({"xref": xref, "tag": cm.group(1)})
            surn_m = re.search(r"/([^/]+)/", full_name)
            surn = surn_m.group(1).strip() if surn_m else ""
            giv = full_name.split("/")[0].strip().split()[0] if full_name.split("/")[0].strip() else ""
            g_vars = _given_variants(giv)
            s_stem = _cyrillic_stem(surn)
            if g_vars or len(s_stem) >= 4:
                living_patterns.append((xref, full_name, g_vars, s_stem))

    fam_blocks = re.findall(r"(^0 (@F\d+@) FAM\b.*?)(?=^0 |\Z)", text, re.M | re.S)
    for fblk, fxref in fam_blocks:
        husb_m = re.search(r"^1 HUSB (@I\d+@)", fblk, re.M)
        wife_m = re.search(r"^1 WIFE (@I\d+@)", fblk, re.M)
        spouses = [x.group(1) for x in (husb_m, wife_m) if x]
        any_living = (not spouses) or any(sp in living_xrefs for sp in spouses)
        for ev_tag in ("MARR", "DIV"):
            ev_m = re.search(rf"^1 {ev_tag}\b(.*?)(?=^1 |\Z)", fblk, re.M | re.S)
            if ev_m:
                ym = re.search(r"^2 DATE .*?\b(1[6-9]\d{2}|20\d{2})\b", ev_m.group(1), re.M)
                if ym:
                    yr = int(ym.group(1))
                    if (current_year - yr) < DRACS_CUTOFF_YEARS and any_living:
                        dracs_protected_events.append({"xref": fxref, "event": ev_tag, "year": yr})
        if any_living:
            for cm in re.finditer(r"^[1-4] (ADDR|PHON|EMAIL|FAX|WWW)\b(.*)$", fblk, re.M):
                contact_leaks.append({"xref": fxref, "tag": cm.group(1)})

    distinctive_dims = {"ользі", "ольгу", "ольгою", "сашко", "маруся", "катруся", "парасці"}
    for line_no, ln in enumerate(text.splitlines(), 1):
        m = GED_LINE_RE.match(ln)
        if not m or m.group(3) not in ("NOTE", "SNOTE", "TEXT", "PAGE", "CONC", "CONT", "TITL"):
            continue
        payload = m.group(4) or ""
        for dig in RE_TEN_DIGITS.findall(payload):
            if _is_valid_rnokpp(dig):
                rnokpp_leaks.append({"line_no": line_no, "tag": m.group(3)})
        low_p = _norm_ua_text(payload)
        for xref, full_name, g_vars, s_stem in living_patterns:
            has_g = any(gv in low_p for gv in g_vars)
            has_s = bool(len(s_stem) >= 4 and s_stem in low_p)
            has_dim = any(gv in distinctive_dims and gv in low_p for gv in g_vars)
            if (has_g and has_s) or has_dim:
                stem_leaks.append({"line_no": line_no, "tag": m.group(3), "living_xref": xref})

    return {
        "current_year": current_year,
        "living_cutoff_years": LIVING_CUTOFF_YEARS,
        "dracs_cutoff_years": DRACS_CUTOFF_YEARS,
        "living_count": len(living_indis),
        "living_individuals": living_indis,
        "dracs_protected_events": dracs_protected_events,
        "contact_leaks": contact_leaks,
        "rnokpp_leaks": rnokpp_leaks,
        "note_stem_leaks": stem_leaks,
        "public_export_safe": (
            len(living_indis) == 0
            and len(dracs_protected_events) == 0
            and len(contact_leaks) == 0
            and len(rnokpp_leaks) == 0
            and len(stem_leaks) == 0
        ),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("gedcom_path", type=Path, help="Path to family.ged")
    p.add_argument("--apply", action="store_true", help="Write normalized GEDCOM 5.5.1 in place (creates .bak backup first).")
    p.add_argument("--output", type=Path, default=None, help="Optional alternate output path for GEDCOM 5.5.1.")
    p.add_argument("--export-gedcom7", type=Path, default=None, help="Export deterministic GEDCOM 7.0.18 (UTF-8 BOM, no CONC).")
    p.add_argument("--lint-privacy", action="store_true", help="Run living-person (110-yr / 75-yr DRACS / stem leak) privacy audit.")
    p.add_argument("--current-year", type=int, default=2026)
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    if not args.gedcom_path.is_file():
        print(f"ERROR: file not found: {args.gedcom_path}", file=sys.stderr)
        return 2

    raw = args.gedcom_path.read_text(encoding="utf-8")

    if args.lint_privacy:
        lint_rep = lint_gedcom_privacy(raw, current_year=args.current_year)
        print(json.dumps(lint_rep, ensure_ascii=False, indent=2))
        return 0

    if args.export_gedcom7:
        g7 = export_gedcom7_text(raw)
        args.export_gedcom7.parent.mkdir(parents=True, exist_ok=True)
        # GEDCOM 7.0.18 recommends UTF-8 with BOM (utf-8-sig)
        args.export_gedcom7.write_text(g7, encoding="utf-8-sig", newline="\n")
        rep = {"exported_gedcom7": str(args.export_gedcom7), "version": "7.0.18", "lines": len(g7.splitlines())}
        print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else f"Exported GEDCOM 7.0.18 -> {args.export_gedcom7}")
        return 0

    fixed, report = normalize_gedcom_text(raw)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(fixed, encoding="utf-8", newline="\n")
        report["written_to"] = str(args.output)
    elif args.apply:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak = args.gedcom_path.with_suffix(f".ged.{ts}.bak")
        shutil.copy2(args.gedcom_path, bak)
        args.gedcom_path.write_text(fixed, encoding="utf-8", newline="\n")
        report["backup_path"] = str(bak)
        report["written_to"] = str(args.gedcom_path)
    else:
        report["mode"] = "dry_run"

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"Wrapped {report['lines_wrapped']} lines (>255 chars) -> remaining={report['remaining_lines_over_255']} "
            f"(lossless={report['lossless_verified']}). Pre-1918 dates without @#DJULIAN@: {report['pre_1918_dates_without_julian_escape']}."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
