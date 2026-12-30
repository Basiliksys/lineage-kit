#!/usr/bin/env python3
"""Constrained Slavic genealogical record linkage & biological plausibility guards.

Strict Zero-Guesswork Policy:
- This module is TRIAGE-ONLY and NEVER auto-merges or auto-promotes records.
- Evaluates hard biological & chronological `cannot-link` constraints FIRST; if any
  hard guard fires, the pair is immediately rejected (`score = 0.0`,
  `recommendation = "CANNOT_LINK"`).
- Combines canonical Ukrainian/Russian toponym & given-name alias maps, branching
  Daitch-Mokotoff Soundex, and Jaro-Winkler similarity for human/Tier-3 review.
"""

from __future__ import annotations

import argparse
from functools import lru_cache
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import lineage_fts_index  # noqa: E402

# Canonical historical -> modern Ukrainian toponym aliases (extensible via data/toponym_aliases.json)
TOPONYM_ALIASES: dict[str, str] = {
    "єлисаветград": "кропивницький",
    "елисаветград": "кропивницький",
    "кіровоград": "кропивницький",
    "катеринослав": "дніпро",
    "екатеринослав": "дніпро",
    "дніпропетровськ": "дніпро",
    "проскурів": "хмельницький",
    "проскуров": "хмельницький",
    "станіславів": "івано-франківськ",
    "станиславов": "івано-франківськ",
    "олександрівськ": "запоріжжя",
    "александровск": "запоріжжя",
    "ровно": "рівне",
    "каменец-подольский": "камʼянець-подільський",
    "кам'янець-подільський": "камʼянець-подільський",
    "миргородъ": "миргород",
    "миргород": "миргород",
    "каневъ": "канів",
    "канев": "канів",
    "канів": "канів",
    "брацлавъ": "брацлав",
    "брацлав": "брацлав",
    "вінниця": "вінниця",
    "винница": "вінниця",
    "полтава": "полтава",
    "киев": "київ",
    "київ": "київ",
}
_custom_topo = SCRIPT_DIR.parent / "data" / "toponym_aliases.json"
if _custom_topo.is_file():
    try:
        import json as _json
        _loaded_topo = _json.loads(_custom_topo.read_text(encoding="utf-8"))
        if isinstance(_loaded_topo, dict):
            TOPONYM_ALIASES.update({str(k).casefold().strip(): str(v).casefold().strip() for k, v in _loaded_topo.items()})
    except Exception:
        pass

# Canonical Slavic given-name aliases (Ukrainian <-> Imperial Russian / Church Slavonic)
GIVEN_NAME_ALIASES: dict[str, str] = {
    "олександр": "олександр", "александр": "олександр", "олександер": "олександр",
    "микола": "микола", "николай": "микола", "никола": "микола",
    "іван": "іван", "иван": "іван", "иоанн": "іван", "іоанн": "іван",
    "михайло": "михайло", "михаил": "михайло", "михаїл": "михайло",
    "олена": "олена", "елена": "олена",
    "ганна": "ганна", "анна": "ганна",
    "василь": "василь", "василий": "василь", "василій": "василь",
    "степан": "степан", "стефан": "степан",
    "данило": "данило", "даниил": "данило", "данііл": "данило",
    "мойсей": "мойсей", "моисей": "мойсей",
    "варфоломій": "варфоломій", "варфоломей": "варфоломій",
    "митрофан": "митрофан",
    "володимир": "володимир", "владимир": "володимир",
    "петро": "петро", "петр": "петро", "пётр": "петро",
    "федір": "федір", "федор": "федір", "феодор": "федір", "ѳеодоръ": "федір",
    "павло": "павло", "павел": "павло",
    "григорій": "григорій", "григорий": "григорій",
    "марія": "марія", "мария": "марія",
    "наталія": "наталія", "наталия": "наталія", "наталя": "наталія",
    "тамара": "тамара",
    "ніна": "ніна", "нина": "ніна",
}

MIN_MATERNAL_AGE = 14
MAX_MATERNAL_AGE = 52
MIN_PATERNAL_AGE = 15


def _clean_key(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "").casefold().strip()
    for ch in (".", ",", ";", ":", "(", ")", "«", "»", '"'):
        s = s.replace(ch, " ")
    return " ".join(s.split())


_DISTRICT_QUAL_RE = re.compile(r"([а-яіїєґʼ'a-z\-]{4,}(?:ськ|цьк|зьк))(?:ого|ому|им|ій)?\s+(?:р-н|район|пов|уезд|уїзд)", re.I)


