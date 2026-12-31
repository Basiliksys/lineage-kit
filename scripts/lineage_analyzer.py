#!/usr/bin/env python3
"""
lineage_analyzer.py — Zero-dependency GEDCOM Integrity Auditor, GPS Completeness
Scorer, Podillia Brick-Wall Prioritizer & Ukrainian Kinship Graph Engine.

Supports GEDCOM 5.5.1 and 7.0 (UTF-8), outputs JSON, Markdown, and standalone
offline HTML reports with zero external dependencies.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import math
import os
import re
import sys
import tempfile
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants & Archival Knowledge Base (Podillia / Kyiv / Przemyśl)
# ---------------------------------------------------------------------------

CURRENT_YEAR = datetime.now().year

MONTH_MAP = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}

# Verified historical settlements & archival availability factors
ARCHIVE_PLACE_RULES: list[tuple[re.Pattern[str], dict[str, Any]]] = [
    (
        re.compile(r"(полтав|миргород|лубн|пирятин|кременчук|лохвиц|гадяч)", re.I),
        {
            "place_id": "poltava_region",
            "canonical": "Полтавська губ. / Полтавська обл.",
            "availability": 0.88,
            "repos": [
                "ДАПО Ф.706 / Ф.801 (метричні книги та сповідні розписи Полтавської духовн. консисторії)",
                "ЦДІАК Ф.127 / Ф.51 (документи Гетьманщини та козацьких полків)",
            ],
        },
    ),
    (
        re.compile(r"(кан[іи]в|б[іи]л\w*\s+церкв|черкас|чигирин|уман|переяслав|ки[їи]в)", re.I),
        {
            "place_id": "kyiv_region",
            "canonical": "Київська губ. / Київщина та Черкащина",
            "availability": 0.92,
            "repos": [
                "ЦДІАК Ф.127 (Київська духовна консисторія, FamilySearch / e-ресурс ЦДІАК)",
                "ДАКО / ДАЧкО / Державний архів м. Києва",
            ],
        },
    ),
    (
        re.compile(r"(брацлав|тульчин|ямп[іи]л|кам['’ʼ]?янец|проскур[іи]в|хмельниц|в[іи]нниц|под[іи]л)", re.I),
        {
            "place_id": "podillia_general",
            "canonical": "Подільська губ. / Вінницька та Хмельницька обл.",
            "availability": 0.85,
            "repos": [
                "ДАВіО Ф.904 (метричні книги Подільської губ., ARCHIUM / FamilySearch)",
                "ДАХмО Ф.315 (Подільська духовна консисторія, Вікіджерела / FamilySearch)",
                "ЦДІАК Ф.224 (метричні книги та сповідні розписи Правобережжя)",
            ],
        },
    ),
    (
        re.compile(r"(волин|житомир|луцьк|р[іи]вн|кременец|острог|ковел)", re.I),
        {
            "place_id": "volhynia_region",
            "canonical": "Волинська губ. / Волинь",
            "availability": 0.82,
            "repos": [
                "ДАЖО Ф.1 (Волинська духовна консисторія)",
                "ДАРО / ДАВО / ДАТО (метричні книги парафій Волині)",
            ],
        },
    ),
    (
        re.compile(r"(перемишл|przemy[sś]l|галич|льв[іи]в|терноп|стан[іи]слав|франк[іи]в)", re.I),
        {
            "place_id": "galicia_przemysl",
            "canonical": "Галичина / Прикордоння",
            "availability": 0.86,
            "repos": [
                "ЦДІАЛ Ф.201 (Греко-католицька митрополича консисторія, м. Львів)",
                "Archiwum Państwowe w Przemyślu / AGAD (Szukaj w Archiwach)",
            ],
        },
    ),
    (
        re.compile(r"(черн[іи]г[іи]в|н[іи]жин|батурин|козелец|новгород-с[іи]вер)", re.I),
        {
            "place_id": "chernihiv_region",
            "canonical": "Чернігівська губ. / Чернігівщина",
            "availability": 0.85,
            "repos": [
                "ДАЧО Ф.679 (Чернігівська духовна консисторія, e-архів ДАЧО)",
                "ЦДІАК (ревізькі та полкові книги Лівобережжя)",
            ],
        },
    ),
    (
        re.compile(r"(харк[іи]в|сум|охтирк|[іи]зюм|слобож)", re.I),
        {
            "place_id": "slobozhanshchyna_region",
            "canonical": "Харківська губ. / Слобожанщина",
            "availability": 0.84,
            "repos": [
                "ДАХО Ф.40 (Харківська духовна консисторія)",
                "ДАСО (метричні книги Сумщини та Охтирського полку)",
            ],
        },
    ),
    (
        re.compile(r"(одес|херсон|микола[їи]в|катеринослав|дн[іи]пр|запор[іи]ж)", re.I),
        {
            "place_id": "south_region",
            "canonical": "Південні губернії / Причорноморʼя та Придніпровʼя",
            "availability": 0.80,
            "repos": [
                "ДАОО Ф.37 / ДАХО / ДАДО / ДАМО (метричні книги Херсонської та Катеринославської єпархій)",
            ],
        },
    ),
]


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------

@dataclass
class ParsedDate:
    raw: str = ""
    year: int | None = None
    month: int | None = None
    day: int | None = None
    approx: bool = False
    has_dual_marker: bool = False

    def ordinal_days(self) -> float | None:
        if self.year is None:
            return None
        m = self.month or 6
        d = self.day or 15
        return self.year * 365.2425 + (m - 1) * 30.437 + d


@dataclass
class Person:
    xref: str
    name: str = ""
    sex: str = "U"
    birt_date: ParsedDate = field(default_factory=ParsedDate)
    birt_plac: str = ""
    deat_date: ParsedDate = field(default_factory=ParsedDate)
    deat_plac: str = ""
    is_dead_tag: bool = False
    famc: list[str] = field(default_factory=list)
    fams: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    source_quay: int = 0
    notes: list[str] = field(default_factory=list)
    occu: list[str] = field(default_factory=list)
    has_resn_privacy: bool = False
    non_bio_famc: set[str] = field(default_factory=set)
    duplicate_xrefs: list[str] = field(default_factory=list)

    @property
    def is_living(self) -> bool:
        if self.has_resn_privacy:
            return True
        if self.is_dead_tag or self.deat_date.raw:
            return False
        if self.birt_date.year is None:
            return True
        return self.birt_date.year > (CURRENT_YEAR - 105)


@dataclass
class Family:
    xref: str
    husb: str | None = None
    wife: str | None = None
    chil: list[str] = field(default_factory=list)
    marr_date: ParsedDate = field(default_factory=ParsedDate)
    marr_plac: str = ""
    sources: list[str] = field(default_factory=list)


@dataclass
class Finding:
    severity: str  # ERROR, WARN, INFO
    code: str
    entity: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "entity": self.entity,
            "message": self.message,
            "details": self.details,
        }


# ---------------------------------------------------------------------------
# GEDCOM Parser (5.5.1 / 7.0, pure stdlib)
# ---------------------------------------------------------------------------

def date_to_jdn(year: int, month: int, day: int, julian: bool = False) -> int:
    """Exact Julian Day Number conversion (supports 1800-02-29 Julian & UPR 1918 switch)."""
    if julian:
        if month == 2 and day == 29 and (year % 4 != 0):
            raise ValueError(f"Invalid Julian leap date: {year}-{month:02d}-{day:02d}")
        a = (14 - month) // 12
        y = year + 4800 - a
        m = month + 12 * a - 3
        return day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083
    is_leap = (year % 4 == 0) and (year % 100 != 0 or year % 400 == 0)
    if month == 2 and day == 29 and not is_leap:
        raise ValueError(f"Invalid Gregorian leap date: {year}-{month:02d}-{day:02d}")
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045


def julian_gregorian_drift_days(year: int, month: int, day: int) -> int:
    """Return exact OS->NS day shift (+11 for 1700s, +12 for 1800s, +13 for 1900s)."""
    return date_to_jdn(year, month, day, julian=True) - date_to_jdn(year, month, day, julian=False)


def parse_gedcom_date(raw: str) -> ParsedDate:
    s = (raw or "").strip()
    if not s:
        return ParsedDate()
    up = s.upper()
    approx = any(tok in up for tok in ("ABT", "EST", "CAL", "BEF", "AFT", "BET", "FROM", "TO", "~"))
    has_dual = (
        "@#DJULIAN@" in up
        or "OS" in up.split()
        or "NS" in up.split()
        or "СТ.СТ" in up
        or "Н.СТ" in up
        or bool(re.search(r"\b\d{1,2}/\d{1,2}\b", s))
    )
    year: int | None = None
    month: int | None = None
    day: int | None = None

    # Handle split-year / dual-dated strings like 1799/00 or 1751/52 (GED-005)
    m_split = re.search(r"\b(\d{4})/(\d{1,4})\b", up)
    if m_split:
        y1 = int(m_split.group(1))
        suf = m_split.group(2)
        if len(suf) == 4:
            y2 = int(suf)
        else:
            cand = int(str(y1)[:-len(suf)] + suf)
            y2 = cand + (10 ** len(suf)) if cand < y1 else cand
        if y2 == y1 + 1:
            has_dual = True
            year = y2

    m_full = re.search(
        r"\b(\d{1,2})\s+(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\s+(\d{4})\b",
        up,
    )
    if m_full:
        day = int(m_full.group(1))
        month = MONTH_MAP[m_full.group(2)]
        year = year or int(m_full.group(3))
    else:
        m_ym = re.search(
            r"\b(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\s+(\d{4})\b",
            up,
        )
        if m_ym:
            month = MONTH_MAP[m_ym.group(1)]
            year = int(m_ym.group(2))
        else:
            m_iso = re.search(r"\b(\d{4})-(\d{1,2})(?:-(\d{1,2}))?\b", up)
            if m_iso:
                year = int(m_iso.group(1))
                month = int(m_iso.group(2))
                day = int(m_iso.group(3)) if m_iso.group(3) else None
            elif year is None:
                m_y = re.search(r"\b(1[5-9]\d{2}|20[0-2]\d)\b", up)
                if m_y:
                    year = int(m_y.group(1))

    return ParsedDate(raw=s, year=year, month=month, day=day, approx=approx, has_dual_marker=has_dual)


def parse_gedcom(ged_path: Path) -> tuple[dict[str, Person], dict[str, Family]]:
    text = ged_path.read_text(encoding="utf-8-sig", errors="replace")
    persons: dict[str, Person] = {}
    families: dict[str, Family] = {}

    cur_type: str | None = None
    cur_obj: Any = None
    cur_subtag: str | None = None

    line_re = re.compile(r"^\s*(\d+)\s+(?:(@[^@]+@)\s+)?([A-Z0-9_]+)(?:\s+(.*))?$")

    for raw_line in re.split(r"\r\n|\r|\n", text):
        m = line_re.match(raw_line)
        if not m:
            continue
        level = int(m.group(1))
        xref = m.group(2)
        tag = m.group(3)
        val = (m.group(4) or "").strip()

        if level == 0:
            cur_subtag = None
            if xref and tag == "INDI":
                cur_type = "INDI"
                if xref in persons:
                    persons[xref].duplicate_xrefs.append(xref)
                    dup_id = f"{xref}__DUP{len(persons[xref].duplicate_xrefs)}"
                    cur_obj = Person(xref=dup_id)
                    persons[dup_id] = cur_obj
                else:
                    cur_obj = Person(xref=xref)
                    persons[xref] = cur_obj
            elif xref and tag == "FAM":
                cur_type = "FAM"
                if xref in families:
                    dup_id = f"{xref}__DUP"
                    cur_obj = Family(xref=dup_id)
                    families[dup_id] = cur_obj
                else:
                    cur_obj = Family(xref=xref)
                    families[xref] = cur_obj
            else:
                cur_type = None
                cur_obj = None
            continue

        if cur_obj is None:
            continue

        if cur_type == "INDI":
            if level == 1:
                cur_subtag = tag
                if tag == "NAME" and not cur_obj.name:
                    cur_obj.name = val.replace("/", "").strip()
                elif tag == "SEX":
                    cur_obj.sex = val[:1].upper() if val else "U"
                elif tag in ("DEAT", "BURI"):
                    cur_obj.is_dead_tag = True
                elif tag == "RESN" and val.lower() in ("privacy", "confidential", "locked"):
                    cur_obj.has_resn_privacy = True
                elif tag == "FAMC" and val:
                    cur_obj.famc.append(val)
                elif tag == "FAMS" and val:
                    cur_obj.fams.append(val)
                elif tag == "SOUR" and val:
                    cur_obj.sources.append(val)
                    cur_obj.source_quay = max(cur_obj.source_quay, 2)
                elif tag == "NOTE" and val:
                    cur_obj.notes.append(val)
                elif tag == "OCCU" and val:
                    cur_obj.occu.append(val)
            elif level == 2:
                if cur_subtag == "BIRT":
                    if tag == "DATE":
                        cur_obj.birt_date = parse_gedcom_date(val)
                    elif tag == "PLAC":
                        cur_obj.birt_plac = val
                    elif tag == "SOUR":
                        cur_obj.sources.append(val or "BIRT_SOUR")
                        cur_obj.source_quay = max(cur_obj.source_quay, 3)
                elif cur_subtag == "DEAT":
                    if tag == "DATE":
                        cur_obj.deat_date = parse_gedcom_date(val)
                    elif tag == "PLAC":
                        cur_obj.deat_plac = val
                    elif tag == "SOUR":
                        cur_obj.sources.append(val or "DEAT_SOUR")
                        cur_obj.source_quay = max(cur_obj.source_quay, 3)
                elif cur_subtag == "SOUR":
                    if tag == "QUAY" and val.isdigit():
                        cur_obj.source_quay = max(cur_obj.source_quay, int(val))
                    elif tag == "PAGE" and val:
                        if re.search(r"(ф\.|оп\.|спр\.|арк\.|давіо|цдіак)", val, re.I):
                            cur_obj.source_quay = max(cur_obj.source_quay, 3)
                elif cur_subtag == "FAMC" and tag == "PEDI" and cur_obj.famc:
                    if val.upper() in ("ADOPTED", "FOSTER", "SEALING"):
                        cur_obj.non_bio_famc.add(cur_obj.famc[-1])
                elif cur_subtag == "NOTE" and tag in ("CONT", "CONC"):
                    if cur_obj.notes:
                        cur_obj.notes[-1] += ("\n" if tag == "CONT" else "") + val
            elif level == 3 and tag == "QUAY" and val.isdigit():
                cur_obj.source_quay = max(cur_obj.source_quay, int(val))

        elif cur_type == "FAM":
            if level == 1:
                cur_subtag = tag
                if tag == "HUSB" and val:
                    cur_obj.husb = val
                elif tag == "WIFE" and val:
                    cur_obj.wife = val
                elif tag == "CHIL" and val:
                    cur_obj.chil.append(val)
                elif tag == "SOUR" and val:
                    cur_obj.sources.append(val)
            elif level == 2 and cur_subtag == "MARR":
                if tag == "DATE":
                    cur_obj.marr_date = parse_gedcom_date(val)
                elif tag == "PLAC":
                    cur_obj.marr_plac = val

    # Inspect notes for dual-date markers or archival references
    for p in persons.values():
        note_blob = " ".join(p.notes)
        if re.search(r"(ст\.?\s*ст\.?|н\.?\s*ст\.?|julian|григор|юліан)", note_blob, re.I):
            p.birt_date.has_dual_marker = True
        if re.search(r"(ф\.\s*\d+|оп\.\s*\d+|спр\.\s*\d+|давіо|цдіак)", note_blob, re.I):
            p.source_quay = max(p.source_quay, 3)

    return persons, families


# ---------------------------------------------------------------------------
# Biological & Graph Integrity Auditor
# ---------------------------------------------------------------------------

def audit_integrity(persons: dict[str, Person], families: dict[str, Family]) -> list[Finding]:
    findings: list[Finding] = []

    # 1. Duplicate XREFs, dangling & asymmetric references
    for p in persons.values():
        if p.duplicate_xrefs:
            findings.append(Finding("ERROR", "DUPLICATE_XREF", p.xref, f"{p.name}: дублікат XREF {p.xref} у GEDCOM-файлі"))
        for fx in p.famc:
            if fx not in families:
                findings.append(Finding("ERROR", "DANGLING_FAMC", p.xref, f"{p.name}: посилання FAMC {fx} не існує"))
            elif p.xref not in families[fx].chil:
                findings.append(Finding("WARN", "ASYMMETRIC_FAMC", p.xref, f"{p.name}: вказано FAMC {fx}, але відсутній у CHIL сім'ї"))
        for fx in p.fams:
            if fx not in families:
                findings.append(Finding("ERROR", "DANGLING_FAMS", p.xref, f"{p.name}: посилання FAMS {fx} не існує"))
            elif p.xref not in (families[fx].husb, families[fx].wife):
                findings.append(Finding("WARN", "ASYMMETRIC_FAMS", p.xref, f"{p.name}: вказано FAMS {fx}, але не є HUSB/WIFE сім'ї"))

    for fam in families.values():
        for role, px in (("HUSB", fam.husb), ("WIFE", fam.wife)):
            if px and px not in persons:
                findings.append(Finding("ERROR", f"DANGLING_{role}", fam.xref, f"Сім'я {fam.xref}: {role} {px} не існує"))
        for cx in fam.chil:
            if cx not in persons:
                findings.append(Finding("ERROR", "DANGLING_CHIL", fam.xref, f"Сім'я {fam.xref}: дитина {cx} не існує"))

    # 2. Individual chronology & lifespan checks
    for p in persons.values():
        by = p.birt_date.year
        dy = p.deat_date.year
        bo = p.birt_date.ordinal_days()
        do = p.deat_date.ordinal_days()

        if bo is not None and do is not None and do < bo:
            findings.append(Finding("ERROR", "DEATH_BEFORE_BIRTH", p.xref, f"{p.name}: дата смерті ({p.deat_date.raw}) раніше дати народження ({p.birt_date.raw})"))
        if by is not None and dy is not None and (dy - by) > 110:
            findings.append(Finding("WARN", "EXCESSIVE_LIFESPAN", p.xref, f"{p.name}: тривалість життя {dy - by} років ({by}–{dy}) > 110"))
        if by is not None and dy is None and not p.is_dead_tag and (CURRENT_YEAR - by) > 105:
            findings.append(Finding("INFO", "MISSING_DEATH_ELDER", p.xref, f"{p.name} (нар. {by}): немає дати смерті, хоча вік > 105 р."))
        if by is not None and by < 1920 and not p.sources and p.source_quay == 0:
            findings.append(Finding("WARN", "PRE1920_NO_SOURCE", p.xref, f"{p.name} (нар. {by}): подія до 1920 р. не має прив'язаного джерела (SOUR)"))

    # 3. Family biological plausibility (parent age, posthumous birth, marriage age, sibling spacing)
    for fam in families.values():
        husb = persons.get(fam.husb) if fam.husb else None
        wife = persons.get(fam.wife) if fam.wife else None

        # Marriage age
        my = fam.marr_date.year
        if my is not None:
            for parent, role in ((husb, "Чоловік"), (wife, "Дружина")):
                if parent and parent.birt_date.year is not None:
                    age_m = my - parent.birt_date.year
                    if age_m < 14:
                        findings.append(Finding("ERROR", "MARRIAGE_UNDERAGE", fam.xref, f"{role} {parent.name}: вік у шлюбі {age_m} р. (< 14)"))

        # Children checks
        dated_children: list[tuple[float, Person]] = []
        for cx in fam.chil:
            child = persons.get(cx)
            if not child or fam.xref in child.non_bio_famc:
                continue
            cy = child.birt_date.year
            co = child.birt_date.ordinal_days()
            if co is not None and child.birt_date.month and child.birt_date.day:
                dated_children.append((co, child))

            if cy is not None:
                if wife and wife.birt_date.year is not None:
                    m_age = cy - wife.birt_date.year
                    if m_age < 14:
                        findings.append(Finding("ERROR", "MOTHER_TOO_YOUNG", child.xref, f"Мати {wife.name} мала {m_age} р. при народженні {child.name} ({cy})"))
                    elif m_age > 65:
                        findings.append(Finding("ERROR", "MOTHER_TOO_OLD", child.xref, f"Мати {wife.name} мала {m_age} р. при народженні {child.name} ({cy})"))
                    elif m_age > 50:
                        findings.append(Finding("WARN", "MOTHER_AGE_HIGH", child.xref, f"Мати {wife.name} мала {m_age} р. при народженні {child.name} ({cy})"))
                if wife and wife.deat_date.year is not None and cy > wife.deat_date.year:
                    findings.append(Finding("ERROR", "POSTHUMOUS_AFTER_MOTHER", child.xref, f"{child.name} (нар. {cy}) після смерті матері {wife.name} ({wife.deat_date.year})"))

                if husb and husb.birt_date.year is not None:
                    f_age = cy - husb.birt_date.year
                    if f_age < 14:
                        findings.append(Finding("ERROR", "FATHER_TOO_YOUNG", child.xref, f"Батько {husb.name} мав {f_age} р. при народженні {child.name} ({cy})"))
                    elif f_age > 85:
                        findings.append(Finding("ERROR", "FATHER_TOO_OLD", child.xref, f"Батько {husb.name} мав {f_age} р. при народженні {child.name} ({cy})"))
                    elif f_age > 75:
                        findings.append(Finding("WARN", "FATHER_AGE_HIGH", child.xref, f"Батько {husb.name} мав {f_age} р. при народженні {child.name} ({cy})"))
                if husb and husb.deat_date.year is not None and cy > husb.deat_date.year + 1:
                    findings.append(Finding("ERROR", "POSTHUMOUS_AFTER_FATHER", child.xref, f"{child.name} (нар. {cy}) >1 р. після смерті батька {husb.name} ({husb.deat_date.year})"))

        dated_children.sort(key=lambda t: t[0])
        for i in range(len(dated_children) - 1):
            d1, c1 = dated_children[i]
            d2, c2 = dated_children[i + 1]
            diff_days = d2 - d1
            if 2 < diff_days < 240:
                findings.append(
                    Finding(
                        "WARN",
                        "SIBLING_SPACING_SHORT",
                        fam.xref,
                        f"Мала різниця між сиблінгами {c1.name} ({c1.birt_date.raw}) та {c2.name} ({c2.birt_date.raw}): ~{int(diff_days)} дн.",
                    )
                )

    # 4. Ancestor-descendant cycle check (DFS)
    parents_map: dict[str, list[str]] = defaultdict(list)
    for fam in families.values():
        p_ids = [x for x in (fam.husb, fam.wife) if x and x in persons]
        for cx in fam.chil:
            if cx in persons:
                parents_map[cx].extend(p_ids)

    color: dict[str, int] = {}
    for px in persons:
        if color.get(px, 0) != 0:
            continue
        stack: list[tuple[str, int]] = [(px, 0)]
        while stack:
            node, state = stack.pop()
            if state == 0:
                if color.get(node, 0) == 2:
                    continue
                color[node] = 1
                stack.append((node, 1))
                for par in parents_map.get(node, []):
                    if color.get(par, 0) == 1:
                        findings.append(Finding("ERROR", "ANCESTRY_CYCLE", node, f"Виявлено цикл предків через {node} -> {par}"))
                    elif color.get(par, 0) == 0:
                        stack.append((par, 0))
            else:
                color[node] = 2

    # 5. Disconnected components check
    undir: dict[str, set[str]] = defaultdict(set)
    for fam in families.values():
        members = [x for x in ([fam.husb, fam.wife] + fam.chil) if x and x in persons]
        for a in members:
            for b in members:
                if a != b:
                    undir[a].add(b)

    visited: set[str] = set()
    components: list[list[str]] = []
    for px in persons:
        if px in visited:
            continue
        comp: list[str] = []
        q = deque([px])
        visited.add(px)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nb in undir.get(cur, ()):
                if nb not in visited:
                    visited.add(nb)
                    q.append(nb)
        components.append(comp)

    if len(components) > 1:
        components.sort(key=len, reverse=True)
        for comp in components[1:]:
            sample = ", ".join(persons[x].name or x for x in comp[:3])
            findings.append(
                Finding(
                    "INFO",
                    "DISCONNECTED_COMPONENT",
                    comp[0],
                    f"Ізольована гілка ({len(comp)} осіб): {sample}",
                )
            )

    sev_rank = {"ERROR": 0, "WARN": 1, "INFO": 2}
    findings.sort(key=lambda f: (sev_rank.get(f.severity, 9), f.code, f.entity))
    return findings


# ---------------------------------------------------------------------------
# GPS Completeness Scorer & Podillia Brick-Wall Prioritizer
# ---------------------------------------------------------------------------

def match_archive_place(place_str: str) -> dict[str, Any]:
    s = (place_str or "").strip()
    if s:
        for pat, info in ARCHIVE_PLACE_RULES:
            if pat.search(s):
                return info
    return {
        "place_id": "unmapped",
        "canonical": s or "Місце не вказано",
        "availability": 0.35,
        "repos": ["Уточнити населений пункт для маршрутизації в ДАВіО / ЦДІАК / ДРАЦС"],
    }


def _date_score(pd: ParsedDate) -> float:
    if not pd.raw:
        return 0.0
    if pd.year and pd.month and pd.day and not pd.approx:
        return 15.0
    if pd.year and pd.month and not pd.approx:
        return 11.0
    if pd.year and not pd.approx:
        return 8.0
    if pd.year:
        return 4.0
    return 2.0


def score_completeness_and_brick_walls(
    persons: dict[str, Person],
    families: dict[str, Family],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    parents_of: dict[str, set[str]] = defaultdict(set)
    children_of: dict[str, set[str]] = defaultdict(set)
    for fam in families.values():
        pars = [x for x in (fam.husb, fam.wife) if x and x in persons]
        for cx in fam.chil:
            if cx in persons:
                for p in pars:
                    parents_of[cx].add(p)
                    children_of[p].add(cx)

    # Compute descendant count for each person (BFS downward)
    desc_count: dict[str, int] = {}
    max_gen_depth: dict[str, int] = {}
    for px in persons:
        seen = {px}
        q = deque([(px, 0)])
        max_d = 0
        while q:
            cur, d = q.popleft()
            max_d = max(max_d, d)
            for ch in children_of.get(cur, ()):
                if ch not in seen:
                    seen.add(ch)
                    q.append((ch, d + 1))
        desc_count[px] = len(seen) - 1
        max_gen_depth[px] = max_d

    max_desc = max(desc_count.values()) if desc_count else 1
    max_depth = max(max_gen_depth.values()) if max_gen_depth else 1

    scores: dict[str, dict[str, Any]] = {}
    brick_walls: list[dict[str, Any]] = []

    for px, p in persons.items():
        s_birth = _date_score(p.birt_date)
        living = p.is_living
        s_death = 0.0 if living else _date_score(p.deat_date)
        denom = 85.0 if living else 100.0

        b_info = match_archive_place(p.birt_plac)
        d_info = match_archive_place(p.deat_plac)
        s_place = 0.0
        if p.birt_plac:
            s_place += 8.0 if b_info["place_id"] != "unmapped" else 4.0
        if p.deat_plac:
            s_place += 7.0 if d_info["place_id"] != "unmapped" else 3.5
        elif living and p.birt_plac:
            s_place += 7.0  # living person doesn't have death place

        num_parents = len(parents_of.get(px, ()))
        s_parents = 20.0 if num_parents >= 2 else (10.0 if num_parents == 1 else 0.0)

        quay = p.source_quay
        if quay >= 3:
            s_sour = 25.0
        elif quay == 2 or p.sources:
            s_sour = 15.0
        elif quay == 1:
            s_sour = 7.0
        else:
            s_sour = 0.0

        needs_dual = p.birt_date.year is not None and p.birt_date.year < 1918
        if not needs_dual:
            s_dual = 10.0
        else:
            s_dual = 10.0 if p.birt_date.has_dual_marker else 0.0

        raw_total = s_birth + s_death + s_place + s_parents + s_sour + s_dual
        pct = round(min(100.0, (raw_total / denom) * 100.0), 1)

        missing: list[str] = []
        if s_birth < 8.0:
            missing.append("точна дата народження")
        if not living and s_death < 8.0:
            missing.append("дата смерті")
        if not p.birt_plac:
            missing.append("місце народження")
        if num_parents < 2:
            missing.append("обидва батьки" if num_parents == 0 else "один із батьків")
        if s_sour < 25.0:
            missing.append("первинне архівне джерело (ф./оп./спр.)")
        if needs_dual and s_dual == 0.0:
            missing.append("верифікація ст.ст./н.ст. (до 1918)")

        best_place = b_info if b_info["place_id"] != "unmapped" else d_info
        scores[px] = {
            "xref": px,
            "name": p.name or px,
            "birth_year": p.birt_date.year,
            "is_living": living,
            "completeness_pct": pct,
            "parents_count": num_parents,
            "descendants": desc_count[px],
            "missing_fields": missing,
            "place_canonical": best_place["canonical"],
            "suggested_repos": best_place["repos"],
        }

        # Brick-Wall Priority Score (strictly deceased ancestors missing >=1 parent; never expose living relatives)
        if num_parents < 2 and not living:
            # G: generation proximity (higher when closer to root descendants)
            g_term = max(0.2, 1.0 - (max_gen_depth[px] / max(1, max_depth + 1)) * 0.4)
            # A: archival availability (0.15 if <75y ДРАЦС restriction)
            if p.birt_date.year and (CURRENT_YEAR - p.birt_date.year) < 75:
                a_term = 0.25
            else:
                a_term = float(best_place["availability"])
            # D: log-scaled reachable descendants
            d_term = math.log1p(desc_count[px]) / math.log1p(max(1, max_desc))
            # M: missingness fraction
            m_term = (100.0 - pct) / 100.0

            roi = round(100.0 * (0.25 * g_term + 0.35 * a_term + 0.25 * d_term + 0.15 * m_term), 1)
            brick_walls.append(
                {
                    "xref": px,
                    "name": p.name or px,
                    "birth_year": p.birt_date.year,
                    "place": best_place["canonical"],
                    "parents_count": num_parents,
                    "descendants": desc_count[px],
                    "completeness_pct": pct,
                    "brick_wall_roi": roi,
                    "missing_fields": missing,
                    "suggested_repos": best_place["repos"],
                }
            )

    brick_walls.sort(key=lambda r: (-r["brick_wall_roi"], -r["descendants"], r["name"]))
    return scores, brick_walls


# ---------------------------------------------------------------------------
# Shortest-Path Kinship Engine (Ukrainian Terminology + Pedigree Collapse)
# ---------------------------------------------------------------------------

_ORD_M = {1: "двоюрідний", 2: "троюрідний", 3: "чотириюрідний", 4: "п'ятиюрідний"}
_ORD_F = {1: "двоюрідна", 2: "троюрідна", 3: "чотириюрідна", 4: "п'ятиюрідна"}


def ukrainian_blood_term(da: int, db: int, sex_b: str) -> str:
    """Return exact Ukrainian kinship term: 'B доводиться A ...'."""
    is_f = sex_b == "F"
    if da == 0 and db == 0:
        return "та сама особа"
    if db == 0:
        if da == 1:
            return "мати" if is_f else "батько"
        if da == 2:
            return "баба" if is_f else "дід"
        pra = "пра" * (da - 2) if da <= 5 else f"пра^{da - 2}-"
        return f"{pra}{'баба' if is_f else 'дід'}"
    if da == 0:
        if db == 1:
            return "дочка" if is_f else "син"
        if db == 2:
            return "онука" if is_f else "онук"
        pra = "пра" * (db - 2) if db <= 5 else f"пра^{db - 2}-"
        return f"{pra}{'онука' if is_f else 'онук'}"
    if da == 1 and db == 1:
        return "рідна сестра" if is_f else "рідний брат"
    if da == db:
        deg = da - 1
        ord_w = (_ORD_F if is_f else _ORD_M).get(deg, f"{deg + 1}-юрідн{'а' if is_f else 'ий'}")
        return f"{ord_w} {'сестра' if is_f else 'брат'}"
    if db == 1 and da >= 2:
        if da == 2:
            return "тітка" if is_f else "дядько"
        pra = "пра" * (da - 3) if da >= 4 else ""
        return f"двоюрідн{'а' if is_f else 'ий'} {pra}{'баба' if is_f else 'дід'}"
    if da == 1 and db >= 2:
        if db == 2:
            return "племінниця" if is_f else "племінник"
        return f"внучат{'а' if is_f else 'ий'} {'племінниця' if is_f else 'племінник'}"
    deg = min(da, db) - 1
    ord_w = (_ORD_F if is_f else _ORD_M).get(deg, f"{deg + 1}-юрідн{'а' if is_f else 'ий'}")
    if da > db:
        return f"{ord_w} {'тітка' if is_f else 'дядько'}"
    return f"{ord_w} {'племінниця' if is_f else 'племінник'}"


def find_kinship(
    persons: dict[str, Person],
    families: dict[str, Family],
    id_a: str,
    id_b: str,
) -> dict[str, Any]:
    if id_a not in persons or id_b not in persons:
        return {"found": False, "error": "Особу не знайдено"}
    if id_a == id_b:
        return {
            "found": True,
            "kind": "self",
            "term_uk": "та сама особа",
            "da": 0,
            "db": 0,
            "lcas": [id_a],
            "path": [id_a],
        }

    parents: dict[str, list[str]] = defaultdict(list)
    children: dict[str, list[str]] = defaultdict(list)
    spouses: dict[str, list[str]] = defaultdict(list)
    for fam in families.values():
        if fam.husb and fam.wife and fam.husb in persons and fam.wife in persons:
            spouses[fam.husb].append(fam.wife)
            spouses[fam.wife].append(fam.husb)
        for p in (fam.husb, fam.wife):
            if p and p in persons:
                for ch in fam.chil:
                    if ch in persons:
                        parents[ch].append(p)
                        children[p].append(ch)

    def bfs_up(start: str) -> tuple[dict[str, int], dict[str, str | None]]:
        dist = {start: 0}
        prev: dict[str, str | None] = {start: None}
        q = deque([start])
        while q:
            cur = q.popleft()
            for par in parents.get(cur, ()):
                if par not in dist:
                    dist[par] = dist[cur] + 1
                    prev[par] = cur
                    q.append(par)
        return dist, prev

    anc_a, prev_a = bfs_up(id_a)
    anc_b, prev_b = bfs_up(id_b)
    common = set(anc_a) & set(anc_b)

    if common:
        best_sum = min(anc_a[c] + anc_b[c] for c in common)
        tied = sorted(
            [c for c in common if anc_a[c] + anc_b[c] == best_sum],
            key=lambda c: (abs(anc_a[c] - anc_b[c]), c),
        )
        lca = tied[0]
        da, db = anc_a[lca], anc_b[lca]
        # Reconstruct path A -> LCA -> B
        p1: list[str] = []
        cur: str | None = lca
        while cur is not None:
            p1.append(cur)
            cur = prev_a.get(cur)
        p1.reverse()

        p2: list[str] = []
        cur = prev_b.get(lca)
        while cur is not None:
            p2.append(cur)
            cur = prev_b.get(cur)
        full_path = p1 + p2

        term = ukrainian_blood_term(da, db, persons[id_b].sex)
        return {
            "found": True,
            "kind": "blood",
            "term_uk": term,
            "formula": f"↑{da} → LCA → ↓{db}",
            "da": da,
            "db": db,
            "gen_diff": da - db,
            "lcas": tied,
            "pedigree_collapse": len(tied) > 2,
            "path": full_path,
        }

    # Affine (in-law) fallback via undirected BFS
    q_aff: deque[str] = deque([id_a])
    prev_aff: dict[str, tuple[str | None, str]] = {id_a: (None, "START")}
    while q_aff:
        cur = q_aff.popleft()
        if cur == id_b:
            break
        neighbors = (
            [(x, "UP") for x in parents.get(cur, ())]
            + [(x, "DOWN") for x in children.get(cur, ())]
            + [(x, "SPOUSE") for x in spouses.get(cur, ())]
        )
        for nb, etype in neighbors:
            if nb not in prev_aff:
                prev_aff[nb] = (cur, etype)
                q_aff.append(nb)

    if id_b not in prev_aff:
        return {"found": False, "term_uk": "немає зв'язку в графі", "path": []}

    path_nodes: list[str] = []
    edges: list[str] = []
    cur = id_b
    while cur is not None:
        path_nodes.append(cur)
        pnode, etype = prev_aff[cur]
        if etype != "START":
            edges.append(etype)
        cur = pnode
    path_nodes.reverse()
    edges.reverse()

    sig = tuple(edges)
    sex_b = persons[id_b].sex
    sex_a = persons[id_a].sex
    if sig == ("SPOUSE",):
        term = "дружина" if sex_b == "F" else "чоловік"
    elif sig == ("SPOUSE", "UP"):
        if sex_a == "M":
            term = "теща" if sex_b == "F" else "тесть"
        else:
            term = "свекруха" if sex_b == "F" else "свекор"
    elif sig == ("DOWN", "SPOUSE"):
        term = "невістка" if sex_b == "F" else "зять"
    elif sig == ("UP", "DOWN", "SPOUSE"):
        term = "невістка (дружина брата)" if sex_b == "F" else "зять (чоловік сестри)"
    elif sig == ("SPOUSE", "UP", "DOWN"):
        term = "своячка / зовиця" if sex_b == "F" else "шурин / дівер"
    elif sig == ("DOWN", "SPOUSE", "UP"):
        term = "сваха" if sex_b == "F" else "сват"
    else:
        term = f"свояцтво ({len(edges)} кроки через шлюб)"

    return {
        "found": True,
        "kind": "affine",
        "term_uk": term,
        "edges": edges,
        "lcas": [],
        "path": path_nodes,
    }


# ---------------------------------------------------------------------------
# Report Generation (JSON, Markdown, Self-Contained HTML)
# ---------------------------------------------------------------------------

def _atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _scrub_obj_strings(obj: Any, pat: re.Pattern[str]) -> Any:
    if isinstance(obj, str):
        return pat.sub("[REDACTED]", obj)
    if isinstance(obj, list):
        return [_scrub_obj_strings(x, pat) for x in obj]
    if isinstance(obj, dict):
        return {k: _scrub_obj_strings(v, pat) for k, v in obj.items()}
    return obj


def redact_report_living_pii(
    report: dict[str, Any],
    persons: dict[str, Person],
    ged_path: Path | None = None,
) -> dict[str, Any]:
    living_ids = {xref for xref, p in persons.items() if p.is_living}
    living_names = [
        p.name.strip()
        for p in persons.values()
        if p.is_living and p.name and len(p.name.strip()) >= 3
    ]
    cbp: dict[str, dict[str, Any]] = {}
    for xref, rec in (report.get("completeness_by_person") or {}).items():
        if rec.get("is_living"):
            cbp[xref] = {
                "xref": xref,
                "name": f"Приховано ({xref})",
                "birth_year": None,
                "is_living": True,
                "completeness_pct": rec.get("completeness_pct"),
                "parents_count": rec.get("parents_count"),
                "descendants": rec.get("descendants"),
                "missing_fields": rec.get("missing_fields", []),
                "place_canonical": "Приховано",
                "suggested_repos": [],
            }
        else:
            cbp[xref] = rec
    report["completeness_by_person"] = cbp
    report["top_brick_walls"] = [
        bw for bw in report.get("top_brick_walls", [])
        if not persons.get(bw.get("xref", ""), Person(xref="")).is_living
    ]

    pats: list[re.Pattern[str]] = []
    if living_names:
        pats.append(
            re.compile("|".join(re.escape(n) for n in sorted(living_names, key=len, reverse=True)), re.I)
        )
    if ged_path is not None and ged_path.is_file():
        try:
            script_dir = str(Path(__file__).resolve().parent)
            if script_dir not in sys.path:
                sys.path.insert(0, script_dir)
            import gedcom_tools as gt  # type: ignore[import-not-found]
            from datetime import date as _date

            recs, _ = gt.parse_gedcom(ged_path)
            cur_yr = _date.today().year
            gt_living = {
                r.xref
                for r in recs
                if r.tag == "INDI" and r.xref and gt.is_living(r, cur_yr, 105)
            } | living_ids
            oblique_pat = gt.collect_living_name_patterns(recs, gt_living)
            if oblique_pat is not None:
                pats.append(oblique_pat)
        except Exception:  # noqa: BLE001
            pass

    for pat in pats:
        report["findings"] = _scrub_obj_strings(report.get("findings", []), pat)
        report["top_brick_walls"] = _scrub_obj_strings(report.get("top_brick_walls", []), pat)
        report["completeness_by_person"] = _scrub_obj_strings(report.get("completeness_by_person", {}), pat)
    return report


def analyze_gedcom(ged_path: Path, redact_living: bool = True) -> dict[str, Any]:
    persons, families = parse_gedcom(ged_path)
    findings = audit_integrity(persons, families)
    scores, brick_walls = score_completeness_and_brick_walls(persons, families)

    err_n = sum(1 for f in findings if f.severity == "ERROR")
    warn_n = sum(1 for f in findings if f.severity == "WARN")
    info_n = sum(1 for f in findings if f.severity == "INFO")

    avg_comp = round(
        sum(s["completeness_pct"] for s in scores.values()) / max(1, len(scores)),
        1,
    )
    # Health score starts at 100, penalizes errors strongly, warnings lightly
    health_score = max(0.0, round(100.0 - err_n * 12.0 - min(warn_n, 25) * 1.2, 1))

    rep = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_file": ged_path.name,
        "summary": {
            "persons_total": len(persons),
            "families_total": len(families),
            "health_score": health_score,
            "avg_completeness_pct": avg_comp,
            "errors": err_n,
            "warnings": warn_n,
            "infos": info_n,
            "brick_walls_count": len(brick_walls),
        },
        "findings": [f.to_dict() for f in findings],
        "top_brick_walls": brick_walls[:15],
        "completeness_by_person": scores,
    }
    if redact_living:
        rep = redact_report_living_pii(rep, persons, ged_path=ged_path)
    return rep


def render_markdown_report(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# Звіт аудиту родоводу — `{report['source_file']}`",
        "",
        f"- **Дата:** {report['generated_at']}",
        f"- **Осіб / Сімей:** {s['persons_total']} INDI / {s['families_total']} FAM",
        f"- **Індекс цілісності графа:** **{s['health_score']} / 100** (Помилок: {s['errors']}, Попереджень: {s['warnings']}, Інфо: {s['infos']})",
        f"- **Середня повнота доказів (GPS):** **{s['avg_completeness_pct']}%**",
        "",
        "## Топ-10 «Глухих кутів» (Brick Walls за архівним ROI)",
        "",
        "| # | Особа | Рік нар. | Місце | Повнота | ROI | Пріоритетний архів |",
        "|---:|---|---:|---|---:|---:|---|",
    ]
    for idx, bw in enumerate(report["top_brick_walls"][:10], 1):
        yr = bw["birth_year"] or "—"
        repo = bw["suggested_repos"][0] if bw["suggested_repos"] else "—"
        lines.append(
            f"| {idx} | {bw['name']} (`{bw['xref']}`) | {yr} | {bw['place']} | {bw['completeness_pct']}% | **{bw['brick_wall_roi']}** | {repo} |"
        )

    lines.extend(["", "## Виявлені зауваження цілісності", ""])
    if not report["findings"]:
        lines.append("Критичних помилок та попереджень не виявлено.")
    else:
        for f in report["findings"][:30]:
            lines.append(f"- **[{f['severity']}] `{f['code']}`** ({f['entity']}): {f['message']}")
    return "\n".join(lines) + "\n"


def render_html_report(report: dict[str, Any]) -> str:
    s = report["summary"]
    esc = html_lib.escape
    bw_rows = []
    for idx, bw in enumerate(report["top_brick_walls"][:15], 1):
        repo = esc(bw["suggested_repos"][0]) if bw["suggested_repos"] else "—"
        miss = esc(", ".join(bw["missing_fields"][:3]))
        bw_rows.append(
            f"<tr><td>{idx}</td><td><strong>{esc(bw['name'])}</strong> <small>{esc(bw['xref'])}</small></td>"
            f"<td>{esc(str(bw['birth_year'] or '—'))}</td><td>{esc(bw['place'])}</td>"
            f"<td>{bw['completeness_pct']}%</td><td><span class='badge'>{bw['brick_wall_roi']}</span></td>"
            f"<td>{repo}<br><small class='muted'>Бракує: {miss}</small></td></tr>"
        )
    find_rows = []
    for f in report["findings"][:40]:
        cls = f["severity"].lower()
        find_rows.append(
            f"<tr><td><span class='sev {cls}'>{esc(f['severity'])}</span></td>"
            f"<td><code>{esc(f['code'])}</code></td><td>{esc(f['entity'])}</td>"
            f"<td>{esc(f['message'])}</td></tr>"
        )
    return f"""<!DOCTYPE html>
