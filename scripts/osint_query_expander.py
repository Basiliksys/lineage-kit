#!/usr/bin/env python3
"""20th-century Cyrillic OSINT query expander & exact JDN dual-calendar validator.

Designed for Ukrainian & Soviet-era genealogy databases where Russification,
transliteration, and OCR noise split a single family across multiple spellings:
  - reabit.org.ua (Реабілітовані історією)
  - ua.openlist.wiki (Відкритий список жертв репресій)
  - holodomormuseum.org.ua (Національна книга пам'яті жертв Голодомору)
  - pamyat-naroda.ru / obd-memorial.ru (WWII Red Army records)
  - gwar.mil.ru (WWI 1914-1918 Imperial Russian Army casualties)

Also provides an exact Fliegel-Van Flandern Julian Day Number (JDN) dual-date
validator handling non-leap Gregorian century years (1700, 1800, 1900) and the
UNR calendar reform cutover (1918-02-16 Julian = 1918-03-01 Gregorian).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any
from urllib.parse import quote

# Targeted UA <-> RU / OCR character swaps for 20th-century archival databases
CHAR_SWAPS: dict[str, tuple[str, ...]] = {
    "і": ("и", "ы"),
    "и": ("і", "ы", "е"),
    "ы": ("и", "і"),
    "ї": ("й", "и", "і"),
    "є": ("е", "ё"),
    "е": ("є", "ё", "и"),
    "ё": ("е", "є"),
    "ґ": ("г",),
    "г": ("х", "к"),
    "к": ("г", "х"),
    "ц": ("ч",),
    "ч": ("ц",),
    "ю": ("у", "я"),
    "у": ("ю", "о"),
    "о": ("а", "у"),
    "а": ("о", "я"),
    "я": ("а", "ю", "и"),
    "б": ("в", "у", "п"),
    "п": ("б", "ф"),
    "в": ("б", "ф"),
    "ф": ("в", "п"),
    "д": ("т",),
    "т": ("д",),
    "з": ("с", "ж"),
    "с": ("з",),
    "ш": ("щ", "ж"),
    "щ": ("ш",),
    "ж": ("ш", "з"),
}

MULTI_CHAR_SWAPS: tuple[tuple[str, str], ...] = (
    ("ф", "хв"),
    ("хв", "ф"),
    ("нн", "н"),
    ("ович", "евич"),
    ("евич", "ович"),
    ("ів", "ов"),
    ("ов", "ів"),
)

OSINT_DATABASES: tuple[tuple[str, str], ...] = (
    ("reabit.org.ua", "Реабілітовані історією (УРСР)"),
    ("ua.openlist.wiki", "Відкритий список жертв політичних репресій"),
    ("holodomormuseum.org.ua", "Книга пам'яті жертв Голодомору 1932-1933"),
    ("pamyat-naroda.ru", "Память народа (WWII 1941-1945)"),
    ("obd-memorial.ru", "ОБД Мемориал (WWII безповоротні втрати)"),
    ("gwar.mil.ru", "ГВАР (WWI 1914-1918)"),
)


def expand_cyrillic_variants(word: str, max_variants: int = 24) -> list[str]:
    """Generate deterministic single- and double-substitution Cyrillic/OCR variants."""
    base = word.strip()
    if not base:
        return []
    seen: list[str] = [base]
    seen_cf: set[str] = {base.casefold()}

    def _add(cand: str) -> bool:
        cf = cand.casefold()
        if cf not in seen_cf:
            seen_cf.add(cf)
            seen.append(cand)
            return True
        return False

    # 1. Direct UA -> RU systematic transliteration pass (high-priority)
    ru_map = str.maketrans({"і": "и", "І": "И", "ї": "и", "Ї": "И", "є": "е", "Є": "Е", "ґ": "г", "Ґ": "Г"})
    _add(base.translate(ru_map))
    # Common Ukrainian surname suffix adaptations (-ій -> -ий, -юк -> -ук, -ович/-евич)
    low = base.casefold()
    if low.endswith("ій"):
        _add(base[:-2] + "ий")
    if low.endswith("ий"):
        _add(base[:-2] + "ій")

    # 1b. Multi-character phonetic/OCR swaps (ф<->хв, нн->н, ович<->евич, ів<->ов)
    for src, dst in MULTI_CHAR_SWAPS:
        pos = base.casefold().find(src)
        if pos != -1:
            rep = dst.capitalize() if base[pos].isupper() else dst
            _add(base[:pos] + rep + base[pos + len(src) :])

    # 2. Single-character targeted swaps across the word
    single_swaps: list[tuple[int, str]] = []
    for idx, ch in enumerate(base):
        lch = ch.casefold()
        if lch not in CHAR_SWAPS:
            continue
        for rep in CHAR_SWAPS[lch]:
            if len(seen) >= max_variants:
                return seen[:max_variants]
            rep_cased = rep.upper() if ch.isupper() else rep
            cand = base[:idx] + rep_cased + base[idx + 1 :]
            if _add(cand):
                single_swaps.append((idx, cand))

    # 3. Bounded double-substitution pass (combining two distinct positions)
    for i, (idx1, cand1) in enumerate(single_swaps[:6]):
        for idx2, ch2 in enumerate(cand1):
            if idx2 <= idx1:
                continue
            lch2 = ch2.casefold()
            if lch2 not in CHAR_SWAPS:
                continue
            rep2 = CHAR_SWAPS[lch2][0]
            rep2_c = rep2.upper() if ch2.isupper() else rep2
            if len(seen) >= max_variants:
                return seen[:max_variants]
            _add(cand1[:idx2] + rep2_c + cand1[idx2 + 1 :])

    return seen[:max_variants]


PRE1918_VOWELS = "аеёиоуыэюяіѣ"
HARD_CONSONANTS = "бвгджзклмнпрстфхцчшщ"


def expand_pre1918_variants(word: str) -> list[str]:
    """Generate pre-1918 Imperial archival orthographic variants (ѣ, і+vowel, -ъ, -аго/-яго, ѳ)."""
    base = (word or "").strip()
    if not base:
        return []
    out: list[str] = []
    chars = list(base)
    for idx in range(len(chars) - 1):
        if chars[idx].casefold() in ("и", "й") and chars[idx + 1].casefold() in PRE1918_VOWELS:
            chars[idx] = "І" if chars[idx].isupper() else "і"
    cand_i = "".join(chars)
    if cand_i != base:
        out.append(cand_i)
    low = base.casefold()
    for ch in ("е", "і", "и"):
        pos = low.find(ch)
        if pos != -1:
            yat = "Ѣ" if base[pos].isupper() else "ѣ"
            cand_yat = base[:pos] + yat + base[pos + 1 :]
            out.append(cand_yat)
            if cand_yat[-1].casefold() in HARD_CONSONANTS:
                out.append(cand_yat + "ъ")
    if low.endswith("ого"):
        out.append(base[:-3] + "аго")
    elif low.endswith("его"):
        out.append(base[:-3] + "яго")
    if low[-1] in HARD_CONSONANTS:
        out.append(base + "ъ")
    if "ф" in low:
        out.append(re.sub(r"ф", "ѳ", base, count=1))
        out.append(re.sub(r"Ф", "Ѳ", base, count=1))
    return list(dict.fromkeys(v for v in out if v and v != base))


def ua_to_polish_translit(word: str) -> str:
    """Ukrainian Cyrillic -> Polish archival transliteration for Right-Bank Ukraine records."""
    table = {
        "щ": "szcz", "ш": "sz", "ч": "cz", "ж": "ż", "х": "ch", "ц": "c",
        "я": "ja", "ю": "ju", "є": "je", "ї": "ji", "й": "j", "в": "w",
        "ґ": "g", "г": "h", "и": "y", "і": "i", "о": "o", "а": "a",
        "е": "e", "у": "u", "б": "b", "д": "d", "з": "z", "к": "k",
        "л": "l", "м": "m", "н": "n", "п": "p", "р": "r", "с": "s",
        "т": "t", "ф": "f", "ь": "", "'": "", "’": "", "ʼ": "",
    }
    res: list[str] = []
    for ch in (word or "").strip():
        mapped = table.get(ch.casefold(), ch)
        if ch.isupper() and mapped:
            mapped = mapped[0].upper() + mapped[1:]
        res.append(mapped)
    return "".join(res)


def build_osint_queries(
    surname: str,
    given: str = "",
    patronymic: str = "",
    village: str = "",
    max_variants: int = 12,
) -> dict[str, Any]:
    """Build structured OSINT query bundles for 20th-century Ukrainian/Soviet databases."""
    s_vars = expand_cyrillic_variants(surname, max_variants=max_variants)
    v_vars = expand_cyrillic_variants(village, max_variants=6) if village else []
    tail = " ".join(x for x in (given.strip(), patronymic.strip()) if x)
    queries = [f"{sv} {tail}".strip() for sv in s_vars]
    f_q = quote(s_vars[0] if s_vars else surname)
    n_q = quote(given.strip())
    p_q = quote(patronymic.strip())
    search_urls = {
        "obd_memorial": f"https://obd-memorial.ru/html/search.htm?f=P~{f_q}&n=P~{n_q}&s=P~{p_q}",
        "gwar_mil": f"https://gwar.mil.ru/heroes/?last_name={f_q}&first_name={n_q}&middle_name={p_q}",
        "pamyat_naroda": f"https://pamyat-naroda.ru/heroes/?last_name={f_q}&first_name={n_q}&middle_name={p_q}",
        "reabit_ua": f"https://www.reabit.org.ua/nbr/?ID=&f={f_q}&n={n_q}&o={p_q}",
    }
    pre1918 = expand_pre1918_variants(surname)
    for sv in s_vars[:3]:
        for pv in expand_pre1918_variants(sv):
            if pv not in pre1918:
                pre1918.append(pv)
    return {
        "surname": surname,
        "variants": s_vars,
        "pre1918_variants": pre1918[:max_variants],
        "polish_translit": ua_to_polish_translit(surname),
        "village_variants": v_vars,
        "queries": queries,
        "search_urls": search_urls,
        "databases": [{"domain": d, "label": lbl} for d, lbl in OSINT_DATABASES],
    }


# ---------------------------------------------------------------------------
# Exact Fliegel-Van Flandern Julian Day Number (JDN) Dual-Calendar Validator
# ---------------------------------------------------------------------------

def is_julian_leap(year: int) -> bool:
    return (year % 4) == 0


def is_gregorian_leap(year: int) -> bool:
    return (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)


def _days_in_month(year: int, month: int, julian: bool) -> int:
    if month in (1, 3, 5, 7, 8, 10, 12):
        return 31
    if month in (4, 6, 9, 11):
        return 30
    if month == 2:
        return 29 if (is_julian_leap(year) if julian else is_gregorian_leap(year)) else 28
    raise ValueError(f"Invalid month: {month}")


def _validate_ymd(year: int, month: int, day: int, julian: bool) -> None:
    if not (1 <= month <= 12):
        raise ValueError(f"Invalid month {month}")
    max_d = _days_in_month(year, month, julian=julian)
    if not (1 <= day <= max_d):
        cal = "Julian" if julian else "Gregorian"
        raise ValueError(f"Invalid {cal} date: {year:04d}-{month:02d}-{day:02d} (max day {max_d})")


def gregorian_to_jdn(year: int, month: int, day: int) -> int:
    """Fliegel-Van Flandern exact Gregorian calendar -> JDN."""
    _validate_ymd(year, month, day, julian=False)
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045


def julian_to_jdn(year: int, month: int, day: int) -> int:
    """Fliegel-Van Flandern exact Julian calendar -> JDN."""
    _validate_ymd(year, month, day, julian=True)
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083


def jdn_to_gregorian(jdn: int) -> tuple[int, int, int]:
    """Convert JDN -> (year, month, day) in proleptic Gregorian calendar."""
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
    """Convert JDN -> (year, month, day) in Julian calendar."""
    b = 0
    c = jdn + 32082
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    day = e - (153 * m + 2) // 5 + 1
    month = m + 3 - 12 * (m // 10)
    year = b * 100 + d - 4800 + (m // 10)
    return year, month, day


def _parse_iso_ymd(s: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"\s*(\d{4})-(\d{2})-(\d{2})\s*", s or "")
    if not m:
        raise ValueError(f"Expected YYYY-MM-DD, got: {s!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def validate_dual_date(old_style_iso: str, new_style_iso: str) -> dict[str, Any]:
    """Verify whether an Old Style (Julian) and New Style (Gregorian) ISO date match the exact same day."""
    try:
        jy, jm, jd = _parse_iso_ymd(old_style_iso)
        gy, gm, gd = _parse_iso_ymd(new_style_iso)
        j_jdn = julian_to_jdn(jy, jm, jd)
        g_jdn = gregorian_to_jdn(gy, gm, gd)
    except ValueError as exc:
        return {"valid": False, "error": str(exc), "old_style": old_style_iso, "new_style": new_style_iso}

    exp_gy, exp_gm, exp_gd = jdn_to_gregorian(j_jdn)
    expected_new = f"{exp_gy:04d}-{exp_gm:02d}-{exp_gd:02d}"
    delta_days = g_jdn - j_jdn
    return {
        "valid": delta_days == 0,
        "old_style": old_style_iso,
        "new_style": new_style_iso,
        "expected_new_style": expected_new,
        "julian_jdn": j_jdn,
        "gregorian_jdn": g_jdn,
        "error_days": delta_days,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pe = sub.add_parser("expand", help="Expand Cyrillic surname/village variants for OSINT databases")
    pe.add_argument("surname")
    pe.add_argument("--given", default="")
    pe.add_argument("--patronymic", default="")
    pe.add_argument("--village", default="")
    pe.add_argument("--max", type=int, default=16)

    pj = sub.add_parser("check-date", help="Validate Old Style (Julian) vs New Style (Gregorian) YYYY-MM-DD pair")
    pj.add_argument("old_style", help="Julian date YYYY-MM-DD")
    pj.add_argument("new_style", help="Gregorian date YYYY-MM-DD")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "expand":
        res = build_osint_queries(args.surname, args.given, args.patronymic, args.village, max_variants=args.max)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    res = validate_dual_date(args.old_style, args.new_style)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())