@lru_cache(maxsize=8192)
def canonicalize_toponym(place: str) -> str:
    key = _clean_key(place)
    # Anti-trap (homonym villages across different raions/uyezds): preserve explicit district qualifier
    m_qual = _DISTRICT_QUAL_RE.search(key)
    if key in TOPONYM_ALIASES:
        base = TOPONYM_ALIASES[key]
        return f"{base} ({lineage_fts_index.normalize_slavic(m_qual.group(1))})" if m_qual else base
    for alias, canon in TOPONYM_ALIASES.items():
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", key):
            return f"{canon} ({lineage_fts_index.normalize_slavic(m_qual.group(1))})" if m_qual else canon
    if m_qual:
        tokens = [t for t in key.split() if t not in ("с", "м", "м-ко", "село", "місто", "містечко", "д", "х")]
        head = tokens[0] if tokens else key
        return f"{lineage_fts_index.normalize_slavic(head)} ({lineage_fts_index.normalize_slavic(m_qual.group(1))})"
    return lineage_fts_index.normalize_slavic(key)
    if key in TOPONYM_ALIASES:
        return TOPONYM_ALIASES[key]
    for alias, canon in TOPONYM_ALIASES.items():
        if alias in key:
            return canon
    return lineage_fts_index.normalize_slavic(key)


@lru_cache(maxsize=8192)
def canonicalize_given_name(given: str) -> str:
    key = _clean_key(given)
    first = key.split()[0] if key else ""
    if first in GIVEN_NAME_ALIASES:
        return GIVEN_NAME_ALIASES[first]
    return lineage_fts_index.normalize_slavic(first)


