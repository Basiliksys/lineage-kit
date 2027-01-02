#!/usr/bin/env python3
"""Stdlib-only helper CLI for GEDCOM 5.5.1 validation, privacy redaction, and exact JDN Julian/Gregorian conversion."""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

MONTHS = {
    "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
}
DATE_MODS = ("ABT", "CAL", "EST", "BEF", "AFT")
CALENDAR_ESCAPES = ("@#DJULIAN@", "@#DGREGORIAN@", "@#DHEBREW@", "@#DFRENCH R@", "@#DUNKNOWN@")
POINTER_RE = re.compile(r"^@[A-Za-z0-9_:-]+@$")
LINE_RE = re.compile(r"^(?P<level>\d+)\s+(?:(?P<xref>@[^@\s]+@)\s+)?(?P<tag>[A-Za-z0-9_]+)(?:\s(?P<value>.*))?$")
YEAR_RE = re.compile(r"\b(\d{4})\b")
YEAR_TOKEN_RE = re.compile(r"^\d{3,4}(?:/\d{2,4})?$")
ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

# Subtrees removed from living individuals during redaction
PRIVATE_TAGS = {
    "BIRT", "CHR", "RESI", "ADDR", "NOTE", "OCCU", "EMAIL", "PHON", "WWW",
    "BAPM", "ADOP", "NATU", "EVEN", "MILT", "EDUC", "SOUR", "OBJE", "TITL",
    "REFN", "FACT", "EMIG", "IMMI", "CENS",
}
FAM_PRIVATE_TAGS = {"MARR", "DIV", "ENGA", "NOTE", "SOUR"}


def configure_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr", "stdin"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                if stream_name == "stdin":
                    stream.reconfigure(encoding="utf-8")
                else:
                    stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _split_gedcom_chunks(text: str, max_len: int = 240) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        end = min(pos + max_len, n)
        if end < n:
            # Prefer splitting on a space near the boundary without leaving leading spaces in CONC
            sp = text.rfind(" ", pos + max_len // 2, end)
            if sp > pos:
                end = sp + 1
        chunks.append(text[pos:end])
        pos = end
    return chunks


@dataclass
class Node:
    level: int
    tag: str
    value: str = ""
    xref: str | None = None
    line_no: int = 0
    children: list["Node"] = field(default_factory=list)

    def to_lines(self) -> list[str]:
        parts = [str(self.level)]
        if self.xref:
            parts.append(self.xref)
        parts.append(self.tag)
        out: list[str] = []
        raw_val = self.value
        if raw_val == "":
            out.append(" ".join(parts))
        else:
            lines_split = raw_val.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            first_chunks = _split_gedcom_chunks(lines_split[0], 240)
            first_head = " ".join(parts + ([first_chunks[0]] if first_chunks[0] != "" else []))
            out.append(first_head)
            for chunk in first_chunks[1:]:
                out.append(f"{self.level + 1} CONC {chunk}")
            for extra_line in lines_split[1:]:
                cont_chunks = _split_gedcom_chunks(extra_line, 240)
                if cont_chunks[0] != "":
                    out.append(f"{self.level + 1} CONT {cont_chunks[0]}")
                else:
                    out.append(f"{self.level + 1} CONT")
                for chunk in cont_chunks[1:]:
                    out.append(f"{self.level + 1} CONC {chunk}")
        for child in self.children:
            out.extend(child.to_lines())
        return out


# ---------------------------------------------------------------------------
# Exact Julian Day Number (JDN) calendar math
# Supports Julian leap years 1700-02-29, 1800-02-29, 1900-02-29 without crashing
# ---------------------------------------------------------------------------

def is_julian_leap(year: int) -> bool:
    return year % 4 == 0


def is_gregorian_leap(year: int) -> bool:
    return (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)


def _days_in_month(year: int, month: int, julian: bool) -> int:
    if month in (1, 3, 5, 7, 8, 10, 12):
        return 31
    if month in (4, 6, 9, 11):
        return 30
    if month == 2:
        leap = is_julian_leap(year) if julian else is_gregorian_leap(year)
        return 29 if leap else 28
    raise ValueError(f"Invalid month: {month}")


def parse_iso_ymd(date_str: str, *, julian: bool) -> tuple[int, int, int]:
    m = ISO_RE.match((date_str or "").strip())
    if not m:
        raise ValueError(f"Expected ISO date YYYY-MM-DD, got {date_str!r}")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12):
        raise ValueError(f"Invalid month {mo} in {date_str!r}")
    max_d = _days_in_month(y, mo, julian=julian)
    if not (1 <= d <= max_d):
        cal_name = "Julian" if julian else "Gregorian"
        raise ValueError(f"Invalid {cal_name} day {d} for {y:04d}-{mo:02d}")
    return y, mo, d