<html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none';">
<title>Аудит родоводу — {esc(report['source_file'])}</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;background:#f8f6f1;color:#1e293b;margin:0;padding:24px;line-height:1.5}}
.wrap{{max-width:1100px;margin:0 auto}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}}
.kpi{{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:14px 16px}}
.kpi .v{{font-size:1.7rem;font-weight:700;color:#1a4b8c}}
.kpi .l{{font-size:.82rem;color:#64748b}}
table{{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;margin:14px 0 28px}}
th,td{{padding:10px 12px;text-align:left;border-bottom:1px solid #f1f5f9;font-size:.9rem;vertical-align:top}}
th{{background:#1a4b8c;color:#fff;font-weight:600}}
.badge{{background:#fef3c7;color:#92400e;font-weight:700;padding:2px 8px;border-radius:999px}}
.sev{{padding:2px 7px;border-radius:6px;font-weight:700;font-size:.78rem}}
.sev.error{{background:#fee2e2;color:#991b1b}}
.sev.warn{{background:#fef3c7;color:#92400e}}
.sev.info{{background:#e0f2fe;color:#075985}}
.muted{{color:#64748b}}
@media print{{body{{background:#fff;padding:0}}table,.kpi{{box-shadow:none;break-inside:avoid}}}}
</style></head><body><div class="wrap">
<h1>Звіт аудиту родоводу — {esc(report['source_file'])}</h1>
<p class="muted">Згенеровано {esc(report['generated_at'])} · Lineage Analyzer (офлайн, без зовнішніх залежностей)</p>
<div class="kpis">
  <div class="kpi"><div class="v">{s['persons_total']} / {s['families_total']}</div><div class="l">Осіб / Сімей</div></div>
  <div class="kpi"><div class="v">{s['health_score']}/100</div><div class="l">Цілісність графа</div></div>
  <div class="kpi"><div class="v">{s['avg_completeness_pct']}%</div><div class="l">Середня повнота GPS</div></div>
  <div class="kpi"><div class="v">{s['errors']} / {s['warnings']}</div><div class="l">Помилок / Попереджень</div></div>
</div>
<h2>Топ «Глухих кутів» (Brick Walls за архівним ROI)</h2>
<table><thead><tr><th>#</th><th>Особа</th><th>Рік</th><th>Місце</th><th>Повнота</th><th>ROI</th><th>Архівна рекомендація</th></tr></thead>
<tbody>{''.join(bw_rows) or '<tr><td colspan="7">Глухих кутів не виявлено</td></tr>'}</tbody></table>
<h2>Зауваження біологічної та графової цілісності</h2>
<table><thead><tr><th>Рівень</th><th>Код</th><th>ID</th><th>Опис</th></tr></thead>
<tbody>{''.join(find_rows) or '<tr><td colspan="4">Зауважень не виявлено</td></tr>'}</tbody></table>
</div></body></html>"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GEDCOM Integrity Auditor, GPS Completeness & Brick-Wall Prioritizer")
    parser.add_argument("gedcom", type=Path, help="Шлях до .ged файлу")
    parser.add_argument("--out-dir", type=Path, default=None, help="Директорія для збереження report.json/.md/.html")
    parser.add_argument("--kinship", nargs=2, metavar=("ID_A", "ID_B"), help="Знайти найкоротший ступінь спорідненості")
    args = parser.parse_args(argv)

    if args.kinship:
        persons, families = parse_gedcom(args.gedcom)
        res = find_kinship(persons, families, args.kinship[0], args.kinship[1])
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    report = analyze_gedcom(args.gedcom)
    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(
            args.out_dir / "lineage_health_report.json",
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        )
        _atomic_write_text(
            args.out_dir / "lineage_health_report.md",
            render_markdown_report(report),
        )
        _atomic_write_text(
            args.out_dir / "lineage_health_report.html",
            render_html_report(report),
        )

    s = report["summary"]
    print(
        f"OK | {report['source_file']} | INDI={s['persons_total']} FAM={s['families_total']} "
        f"| Health={s['health_score']}/100 | GPS={s['avg_completeness_pct']}% "
        f"| ERR={s['errors']} WARN={s['warnings']} | BrickWalls={s['brick_walls_count']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