@lru_cache(maxsize=8192)
def jaro_winkler(s1: str, s2: str, prefix_weight: float = 0.1) -> float:
    """Pure-Python Jaro-Winkler string similarity in [0.0, 1.0]."""
    a = lineage_fts_index.normalize_slavic(s1)
    b = lineage_fts_index.normalize_slavic(s2)
    if a == b:
        return 1.0 if a else 0.0
    if not a or not b:
        return 0.0

    la, lb = len(a), len(b)
    match_dist = max(0, max(la, lb) // 2 - 1)
    a_match = [False] * la
    b_match = [False] * lb
    matches = 0

    for i in range(la):
        lo = max(0, i - match_dist)
        hi = min(i + match_dist + 1, lb)
        for j in range(lo, hi):
            if not b_match[j] and a[i] == b[j]:
                a_match[i] = True
                b_match[j] = True
                matches += 1
                break

    if matches == 0:
        return 0.0

    transpositions = 0
    k = 0
    for i in range(la):
        if a_match[i]:
            while not b_match[k]:
                k += 1
            if a[i] != b[k]:
                transpositions += 1
            k += 1

    jaro = (matches / la + matches / lb + (matches - transpositions / 2.0) / matches) / 3.0
    prefix = 0
    for ca, cb in zip(a[:4], b[:4]):
        if ca == cb:
            prefix += 1
        else:
            break
    return round(jaro + prefix * prefix_weight * (1.0 - jaro), 4)



FEMININE_SUFFIXES: tuple[str, ...] = (
    "ська", "цька", "зька", "ская", "цкая", "зкая",
    "ова", "ева", "єва", "ина", "іна", "ына",
    "иха", "іха", "ѣха",
)
PALATAL_UNDO: dict[str, str] = {"ч": "к", "ж": "г", "ш": "х"}
RE_PROTHETIC_I = re.compile(r"^[ій](?=[оаеуі])")


@lru_cache(maxsize=8192)
def strip_slavic_feminine_suffix(surname: str) -> str:
    """Strip common East Slavic feminine surname suffixes with palatalization undo."""
    s = _clean_key(surname)
    for suf in FEMININE_SUFFIXES:
        if s.endswith(suf):
            stem = s[: -len(suf)]
            if len(stem) >= 3:
                if suf in ("иха", "іха", "ѣха") and stem[-1] in PALATAL_UNDO:
                    stem = stem[:-1] + PALATAL_UNDO[stem[-1]]
                return stem
    return s


@lru_cache(maxsize=8192)
def dual_dm_keys(surname: str) -> set[str]:
    """Emit Daitch-Mokotoff codes for raw, feminine-stripped, and prothetic-i-stripped forms.

    Fixes prothetic `і-` mismatch (e.g. `Коваленко` -> 086500 vs `Іосипенко` -> 186570).
    """
    raw = str(surname or "").strip()
    if not raw:
        return set()
    keys: set[str] = set()
    forms = {raw}
    cleaned = _clean_key(raw)
    if cleaned:
        forms.add(cleaned)
        stripped_fem = strip_slavic_feminine_suffix(cleaned)
        if stripped_fem:
            forms.add(stripped_fem)
        no_proth = RE_PROTHETIC_I.sub("", cleaned)
        if no_proth and no_proth != cleaned:
            forms.add(no_proth)
            forms.add(strip_slavic_feminine_suffix(no_proth))
        for base in list(forms):
            for r_suf in ("ов", "ев", "єв", "ів"):
                if len(base) >= 6 and base.endswith(r_suf):
                    forms.add(base[:-len(r_suf)])
    for f in forms:
        if f:
            keys.update(lineage_fts_index.daitch_mokotoff_cyrillic(f))
    return keys


def _patronymic_stem(pat: str) -> str:
    s = _clean_key(pat)
    for suf in ("ович", "евич", "євич", "івна", "ївна", "овна", "евна", "евна", "іч", "ич"):
        if s.endswith(suf) and len(s) - len(suf) >= 3:
            return s[: -len(suf)]
    return s

def check_parent_child_plausibility(
    parent_birth_year: int | None,
    child_birth_year: int | None,
    parent_sex: str | None = None,
    parent_death_year: int | None = None,
) -> list[str]:
    """Check hard biological age bounds for a proposed parent-child link."""
    reasons: list[str] = []
    if parent_birth_year is not None and child_birth_year is not None:
        age = int(child_birth_year) - int(parent_birth_year)
        sex = (parent_sex or "").strip().upper()
        if sex == "F":
            if age < MIN_MATERNAL_AGE or age > MAX_MATERNAL_AGE:
                reasons.append(f"maternal_age_implausible:{age} (allowed {MIN_MATERNAL_AGE}..{MAX_MATERNAL_AGE})")
        elif sex == "M":
            if age < MIN_PATERNAL_AGE:
                reasons.append(f"paternal_age_implausible:{age} (min {MIN_PATERNAL_AGE})")
        else:
            if age < MIN_MATERNAL_AGE:
                reasons.append(f"parent_age_implausible:{age}")
    if parent_death_year is not None and child_birth_year is not None:
        sex = (parent_sex or "").strip().upper()
        grace = 1 if sex == "M" else 0
        if int(child_birth_year) > int(parent_death_year) + grace:
            reasons.append(f"child_born_after_parent_death:{child_birth_year}>{parent_death_year}+{grace}")
    return reasons


def cannot_link_reasons(rec_a: dict[str, Any], rec_b: dict[str, Any]) -> list[str]:
    """Return hard biological/chronological/identity `cannot-link` violations between two person records."""
    reasons: list[str] = []

    sex_a = str(rec_a.get("sex") or "").strip().upper()
    sex_b = str(rec_b.get("sex") or "").strip().upper()
    if sex_a in ("M", "F") and sex_b in ("M", "F") and sex_a != sex_b:
        reasons.append(f"sex_mismatch:{sex_a}!={sex_b}")

    # Conflicting verified parents
    for key in ("father_xref", "mother_xref"):
        pa = str(rec_a.get(key) or "").strip()
        pb = str(rec_b.get(key) or "").strip()
        if pa and pb and pa != pb:
            reasons.append(f"conflicting_verified_{key}:{pa}!={pb}")

    # Combine known birth/death bounds and check all event years
    births = [int(x) for x in (rec_a.get("birth_year"), rec_b.get("birth_year")) if x is not None]
    deaths = [int(x) for x in (rec_a.get("death_year"), rec_b.get("death_year")) if x is not None]
    if len(births) == 2 and abs(births[0] - births[1]) > 10:
        reasons.append(f"birth_year_divergence:{births[0]}_vs_{births[1]}")

    min_birth = max(births) if births else None
    max_death = min(deaths) if deaths else None
    if min_birth is not None and max_death is not None and max_death < min_birth:
        reasons.append(f"death_before_birth:{max_death}<{min_birth}")

    all_events: list[int] = []
    adult_events: list[int] = []
    for r in (rec_a, rec_b):
        for ev in (r.get("event_years") or []):
            if ev is not None:
                all_events.append(int(ev))
        for aev in (r.get("adult_event_years") or []):
            if aev is not None:
                adult_events.append(int(aev))
                all_events.append(int(aev))
    for ev_y in all_events:
        if min_birth is not None and ev_y < min_birth:
            reasons.append(f"event_before_birth:{ev_y}<{min_birth}")
        if max_death is not None and ev_y > max_death + 1:
            reasons.append(f"event_after_death:{ev_y}>{max_death}+1")

    # Cross-century life span guard (catches missing BIRT records spanning > 110 yrs)
    all_life_years = births + deaths + all_events
    if len(all_life_years) >= 2:
        span = max(all_life_years) - min(all_life_years)
        if span > 110:
            reasons.append(f"cross_century_life_span:{min(all_life_years)}..{max(all_life_years)}({span}y>110)")
        if adult_events and (max(all_life_years) - min(adult_events)) > 96:
            reasons.append(
                f"adult_event_span_exceeded:{min(adult_events)}..{max(all_life_years)}({max(all_life_years)-min(adult_events)}y>96)"
            )

    # Hard patronymic conflict guard when both non-null, D-M disjoint, and JW < 0.75
    pat_a = str(rec_a.get("patronymic") or "").strip()
    pat_b = str(rec_b.get("patronymic") or "").strip()
    if pat_a and pat_b:
        p_stem_a, p_stem_b = _patronymic_stem(pat_a), _patronymic_stem(pat_b)
        p_dm_a, p_dm_b = dual_dm_keys(p_stem_a), dual_dm_keys(p_stem_b)
        p_jw = jaro_winkler(p_stem_a, p_stem_b)
        if not (p_dm_a & p_dm_b) and p_jw < 0.75:
            reasons.append(f"patronymic_conflict:{pat_a}!={pat_b}(jw={p_jw:.2f})")

    return reasons


def score_candidate_pair(rec_a: dict[str, Any], rec_b: dict[str, Any]) -> dict[str, Any]:
    """Score two Slavic genealogical records for human review (NEVER auto-merge)."""
    hard_blocks = cannot_link_reasons(rec_a, rec_b)
    if hard_blocks:
        return {
            "cannot_link": True,
            "reasons": hard_blocks,
            "score": 0.0,
            "recommendation": "CANNOT_LINK",
            "signals": {},
        }

    surn_a = str(rec_a.get("surname") or "")
    surn_b = str(rec_b.get("surname") or "")
    stem_a = strip_slavic_feminine_suffix(surn_a)
    stem_b = strip_slavic_feminine_suffix(surn_b)
    surn_jw = max(jaro_winkler(surn_a, surn_b), jaro_winkler(stem_a, stem_b))
    dm_a = dual_dm_keys(surn_a)
    dm_b = dual_dm_keys(surn_b)
    dm_match = bool(dm_a and dm_b and (dm_a & dm_b))

    giv_a = canonicalize_given_name(str(rec_a.get("given") or ""))
    giv_b = canonicalize_given_name(str(rec_b.get("given") or ""))
    giv_jw = 1.0 if (giv_a and giv_a == giv_b) else jaro_winkler(giv_a, giv_b)

    place_a = canonicalize_toponym(str(rec_a.get("place") or ""))
    place_b = canonicalize_toponym(str(rec_b.get("place") or ""))
    place_match = bool(place_a and place_b and place_a == place_b)

    by_a, by_b = rec_a.get("birth_year"), rec_b.get("birth_year")
    if by_a is not None and by_b is not None:
        diff = abs(int(by_a) - int(by_b))
        year_score = max(0.0, 1.0 - diff / 10.0)
    else:
        year_score = None  # Fellegi-Sunter: missing field adds 0.0 bits

    # Fellegi-Sunter log2(m/u) weight accumulation (prior P=0.01 -> -6.629 bits)
    w = math.log2(0.01 / 0.99)
    if surn_a and surn_b:
        if surn_jw >= 0.92:
            w += math.log2(0.92 / 0.015)
        elif dm_match or surn_jw >= 0.80:
            w += math.log2(0.80 / 0.05)
        else:
            w += math.log2(0.08 / 0.935)
    if giv_a and giv_b:
        if giv_jw >= 0.92:
            w += math.log2(0.90 / 0.04)
        elif giv_jw >= 0.78:
            w += math.log2(0.70 / 0.12)
        else:
            w += math.log2(0.10 / 0.84)
    if place_a and place_b:
        w += math.log2(0.85 / 0.10) if place_match else math.log2(0.15 / 0.90)
    if year_score is not None:
        if year_score >= 0.8:
            w += math.log2(0.88 / 0.06)
        elif year_score >= 0.5:
            w += math.log2(0.65 / 0.18)
        else:
            w += math.log2(0.12 / 0.76)

    pat_a = str(rec_a.get("patronymic") or "").strip()
    pat_b = str(rec_b.get("patronymic") or "").strip()
    if pat_a and pat_b:
        p_jw = jaro_winkler(_patronymic_stem(pat_a), _patronymic_stem(pat_b))
        if p_jw >= 0.85:
            w += math.log2(0.90 / 0.05)

    fs_prob = round((2.0 ** w) / (1.0 + (2.0 ** w)), 4)

    # Soft flags (warnings for human review)
    soft_flags: list[str] = []
    all_years = [int(x) for x in (by_a, by_b, rec_a.get("death_year"), rec_b.get("death_year")) if x is not None]
    for r in (rec_a, rec_b):
        for ev in (r.get("event_years") or []):
            if ev is not None:
                all_years.append(int(ev))
    if len(all_years) >= 2 and 95 < (max(all_years) - min(all_years)) <= 110:
        soft_flags.append(f"life_span_warn:{min(all_years)}..{max(all_years)}")
    # Parent-child collision: A's given matches B's patronymic (or vice versa) with 15-45y shift
    if by_a is not None and by_b is not None and 15 <= abs(int(by_a) - int(by_b)) <= 45:
        if (giv_a and pat_b and jaro_winkler(giv_a, _patronymic_stem(pat_b)) >= 0.85) or (
            giv_b and pat_a and jaro_winkler(giv_b, _patronymic_stem(pat_a)) >= 0.85
        ):
            soft_flags.append("parent_child_collision")

    # Village namesake guards (R05): distinct house numbers or conflicting spouses in the same village
    ha = str(rec_a.get("house_number") or "").strip()
    hb = str(rec_b.get("house_number") or "").strip()
    if ha and hb and ha != hb and place_match:
        soft_flags.append(f"house_number_conflict:{ha}!={hb}")
    sa = str(rec_a.get("spouse") or "").strip()
    sb = str(rec_b.get("spouse") or "").strip()
    if sa and sb and jaro_winkler(lineage_fts_index.normalize_slavic(sa), lineage_fts_index.normalize_slavic(sb)) < 0.78:
        soft_flags.append(f"spouse_conflict:{sa}!={sb}")

    score = fs_prob
    if any(f.startswith(("house_number_conflict:", "spouse_conflict:")) for f in soft_flags):
        score = min(score, 0.75)
    if score >= 0.82:
        rec = "REVIEW_HIGH"
    elif score >= 0.62:
        rec = "REVIEW_MEDIUM"
    else:
        rec = "LOW"

    return {
        "cannot_link": False,
        "reasons": [],
        "soft_flags": soft_flags,
        "score": score,
        "fellegi_sunter_llr_bits": round(w, 3),
        "recommendation": rec,
        "signals": {
            "surname_jw": surn_jw,
            "surname_dm_match": dm_match,
            "given_canonical_match": bool(giv_a and giv_a == giv_b),
            "given_jw": giv_jw,
            "place_canonical_match": place_match,
            "year_score": round(year_score, 3) if year_score is not None else None,
        },
    }



def blocking_keys(
    surname: str,
    given: str = "",
    birth_year: int | None = None,
    sex: str = "",
) -> tuple[str, ...]:
    """Generate multi-pass blocking keys to avoid O(N^2) pairwise record linkage."""
    s_norm = strip_slavic_feminine_suffix(surname or "")
    g_norm = canonicalize_given_name(given or "")
    dm = dual_dm_keys(s_norm) if s_norm else ()
    primary_dm = sorted(dm)[0] if dm else (s_norm[:4] if s_norm else "")
    keys: list[str] = []
    decade = f"{(int(birth_year) // 10) * 10}" if birth_year is not None else "unk"
    sx = (sex or "U").upper()[:1]
    if primary_dm:
        keys.append(f"b1:{sx}:{primary_dm}:{decade}")
        if birth_year is not None:
            keys.append(f"b1:{sx}:{primary_dm}:{((int(birth_year) + 5) // 10) * 10}")
    if s_norm and g_norm:
        keys.append(f"b2:{s_norm[:4]}:{g_norm[:3]}")
    elif s_norm:
        keys.append(f"b3:{s_norm[:5]}")
    return tuple(dict.fromkeys(keys))


def generate_candidate_pairs(records: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """Return deduplicated (i, j) index pairs sharing >=1 blocking key (linear-time blocking)."""
    buckets: dict[str, list[int]] = {}
    for idx, rec in enumerate(records):
        for k in blocking_keys(
            rec.get("surname", ""),
            rec.get("given", ""),
            rec.get("birth_year"),
            rec.get("sex", ""),
        ):
            buckets.setdefault(k, []).append(idx)
    pairs: set[tuple[int, int]] = set()
    for idxs in buckets.values():
        n = len(idxs)
        if n < 2 or n > 250:
            continue
        for a in range(n):
            ia = idxs[a]
            for b in range(a + 1, n):
                ib = idxs[b]
                pairs.add((ia, ib) if ia < ib else (ib, ia))
    return sorted(pairs)


try:
    from rapidfuzz import fuzz as _rf_fuzz  # type: ignore[import-not-found]
    from rapidfuzz import process as _rf_process  # type: ignore[import-not-found]
    from rapidfuzz.distance import Levenshtein as _rf_lev  # type: ignore[import-not-found]
    HAS_RAPIDFUZZ = True
except ImportError:
    _rf_fuzz = None
    _rf_process = None
    _rf_lev = None
    HAS_RAPIDFUZZ = False


def _require_strict_int(value: int | None, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be int or None (RapidFuzz 4.0+ strictness), got {type(value).__name__}")
    return value


def rank_name_candidates(
    query: str,
    choices: list[str],
    *,
    score_cutoff: float = 75.0,
    limit: int = 10,
    max_edit_distance: int | None = None,
) -> list[dict[str, Any]]:
    """Rank fuzzy historical Slavic name candidates strictly for human review (auto_merge=False).

    Uses RapidFuzz 4.0+ when installed (enforcing strict int parameters), with a
    deterministic pure-Python jaro_winkler fallback when RapidFuzz is absent.
    """
    limit_i = _require_strict_int(limit, "limit")
    dist_i = _require_strict_int(max_edit_distance, "max_edit_distance")
    q_norm = strip_slavic_feminine_suffix(canonicalize_given_name(_clean_key(query)))
    c_norms = [strip_slavic_feminine_suffix(canonicalize_given_name(_clean_key(c))) for c in choices]

    if HAS_RAPIDFUZZ and _rf_process is not None and _rf_fuzz is not None and _rf_lev is not None:
        if dist_i is not None:
            raw = _rf_process.extract(
                q_norm, c_norms, scorer=_rf_lev.distance, score_cutoff=dist_i, limit=limit_i
            )
            return [
                {
                    "choice": choices[idx],
                    "score": round(100.0 * (1.0 - dist / max(len(q_norm), len(c_norms[idx]), 1)), 2),
                    "index": idx,
                    "match_method": "rapidfuzz_levenshtein",
                    "auto_merge": False,
                }
                for _, dist, idx in raw
            ]
        raw = _rf_process.extract(
            q_norm, c_norms, scorer=_rf_fuzz.WRatio, score_cutoff=float(score_cutoff), limit=limit_i
        )
        return [
            {
                "choice": choices[idx],
                "score": round(float(score), 2),
                "index": idx,
                "match_method": "rapidfuzz_wratio",
                "auto_merge": False,
            }
            for _, score, idx in raw
        ]

    # Deterministic pure-Python fallback using jaro_winkler
    out: list[dict[str, Any]] = []
    for idx, norm in enumerate(c_norms):
        sc = round(100.0 * jaro_winkler(q_norm, norm), 2)
        if sc >= score_cutoff:
            out.append({
                "choice": choices[idx],
                "score": sc,
                "index": idx,
                "match_method": "python_jaro_winkler",
                "auto_merge": False,
            })
    out.sort(key=lambda item: (-item["score"], item["index"]))
    return out[:limit_i] if limit_i is not None else out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("score", help="Score two JSON record files or inline JSON objects")
    ps.add_argument("rec_a", help="JSON string for record A")
    ps.add_argument("rec_b", help="JSON string for record B")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    a = json.loads(args.rec_a)
    b = json.loads(args.rec_b)
    print(json.dumps(score_candidate_pair(a, b), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