def julian_to_jdn(year: int, month: int, day: int) -> int:
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083


def gregorian_to_jdn(year: int, month: int, day: int) -> int:
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045


def jdn_to_gregorian(jdn: int) -> tuple[int, int, int]:
    a = jdn + 32044
    b = (4 * a + 3) // 146097
    c = a - (146097 * b) // 4
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    day = e - (153 * m + 2) // 5 + 1
    month = m + 3 - 12 * (m // 10)
    year = 100 * b + d - 4800 + (m // 10)
    return year, month, day


def jdn_to_julian(jdn: int) -> tuple[int, int, int]:
    b = 0
    c = jdn + 32082
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    day = e - (153 * m + 2) // 5 + 1
    month = m + 3 - 12 * (m // 10)
    year = d - 4800 + (m // 10)
    return year, month, day


def _human_calendar_offset(jy: int, jm: int, jd: int, gy: int, gm: int, gd: int) -> int:
    if (jm, jd) == (2, 29) and not is_gregorian_leap(jy):
        return gregorian_to_jdn(gy, gm, gd) - gregorian_to_jdn(jy, 3, 1) + 1
    return gregorian_to_jdn(gy, gm, gd) - gregorian_to_jdn(jy, jm, jd)


def convert_julian_to_gregorian(iso_str: str) -> tuple[str, int]:
    y, m, d = parse_iso_ymd(iso_str, julian=True)
    jdn = julian_to_jdn(y, m, d)
    gy, gm, gd = jdn_to_gregorian(jdn)
    return f"{gy:04d}-{gm:02d}-{gd:02d}", _human_calendar_offset(y, m, d, gy, gm, gd)


def convert_gregorian_to_julian(iso_str: str) -> tuple[str, int]:
    y, m, d = parse_iso_ymd(iso_str, julian=False)
    jdn = gregorian_to_jdn(y, m, d)
    jy, jm, jd = jdn_to_julian(jdn)
    return f"{jy:04d}-{jm:02d}-{jd:02d}", _human_calendar_offset(jy, jm, jd, y, m, d)


def julian_to_gregorian_offset(year: int, month: int, day: int) -> int:
    # Exact JDN offset (Gregorian - Julian) for any valid Julian date
    jdn = julian_to_jdn(year, month, day)
    gy, gm, gd = jdn_to_gregorian(jdn)
    return _human_calendar_offset(year, month, day, gy, gm, gd)


# ---------------------------------------------------------------------------
# GEDCOM parsing & validation
# ---------------------------------------------------------------------------

def parse_gedcom(path: Path) -> tuple[list[Node], list[str]]:
    errors: list[str] = []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        return [], [f"UTF-8 decode error: {exc}"]

    records: list[Node] = []
    stack: list[Node] = []

    for idx, raw_line in enumerate(re.split(r"\r\n|\r|\n", text), start=1):
        line = raw_line.strip("\r\n")
        if not line.strip():
            continue
        m = LINE_RE.match(line)
        if not m:
            errors.append(f"Line {idx}: malformed GEDCOM line: {line!r}")
            continue
        level = int(m.group("level"))
        xref = m.group("xref")
        tag = m.group("tag")
        value = m.group("value") if m.group("value") is not None else ""
        node = Node(level=level, tag=tag, value=value, xref=xref, line_no=idx)

        if level == 0:
            records.append(node)
            stack = [node]
        else:
            if not stack:
                errors.append(f"Line {idx}: non-zero level {level} before any level-0 record")
                continue
            if level > stack[-1].level + 1:
                errors.append(f"Line {idx}: invalid level jump from {stack[-1].level} to {level}")
                continue
            while stack and stack[-1].level >= level:
                stack.pop()
            if not stack:
                errors.append(f"Line {idx}: orphaned line at level {level}")
                continue
            stack[-1].children.append(node)
            stack.append(node)

    return records, errors


def check_date_syntax(val: str) -> bool:
    s = val.strip().upper()
    if not s:
        return False
    # Strip optional GEDCOM 5.5.1 (@#DJULIAN@) or GEDCOM 7.0 (JULIAN / GREGORIAN / HEBREW / FRENCH_R) calendar prefix
    for esc in (*CALENDAR_ESCAPES, "JULIAN", "GREGORIAN", "HEBREW", "FRENCH_R"):
        if s == esc or s.startswith(esc + " "):
            s = s[len(esc):].strip()
            break
    if s.startswith("(") and s.endswith(")"):
        return True
    if s.startswith("INT "):
        inner = s[4:].strip()
        if "(" in inner and inner.endswith(")"):
            date_part = inner.split("(", 1)[0].strip()
            return check_date_syntax(date_part) if date_part else True
        return check_date_syntax(inner)
    if s.startswith("BET ") and " AND " in s:
        left, right = s[4:].split(" AND ", 1)
        return check_date_syntax(left) and check_date_syntax(right)
    if s.startswith(("FROM ", "TO ")):
        return True
    for mod in DATE_MODS:
        if s.startswith(mod + " "):
            s = s[len(mod) + 1:].strip()
            break
    tokens = s.split()
    if len(tokens) == 1:
        return bool(YEAR_TOKEN_RE.match(tokens[0]))
    if len(tokens) == 2:
        return tokens[0] in MONTHS and bool(YEAR_TOKEN_RE.match(tokens[1]))
    if len(tokens) == 3:
        return bool(re.fullmatch(r"\d{1,2}", tokens[0])) and tokens[1] in MONTHS and bool(YEAR_TOKEN_RE.match(tokens[2]))
    return False


def validate_records(records: list[Node], initial_errors: list[str] | None = None) -> list[str]:
    errors = list(initial_errors or [])
    if not records:
        errors.append("File contains no level-0 GEDCOM records.")
        return errors

    if records[0].tag != "HEAD":
        errors.append(f"First record must be HEAD, found {records[0].tag!r}")
    if records[-1].tag != "TRLR":
        errors.append(f"Last record must be TRLR, found {records[-1].tag!r}")

    head = records[0]
    gedc_nodes = [c for c in head.children if c.tag == "GEDC"]
    vers = [gc.value.strip() for g in gedc_nodes for gc in g.children if gc.tag == "VERS"]
    is_ged7 = any(v.startswith("7.") for v in vers)
    char_vals = [c.value.upper() for c in head.children if c.tag == "CHAR"]
    if is_ged7:
        if char_vals:
            errors.append("GEDCOM 7.0 forbids HEAD.CHAR (always UTF-8).")
    else:
        if "UTF-8" not in char_vals:
            errors.append(f"HEAD should declare CHAR UTF-8 (found {char_vals or 'none'}).")
        if "5.5.1" not in vers:
            errors.append(f"HEAD GEDC.VERS should be 5.5.1 or 7.x (found {vers or 'none'}).")

    by_xref: dict[str, Node] = {}
    for rec in records:
        if rec.xref:
            if rec.xref in by_xref:
                errors.append(f"Duplicate xref {rec.xref} at line {rec.line_no}")
            by_xref[rec.xref] = rec

    indi_famc: dict[str, set[str]] = {}
    indi_fams: dict[str, set[str]] = {}
    fam_spouses: dict[str, set[str]] = {}
    fam_children: dict[str, set[str]] = {}

    def walk_dates(node: Node) -> None:
        if node.tag == "DATE" and node.value and not check_date_syntax(node.value):
            errors.append(f"Line {node.line_no}: suspicious DATE syntax {node.value!r}")
        for ch in node.children:
            walk_dates(ch)

    for rec in records:
        walk_dates(rec)
        if rec.tag == "INDI" and rec.xref:
            indi_famc.setdefault(rec.xref, set())
            indi_fams.setdefault(rec.xref, set())
            for ch in rec.children:
                if ch.tag in ("FAMC", "FAMS"):
                    if not POINTER_RE.match(ch.value):
                        errors.append(f"Line {ch.line_no}: invalid {ch.tag} pointer {ch.value!r}")
                    elif ch.value not in by_xref or by_xref[ch.value].tag != "FAM":
                        errors.append(f"Line {ch.line_no}: {ch.tag} target {ch.value} is not an existing FAM record")
                    else:
                        if ch.tag == "FAMC":
                            indi_famc[rec.xref].add(ch.value)
                        else:
                            indi_fams[rec.xref].add(ch.value)
        elif rec.tag == "FAM" and rec.xref:
            fam_spouses.setdefault(rec.xref, set())
            fam_children.setdefault(rec.xref, set())
            husb_count = 0
            wife_count = 0
            for ch in rec.children:
                if ch.tag in ("HUSB", "WIFE", "CHIL"):
                    if ch.tag == "HUSB":
                        husb_count += 1
                    elif ch.tag == "WIFE":
                        wife_count += 1
                    if not POINTER_RE.match(ch.value):
                        errors.append(f"Line {ch.line_no}: invalid {ch.tag} pointer {ch.value!r}")
                    elif ch.value not in by_xref or by_xref[ch.value].tag != "INDI":
                        errors.append(f"Line {ch.line_no}: {ch.tag} target {ch.value} is not an existing INDI record")
                    else:
                        if ch.tag in ("HUSB", "WIFE"):
                            fam_spouses[rec.xref].add(ch.value)
                        else:
                            fam_children[rec.xref].add(ch.value)
            if husb_count > 1:
                errors.append(f"FAM {rec.xref}: duplicate HUSB tag ({husb_count} found)")
            if wife_count > 1:
                errors.append(f"FAM {rec.xref}: duplicate WIFE tag ({wife_count} found)")

    for indi, fams in indi_famc.items():
        for fam in fams:
            if indi not in fam_children.get(fam, set()):
                errors.append(f"Link mismatch: {indi} has FAMC {fam}, but {fam} lacks CHIL {indi}")
    for indi, fams in indi_fams.items():
        for fam in fams:
            if indi not in fam_spouses.get(fam, set()):
                errors.append(f"Link mismatch: {indi} has FAMS {fam}, but {fam} lacks HUSB/WIFE {indi}")
    for fam, children in fam_children.items():
        for indi in children:
            if fam not in indi_famc.get(indi, set()):
                errors.append(f"Link mismatch: {fam} has CHIL {indi}, but {indi} lacks FAMC {fam}")
    for fam, spouses in fam_spouses.items():
        for indi in spouses:
            if fam not in indi_fams.get(indi, set()):
                errors.append(f"Link mismatch: {fam} has HUSB/WIFE {indi}, but {indi} lacks FAMS {fam}")

    return errors


def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.gedcom)
    if not path.is_file():
        print(f"ERROR: file not found: {path}", file=sys.stderr)
        return 1

    records, parse_errors = parse_gedcom(path)
    errors = validate_records(records, parse_errors)

    n_indi = sum(1 for r in records if r.tag == "INDI")
    n_fam = sum(1 for r in records if r.tag == "FAM")
    if errors:
        print(f"INVALID: {len(errors)} error(s) in {path} ({n_indi} INDI, {n_fam} FAM)")
        for e in errors:
            print(f"  - {e}")
        return 1

    print(f"VALID: {path} ({n_indi} INDI, {n_fam} FAM, GEDCOM 5.5.1, UTF-8, 0 errors)")
    return 0


def extract_birth_year(indi: Node) -> int | None:
    for ch in indi.children:
        if ch.tag == "BIRT":
            for sub in ch.children:
                if sub.tag == "DATE":
                    m = YEAR_RE.search(sub.value)
                    if m:
                        return int(m.group(1))
    return None


def has_privacy_restriction(indi: Node) -> bool:
    return any(ch.tag == "RESN" and "privacy" in ch.value.lower() for ch in indi.children)


def is_living(indi: Node, current_year: int, cutoff_years: int) -> bool:
    if has_privacy_restriction(indi):
        return True
    if any(ch.tag in ("DEAT", "BURI") for ch in indi.children):
        return False
    birth_year = extract_birth_year(indi)
    if birth_year is None:
        return True
    return birth_year > (current_year - cutoff_years)


_UA_CASE_SUFFIX = r"(?:ього|ьому|ієві|ові|еві|єві|ого|ому|ями|ами|ах|ях|ієм|ем|єм|ом|ой|ою|ею|єю|ів|им|ім|ий|ій|ія|ії|иє|іє|ію|ої|у|ю|а|я|і|и|ї|е|є|о|й|ь)?"


def _living_word_regex(word: str) -> str:
    clean = re.sub(r"[^\w'’-]", "", word)
    if not clean:
        return ""
    if len(clean) >= 4:
        stem = clean
        for end in ("ий", "ій", "ая", "яя", "ої", "ій", "а", "я", "о", "й", "ь", "е"):
            if stem.casefold().endswith(end) and len(stem) - len(end) >= 3:
                stem = stem[: -len(end)]
                break
        return re.escape(stem) + _UA_CASE_SUFFIX
    return re.escape(clean)


def _phrase_oblique_regex(phrase: str) -> str | None:
    words = [w for w in phrase.split() if sum(c.isalpha() for c in w) >= 2]
    if not words:
        return None
    parts = [_living_word_regex(w) for w in words]
    parts = [p for p in parts if p]
    if not parts:
        return None
    return r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)"


def collect_living_name_patterns(records: list[Node], living_ids: set[str]) -> re.Pattern[str] | None:
    deceased_blob_parts: list[str] = []
    for rec in records:
        if rec.tag == "INDI" and rec.xref and rec.xref not in living_ids:
            for ch in rec.children:
                if ch.tag == "NAME":
                    nm = " ".join(ch.value.replace("/", " ").split()).casefold()
                    if nm:
                        deceased_blob_parts.append(nm)
    deceased_blob = "\n".join(deceased_blob_parts)

    patterns: list[str] = []
    seen_phrases: set[str] = set()
    for rec in records:
        if rec.tag == "INDI" and rec.xref in living_ids:
            for ch in rec.children:
                if ch.tag == "NAME":
                    full = " ".join(ch.value.replace("/", " ").split())
                    if not full or full.casefold() in deceased_blob:
                        continue
                    alpha_len = sum(c.isalpha() for c in full)
                    if alpha_len >= 4 and full.casefold() not in seen_phrases:
                        seen_phrases.add(full.casefold())
                        rx = _phrase_oblique_regex(full)
                        if rx and not re.search(rx, deceased_blob, re.IGNORECASE):
                            patterns.append(rx)
                    # Also match First + Patronymic or First + Surname 2-word pairs in oblique cases
                    words = [w for w in full.split() if sum(c.isalpha() for c in w) >= 2]
                    if len(words) >= 3:
                        for pair in (f"{words[0]} {words[1]}", f"{words[0]} {words[-1]}"):
                            pk = pair.casefold()
                            if sum(c.isalpha() for c in pair) >= 5 and pk not in deceased_blob and pk not in seen_phrases:
                                seen_phrases.add(pk)
                                rx = _phrase_oblique_regex(pair)
                                if rx and not re.search(rx, deceased_blob, re.IGNORECASE):
                                    patterns.append(rx)
    if not patterns:
        return None
    patterns.sort(key=len, reverse=True)
    return re.compile("|".join(patterns), re.IGNORECASE)


def _scrub_node_notes(node: Node, pattern: re.Pattern[str] | None) -> None:
    if pattern is None:
        return
    if node.tag in ("NOTE", "TEXT", "PAGE", "TITL") and node.value:
        node.value = pattern.sub("[REDACTED]", node.value)
    for ch in node.children:
        _scrub_node_notes(ch, pattern)


def cmd_redact(args: argparse.Namespace) -> int:
    in_path = Path(args.input_ged)
    out_path = Path(args.output_ged)
    if not in_path.is_file():
        print(f"ERROR: input file not found: {in_path}", file=sys.stderr)
        return 1

    records, errors = parse_gedcom(in_path)
    if errors:
        print(f"ERROR: input GEDCOM has {len(errors)} parse error(s); aborting redaction.", file=sys.stderr)
        return 1

    current_year = dt.date.today().year
    living_ids: set[str] = set()
    for rec in records:
        if rec.tag == "INDI" and rec.xref and is_living(rec, current_year, args.cutoff_years):
            living_ids.add(rec.xref)

    name_pattern = collect_living_name_patterns(records, living_ids)
    redacted_count = 0

    for rec in records:
        if rec.tag == "SUBM":
            for ch in rec.children:
                if ch.tag == "NAME":
                    ch.value = "Redacted Submitter"
            continue
        if rec.tag == "INDI":
            if rec.xref in living_ids:
                redacted_count += 1
                new_children: list[Node] = [
                    Node(level=1, tag="NAME", value="Living /PRIVATE/"),
                ]
                for ch in rec.children:
                    if ch.tag in ("NAME", *PRIVATE_TAGS):
                        continue
                    new_children.append(ch)
                rec.children = new_children
            else:
                _scrub_node_notes(rec, name_pattern)
        elif rec.tag == "FAM":
            spouses = [ch.value.strip() for ch in rec.children if ch.tag in ("HUSB", "WIFE")]
            if any(sp in living_ids for sp in spouses):
                rec.children = [ch for ch in rec.children if ch.tag not in FAM_PRIVATE_TAGS]
            else:
                _scrub_node_notes(rec, name_pattern)
        else:
            _scrub_node_notes(rec, name_pattern)

    lines: list[str] = []
    for rec in records:
        lines.extend(rec.to_lines())

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"REDACTED: wrote {out_path} ({redacted_count} living individual(s) redacted, cutoff={args.cutoff_years} yrs)")
    return 0


def cmd_date(args: argparse.Namespace) -> int:
    try:
        if args.to_gregorian:
            dst, offset = convert_julian_to_gregorian(args.date_str)
            print(f"Julian (ст. ст.):    {args.date_str}")
            print(f"Gregorian (н. ст.): {dst} (+{offset} days)")
        else:
            dst, offset = convert_gregorian_to_julian(args.date_str)
            print(f"Gregorian (н. ст.): {args.date_str}")
            print(f"Julian (ст. ст.):    {dst} (-{offset} days)")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="GEDCOM 5.5.1 helper CLI for Ukrainian genealogy workspace")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="Validate a GEDCOM 5.5.1 UTF-8 file")
    p_val.add_argument("gedcom", help="Path to .ged file")
    p_val.set_defaults(func=cmd_validate)

    p_red = sub.add_parser("redact", help="Export a privacy-redacted copy for living individuals")
    p_red.add_argument("input_ged", help="Input .ged file")
    p_red.add_argument("output_ged", help="Output redacted .ged file")
    p_red.add_argument("--cutoff-years", type=int, default=105, help="Age cutoff if DEAT is missing (default: 105)")
    p_red.set_defaults(func=cmd_redact)

    p_date = sub.add_parser("date", help="Convert between Julian (Old Style) and Gregorian (New Style) dates")
    p_date.add_argument("date_str", help="Date in YYYY-MM-DD format")
    grp = p_date.add_mutually_exclusive_group(required=True)
    grp.add_argument("--to-gregorian", action="store_true", help="Convert Julian (ст. ст.) -> Gregorian (н. ст.)")
    grp.add_argument("--to-julian", action="store_true", help="Convert Gregorian (н. ст.) -> Julian (ст. ст.)")
    p_date.set_defaults(func=cmd_date)

    return p


def main() -> int:
    configure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
