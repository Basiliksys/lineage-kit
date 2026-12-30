#!/usr/bin/env python3
"""Build standalone offline interactive HTML family trees from canonical GEDCOM 5.5.1.

Loads UI from scripts/templates/tree_template.html (Archival Cartography layout,
OBJE media lightbox, clickable Кандидати jump/copy controls, SVG export,
2-pass couple-unit barycenter layout, and fail-closed living-person redaction).
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from gedcom_tools import (  # noqa: E402
    Node,
    collect_living_name_patterns,
    configure_utf8_stdio,
    is_living,
    parse_gedcom,
)

DEFAULT_GEDCOM = REPO_ROOT / "data" / "family.ged"
DEFAULT_EVIDENCE = REPO_ROOT / "data" / "evidence.jsonl"
DEFAULT_CANDIDATES = REPO_ROOT / "data" / "candidates.json"
DEFAULT_TEMPLATE = SCRIPT_DIR / "templates" / "tree_template.html"
DEFAULT_OUT_PRIVATE = REPO_ROOT / "exports" / "family_tree_private.html"
DEFAULT_OUT_PUBLIC = REPO_ROOT / "exports" / "family_tree_public.html"

EVENT_LABELS = {
    "BIRT": "Народження", "CHR": "Хрещення", "BAPM": "Хрещення",
    "RESI": "Проживання", "OCCU": "Рід занять", "CAST": "Стан / верства",
    "RELI": "Віросповідання", "EDUC": "Освіта", "DSCR": "Опис / прикмети",
    "MILT": "Військова служба", "EMIG": "Еміграція", "IMMI": "Імміграція",
    "NATU": "Натуралізація", "DEAT": "Смерть", "BURI": "Поховання",
    "FACT": "Факт", "EVEN": "Подія",
}
FAM_EVENT_LABELS = {"MARR": "Шлюб", "DIV": "Розлучення", "ENGA": "Заручини"}
NAME_TYPE_LABELS = {
    "birth": "При народженні / дівоче", "maiden": "Дівоче",
    "married": "Шлюбне", "aka": "Також відомий як", "immigrant": "Імміграційне",
}
EVIDENCE_GRADE_LABELS = {
    "corroborated": "Підтверджено", "single-source": "1 джерело",
    "hypothesis": "Гіпотеза", "contradicted": "Конфлікт", "family": "Сімейні дані",
}
MONTH_MAP_UA = {
    "JAN": "січ.", "FEB": "лют.", "MAR": "бер.", "APR": "квіт.",
    "MAY": "трав.", "JUN": "черв.", "JUL": "лип.", "AUG": "серп.",
    "SEP": "вер.", "OCT": "жовт.", "NOV": "лист.", "DEC": "груд.",
}
MONTH_NUM = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
YEAR_RE = re.compile(r"\b(\d{3,4})\b")
DATE_DMY_RE = re.compile(r"^(\d{1,2})\s+([A-Z]{3})\s+(\d{3,4}(?:/\d{2,4})?)$")
DATE_MY_RE = re.compile(r"^([A-Z]{3})\s+(\d{3,4}(?:/\d{2,4})?)$")


def child_first(node: Node, tag: str) -> Node | None:
    return next((ch for ch in node.children if ch.tag == tag), None)


def child_val(node: Node, tag: str) -> str:
    ch = child_first(node, tag)
    return ch.value.strip() if ch else ""


def resolve_text(node: Node) -> str:
    parts = [node.value] if node.value else []
    for ch in node.children:
        if ch.tag == "CONT":
            parts.append("\n" + ch.value)
        elif ch.tag == "CONC":
            parts.append(ch.value)
    return "".join(parts).strip()


def resolve_note(node: Node, notes_by_xref: dict[str, str]) -> str:
    val = node.value.strip()
    if val.startswith("@") and val.endswith("@") and val in notes_by_xref:
        return notes_by_xref[val]
    return resolve_text(node)


def extract_year(date_str: str) -> str:
    m = YEAR_RE.search(date_str or "")
    return m.group(1) if m else ""


def parse_gedcom_sort_date(raw: str) -> tuple[int, int, int] | None:
    s = (raw or "").strip().upper()
    if not s:
        return None
    for prefix in ("@#DJULIAN@", "@#DGREGORIAN@"):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
            break
    for mod in ("ABT ", "CAL ", "EST ", "BEF ", "AFT "):
        if s.startswith(mod):
            s = s[len(mod):].strip()
            break
    m = DATE_DMY_RE.match(s)
    if m:
        day, mon, year = m.groups()
        return (int(year.split("/")[0]), MONTH_NUM.get(mon, 0), int(day))
    m2 = DATE_MY_RE.match(s)
    if m2:
        mon, year = m2.groups()
        return (int(year.split("/")[0]), MONTH_NUM.get(mon, 0), 0)
    m3 = YEAR_RE.search(s)
    if m3:
        return (int(m3.group(1)), 0, 0)
    return None


def sort_person_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def _key(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int, int, int, int]:
        idx, ev = item
        tag = ev.get("tag", "")
        dt_tuple = parse_gedcom_sort_date(ev.get("date_raw", ""))
        if tag == "BIRT":
            y, m, d = dt_tuple or (0, 0, 0)
            return (0, 0, y, m, d, idx)
        if tag in ("CHR", "BAPM"):
            y, m, d = dt_tuple or (0, 0, 0)
            return (1, 0, y, m, d, idx)
        if tag == "DEAT":
            y, m, d = dt_tuple or (9999, 12, 31)
            return (3, 0, y, m, d, idx)
        if tag == "BURI":
            y, m, d = dt_tuple or (9999, 12, 31)
            return (4, 0, y, m, d, idx)
        if dt_tuple is not None:
            y, m, d = dt_tuple
            return (2, 0, y, m, d, idx)
        return (2, 1, 9999, 12, 31, idx)

    return [ev for _, ev in sorted(enumerate(events), key=_key)]


def format_date_ua(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    cal_suffix = ""
    up = s.upper()
    if up.startswith("@#DJULIAN@"):
        up = up[len("@#DJULIAN@"):].strip()
        cal_suffix = " (ст. ст.)"
    elif up.startswith("@#DGREGORIAN@"):
        up = up[len("@#DGREGORIAN@"):].strip()
    prefix = ""
    for mod, ua in (("ABT ", "бл. "), ("CAL ", "розраховано "), ("EST ", "орієнтовно "), ("BEF ", "до "), ("AFT ", "після ")):
        if up.startswith(mod):
            prefix = ua
            up = up[len(mod):].strip()
            break
    m = DATE_DMY_RE.match(up)
    if m:
        day, mon, year = m.groups()
        return f"{prefix}{int(day)} {MONTH_MAP_UA.get(mon, mon)} {year}{cal_suffix}"
    m2 = DATE_MY_RE.match(up)
    if m2:
        mon, year = m2.groups()
        return f"{prefix}{MONTH_MAP_UA.get(mon, mon)} {year}{cal_suffix}"
    return s


def parse_name_display(raw: str) -> str:
    return " ".join((raw or "").replace("/", " ").split())


def make_initials(given: str, surname: str, full: str) -> str:
    g_tok = given.split()[0] if given.split() else ""
    s_tok = surname.split()[0] if surname.split() else ""
    if not g_tok and not s_tok:
        parts = full.split()
        g_tok = parts[0] if parts else ""
        s_tok = parts[-1] if len(parts) >= 2 else ""
    return ((g_tok[0].upper() if g_tok else "") + (s_tok[0].upper() if s_tok else "")) or "?"


def extract_sources(node: Node, sources_by_xref: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for ch in node.children:
        if ch.tag != "SOUR":
            continue
        ref = ch.value.strip()
        page = child_val(ch, "PAGE")
        note = " ".join(resolve_text(n) for n in ch.children if n.tag == "NOTE")
        if ref.startswith("@") and ref.endswith("@") and ref in sources_by_xref:
            meta = sources_by_xref[ref]
            out.append({"id": ref, "title": meta["title"], "author": meta.get("author", ""), "page": page, "note": note})
        else:
            out.append({"id": "", "title": ref or child_val(ch, "TITL"), "author": "", "page": page, "note": note})
    return out


def compute_branches(root_id: str, fam_by_id: dict[str, dict[str, Any]], indi_ids: set[str]) -> dict[str, str]:
    branches: dict[str, str] = {}
    if not root_id or root_id not in indi_ids:
        return {iid: "other" for iid in indi_ids}
    branches[root_id] = "self"

    def bfs_ancestors(start_id: str, label: str) -> None:
        q: deque[str] = deque([start_id])
        while q:
            cur = q.popleft()
            if cur in branches:
                continue
            branches[cur] = label
            for fam in fam_by_id.values():
                if cur in fam["children"]:
                    if fam["husb"] and fam["husb"] not in branches:
                        q.append(fam["husb"])
                    if fam["wife"] and fam["wife"] not in branches:
                        q.append(fam["wife"])

    for fam in (f for f in fam_by_id.values() if root_id in f["children"]):
        if fam["husb"]:
            bfs_ancestors(fam["husb"], "paternal")
        if fam["wife"]:
            bfs_ancestors(fam["wife"], "maternal")

    changed = True
    while changed:
        changed = False
        for fam in fam_by_id.values():
            h, w = fam["husb"], fam["wife"]
            bh, bw = branches.get(h), branches.get(w)
            if bh in ("paternal", "maternal") and w and w not in branches:
                branches[w] = bh
                changed = True
            elif bw in ("paternal", "maternal") and h and h not in branches:
                branches[h] = bw
                changed = True
            for cid in fam["children"]:
                if cid not in branches and (bh in ("paternal", "maternal") or bw in ("paternal", "maternal")):
                    branches[cid] = bh if bh in ("paternal", "maternal") else bw  # type: ignore[assignment]
                    changed = True

    for iid in indi_ids:
        branches.setdefault(iid, "other")
    return branches


def load_jsonl_file(path: Path | None) -> list[dict[str, Any]]:
    if not path or not path.is_file():
        return []
    return [json.loads(line) for raw in path.read_text(encoding="utf-8").splitlines() if (line := raw.strip())]


def load_candidates_file(path: Path | None) -> dict[str, Any]:
    if not path or not path.is_file():
        return {"version": 1, "candidates": [], "rejected_matches": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("candidates", [])
    data.setdefault("rejected_matches", [])
    return data


def detect_evidence_grade(notes: list[str], sources: list[dict[str, str]]) -> str:
    blob = " ".join(notes).lower()
    if "evidence: corroborated" in blob or "evidence: strongly-corroborated" in blob:
        return "corroborated"
    if "evidence: contradicted" in blob:
        return "contradicted"
    if "evidence: single-source" in blob or sources:
        return "single-source"
    if "evidence: hypothesis" in blob:
        return "hypothesis"
    return "family"


def _scrub(text: str, pattern: re.Pattern[str] | None) -> str:
    return pattern.sub("[Жива особа]", text) if (text and pattern is not None) else text


def build_tree_data(
    gedcom_path: Path,
    include_living: bool = False,
    root_id: str | None = None,
    cutoff_years: int = 105,
    title: str = "Родовід",
    evidence_path: Path | None = None,
    candidates_path: Path | None = None,
) -> dict[str, Any]:
    records, errors = parse_gedcom(gedcom_path)
    if errors:
        raise ValueError(f"GEDCOM parse errors ({len(errors)}): {errors[0]}")

    notes_by_xref: dict[str, str] = {}
    sources_by_xref: dict[str, dict[str, str]] = {}
    obje_by_xref: dict[str, dict[str, str]] = {}
    indi_nodes: dict[str, Node] = {}
    fam_nodes: dict[str, Node] = {}
    for rec in records:
        if not rec.xref:
            continue
        if rec.tag == "NOTE":
            notes_by_xref[rec.xref] = resolve_text(rec)
        elif rec.tag == "SOUR":
            sources_by_xref[rec.xref] = {"title": child_val(rec, "TITL") or rec.xref, "author": child_val(rec, "AUTH")}
        elif rec.tag == "OBJE":
            obje_by_xref[rec.xref] = {"file": child_val(rec, "FILE"), "title": child_val(rec, "TITL")}
        elif rec.tag == "INDI":
            indi_nodes[rec.xref] = rec
        elif rec.tag == "FAM":
            fam_nodes[rec.xref] = rec

    current_year = dt.date.today().year
    redact_living = not include_living
    living_ids = {iid for iid, inode in indi_nodes.items() if is_living(inode, current_year, cutoff_years)}
    scrub_pattern = collect_living_name_patterns(records, living_ids) if redact_living else None

    families: list[dict[str, Any]] = []
    fam_by_id: dict[str, dict[str, Any]] = {}
    for fid, fnode in fam_nodes.items():
        husb = child_val(fnode, "HUSB") or None
        wife = child_val(fnode, "WIFE") or None
        children = [c.value.strip() for c in fnode.children if c.tag == "CHIL" and c.value.strip()]
        has_living_spouse = (husb in living_ids) or (wife in living_ids)
        fam_events: list[dict[str, Any]] = []
        if include_living or not has_living_spouse:
            for ch in fnode.children:
                if ch.tag in FAM_EVENT_LABELS:
                    date_raw = child_val(ch, "DATE")
                    fam_events.append({
                        "tag": ch.tag, "label": FAM_EVENT_LABELS[ch.tag],
                        "date_raw": date_raw, "date": format_date_ua(date_raw),
                        "year": extract_year(date_raw), "place": child_val(ch, "PLAC"),
                        "notes": [_scrub(resolve_note(n, notes_by_xref), scrub_pattern) for n in ch.children if n.tag == "NOTE"],
                        "sources": extract_sources(ch, sources_by_xref),
                    })
        fam_obj = {
            "id": fid,
            "husb": husb if husb in indi_nodes else None,
            "wife": wife if wife in indi_nodes else None,
            "children": [c for c in children if c in indi_nodes],
            "events": fam_events,
        }
        families.append(fam_obj)
        fam_by_id[fid] = fam_obj

    chosen_root = root_id if (root_id and root_id in indi_nodes) else ("@I1@" if "@I1@" in indi_nodes else next(iter(indi_nodes), ""))
    branches = compute_branches(chosen_root, fam_by_id, set(indi_nodes.keys()))

    people: list[dict[str, Any]] = []
    for iid, inode in indi_nodes.items():
        living = iid in living_ids
        sex = child_val(inode, "SEX") or "U"
        famc = [c.value.strip() for c in inode.children if c.tag == "FAMC" and c.value.strip() in fam_by_id]
        fams = [c.value.strip() for c in inode.children if c.tag == "FAMS" and c.value.strip() in fam_by_id]

        parents: list[str] = []
        siblings: list[str] = []
        for fid in famc:
            fam = fam_by_id[fid]
            if fam["husb"]:
                parents.append(fam["husb"])
            if fam["wife"]:
                parents.append(fam["wife"])
            for cid in fam["children"]:
                if cid != iid and cid not in siblings:
                    siblings.append(cid)
        spouses: list[str] = []
        children_ids: list[str] = []
        for fid in fams:
            fam = fam_by_id[fid]
            if fam["husb"] and fam["husb"] != iid and fam["husb"] not in spouses:
                spouses.append(fam["husb"])
            if fam["wife"] and fam["wife"] != iid and fam["wife"] not in spouses:
                spouses.append(fam["wife"])
            for cid in fam["children"]:
                if cid not in children_ids:
                    children_ids.append(cid)

        if living and redact_living:
            people.append({
                "id": iid, "name": "Жива особа (приховано)", "initials": "·", "names": [],
                "maiden_surname": "", "sex": sex, "living": True, "redacted": True,
                "branch": branches.get(iid, "other"), "birth_year": "", "death_year": "",
                "primary_place": "", "primary_occupation": "", "evidence_grade": "family", "evidence_label": "",
                "events": [], "notes": [], "sources": [], "media": [],
                "famc": famc, "fams": fams, "parents": parents, "spouses": spouses,
                "children": children_ids, "siblings": siblings, "raw_gedcom": "",
            })
            continue

        names: list[dict[str, str]] = []
        maiden_surname = ""
        for nnode in inode.children:
            if nnode.tag != "NAME":
                continue
            ntype = child_val(nnode, "TYPE").lower()
            surn = child_val(nnode, "SURN")
            givn = child_val(nnode, "GIVN")
            if not surn and "/" in nnode.value:
                m_s = re.search(r"/([^/]+)/", nnode.value)
                surn = m_s.group(1).strip() if m_s else ""
            names.append({
                "full": parse_name_display(nnode.value), "given": givn, "surname": surn,
                "type": ntype, "type_label": NAME_TYPE_LABELS.get(ntype, ntype or "Основне"),
            })
            if ntype in ("birth", "maiden") and not maiden_surname and surn:
                maiden_surname = surn

        primary_name = names[0]["full"] if names else iid
        primary_givn = names[0]["given"] if names else ""
        primary_surn = names[0]["surname"] if names else ""
        maiden_hint = maiden_surname if (sex == "F" and any(n["type"] == "married" for n in names)) else ""

        events: list[dict[str, Any]] = []
        birth_year = death_year = birth_place = death_place = resi_place = ""
        for ch in inode.children:
            if ch.tag not in EVENT_LABELS:
                continue
            date_raw, place, ev_type = child_val(ch, "DATE"), child_val(ch, "PLAC"), child_val(ch, "TYPE")
            yr = extract_year(date_raw)
            if ch.tag == "BIRT":
                birth_year, birth_place = birth_year or yr, birth_place or place
            elif ch.tag == "DEAT":
                death_year, death_place = death_year or yr, death_place or place
            elif ch.tag == "RESI" and not resi_place:
                resi_place = place
            events.append({
                "tag": ch.tag, "label": ev_type if (ch.tag == "EVEN" and ev_type) else EVENT_LABELS[ch.tag],
                "value": _scrub(ch.value.strip() if ch.value.strip().upper() != "Y" else "", scrub_pattern),
                "date_raw": date_raw, "date": format_date_ua(date_raw), "year": yr,
                "place": place, "addr": child_val(ch, "ADDR"), "cause": child_val(ch, "CAUS"),
                "notes": [n for n in (_scrub(resolve_note(n, notes_by_xref), scrub_pattern) for n in ch.children if n.tag == "NOTE") if n],
                "sources": extract_sources(ch, sources_by_xref),
            })
        for fid in fams:
            fam = fam_by_id[fid]
            other_id = fam["wife"] if fam["husb"] == iid else fam["husb"]
            for fev in fam["events"]:
                events.append({**fev, "family_id": fid, "spouse_id": other_id or ""})
        events = sort_person_events(events)

        notes = [n for n in (_scrub(resolve_note(n, notes_by_xref), scrub_pattern) for n in inode.children if n.tag == "NOTE") if n]
        sources = extract_sources(inode, sources_by_xref)
        media: list[dict[str, str]] = []
        for mnode in inode.children:
            if mnode.tag != "OBJE":
                continue
            ref = mnode.value.strip()
            entry = dict(obje_by_xref[ref]) if ref in obje_by_xref else ({"file": f, "title": child_val(mnode, "TITL")} if (f := child_val(mnode, "FILE")) else None)
            if entry:
                fp = entry["file"].replace("\\", "/").lstrip("./")
                if fp.startswith("scans/"):
                    entry["file"] = "../" + fp
                media.append(entry)

        raw_gedcom = _scrub("\n".join(inode.to_lines()), scrub_pattern)
        ev_grade = detect_evidence_grade(notes, sources)
        occ_val = next((e["value"] for e in events if e["tag"] == "OCCU" and e["value"]), "")
        if not occ_val:
            occ_val = next((e["value"] for e in events if e["tag"] == "CAST" and e["value"]), "")
        people.append({
            "id": iid, "name": primary_name, "initials": make_initials(primary_givn, primary_surn, primary_name),
            "names": names, "maiden_surname": maiden_hint, "sex": sex, "living": living, "redacted": False,
            "branch": branches.get(iid, "other"), "birth_year": birth_year, "death_year": death_year,
            "primary_place": birth_place or resi_place or death_place,
            "primary_occupation": occ_val,
            "evidence_grade": ev_grade, "evidence_label": EVIDENCE_GRADE_LABELS.get(ev_grade, "Сімейні дані"),
            "events": events, "notes": notes, "sources": sources, "media": media,
            "famc": famc, "fams": fams, "parents": parents, "spouses": spouses,
            "children": children_ids, "siblings": siblings, "raw_gedcom": raw_gedcom,
        })

    private_candidates: list[dict[str, Any]] = []
    private_rejected: list[dict[str, Any]] = []
    evidence_map: dict[str, dict[str, Any]] = {}
    if include_living:
        c_data = load_candidates_file(candidates_path or DEFAULT_CANDIDATES)
        private_candidates = [c for c in c_data["candidates"] if c.get("status") not in ("promoted", "rejected-match")]
        private_rejected = c_data["rejected_matches"]
        for ev in load_jsonl_file(evidence_path or DEFAULT_EVIDENCE):
            if ev.get("id"):
                evidence_map[ev["id"]] = ev

    return {
        "title": title, "generated_at": dt.date.today().isoformat(),
        "root_id": chosen_root, "privacy_redacted": redact_living,
        "stats": {
            "people": len(people), "families": len(families),
            "living_redacted": sum(1 for p in people if p["redacted"]),
            "candidates": len(private_candidates),
        },
        "people": people, "families": families,
        "candidates": private_candidates, "rejected_matches": private_rejected,
        "evidence_map": evidence_map,
    }


def _verify_public_isolation(gedcom_path: Path, html_text: str, cutoff_years: int) -> None:
    records, _ = parse_gedcom(gedcom_path)
    current_year = dt.date.today().year
    living_ids = {r.xref for r in records if r.tag == "INDI" and r.xref and is_living(r, current_year, cutoff_years)}
    pattern = collect_living_name_patterns(records, living_ids)
    if pattern and pattern.search(html_text):
        raise ValueError("Privacy isolation check FAILED: living-person name pattern found in public HTML output.")
    m = re.search(r'<script id="tree-data" type="application/json">(.*?)</script>', html_text, re.S)
    if m:
        payload = json.loads(m.group(1).replace(r"<\/", "</"))
        if payload.get("candidates") or payload.get("evidence_map") or payload.get("rejected_matches"):
            raise ValueError("Privacy isolation check FAILED: staging data present in public JSON payload.")


def render_html(data: dict[str, Any], template_path: Path = DEFAULT_TEMPLATE) -> str:
    tpl = template_path.read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    edition_label = "Публічна редакція" if data["privacy_redacted"] else "Приватний архів"
    edition_class = "badge-public" if data["privacy_redacted"] else "badge-private"
    cand_btn = "" if data["privacy_redacted"] else (
        '<button class="action-btn cand-ledger-btn" id="desk-cand-btn" type="button" data-view="candidates" '
        'title="Архівна черга непідв\'язаних кандидатів (клавіша 7)">'
        '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><use href="#ev-archival"/></svg>'
        '<span>Кандидати</span>'
        f'<span class="cand-count-pill" id="desk-cand-count">{data["stats"]["candidates"]}</span>'
        '</button>'
    )
    cand_view = "" if data["privacy_redacted"] else '<div id="candidates-view" class="candidates-view"><div id="candidates-wrap" class="candidates-wrap"></div></div>'
    return (
        tpl.replace("__PAGE_TITLE__", html.escape(data["title"]))
        .replace("__EDITION_CLASS__", edition_class)
        .replace("__EDITION_LABEL__", edition_label)
        .replace("__CAND_BTN__", cand_btn)
        .replace("__CAND_VIEW__", cand_view)
        .replace("__TREE_PAYLOAD__", payload)
    )


def write_tree(
    gedcom_path: Path,
    out_path: Path,
    include_living: bool,
    root_id: str | None,
    cutoff_years: int,
    title: str,
    evidence_path: Path | None = None,
    candidates_path: Path | None = None,
    template_path: Path = DEFAULT_TEMPLATE,
) -> dict[str, Any]:
    data = build_tree_data(gedcom_path, include_living, root_id, cutoff_years, title, evidence_path, candidates_path)
    html_text = render_html(data, template_path=template_path)
    if not include_living:
        _verify_public_isolation(gedcom_path, html_text, cutoff_years)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")
    return data


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Generate interactive offline HTML family tree from GEDCOM 5.5.1")
    parser.add_argument("--gedcom", type=Path, default=DEFAULT_GEDCOM)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    parser.add_argument("--include-living", action="store_true")
    parser.add_argument("--root", default="@I1@")
    parser.add_argument("--cutoff-years", type=int, default=105)
    parser.add_argument("--title", default="Родовід")
    args = parser.parse_args()

    if not args.gedcom.is_file():
        print(f"ERROR: GEDCOM file not found: {args.gedcom}", file=sys.stderr)
        return 1
    if args.out is not None:
        data = write_tree(args.gedcom, args.out, args.include_living, args.root, args.cutoff_years, args.title, args.evidence, args.candidates)
        mode = "PRIVATE" if args.include_living else "PUBLIC-REDACTED"
        print(f"BUILT [{mode}]: {args.out} ({data['stats']['people']} INDI, {data['stats']['families']} FAM, {data['stats']['living_redacted']} redacted)")
        return 0

    d_priv = write_tree(args.gedcom, DEFAULT_OUT_PRIVATE, True, args.root, args.cutoff_years, args.title, args.evidence, args.candidates)
    d_pub = write_tree(args.gedcom, DEFAULT_OUT_PUBLIC, False, args.root, args.cutoff_years, args.title, args.evidence, args.candidates)
    print(f"BUILT [PRIVATE]: {DEFAULT_OUT_PRIVATE} ({d_priv['stats']['people']} INDI, {d_priv['stats']['families']} FAM, 0 redacted)")
    print(f"BUILT [PUBLIC-REDACTED]: {DEFAULT_OUT_PUBLIC} ({d_pub['stats']['people']} INDI, {d_pub['stats']['families']} FAM, {d_pub['stats']['living_redacted']} redacted)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
