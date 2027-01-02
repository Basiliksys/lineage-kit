#!/usr/bin/env python3
"""Zero-dependency SQLite FTS5 local search index for Lineage Kit (Sprint 2).

Features:
- NFKC + Latin->Cyrillic homoglyph folding (`a->а`, `c->с`, `e->е`, `i->и`, `o->о`,
  `p->р`, `x->х`, `k->к`, `m->м`, `t->т`) + pre-1918 & Ukrainian orthographic
  normalization (`ѣ->е`, `ѳ->ф`, `ѵ->и`, `і/ї->и`, `є->е`, `ґ->г`, `ё->е`, strip
  trailing `ъ`/`ь`).
- Dual FTS5 tables: primary `docs_fts` (`unicode61 remove_diacritics 2`) plus
  secondary `docs_trigram` (`trigram`) substring fallback for OCR/damaged tokens
  (`len >= 3`) when `unicode61` returns 0 hits.
- Branching 6-digit Daitch-Mokotoff Soundex (`dm_codes` column) for Slavic surname
  phonetic recall (`Коваленко`/`Коваленков`, `Мельник`/`Мельниченко`, `Шевчук`/`Шевчуков`).
- Incremental rebuild via SHA-256 fingerprint & atomic SQLite DB swap.
"""

from __future__ import annotations

import argparse
from functools import lru_cache
import hashlib
import json
import os
import re
from contextlib import closing
import sqlite3
import sys
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import quote

# Latin-to-Cyrillic homoglyph + pre-1918 & Ukrainian orthographic folding
NORM_TABLE = str.maketrans({
    "ł": "l", "Ł": "l",
    # Pre-1918 & Ukrainian -> unified Cyrillic
    "ѣ": "е",
    "і": "и",
    "ї": "и",
    "є": "е",
    "ґ": "г",
    "ё": "е",
    "ѳ": "ф",
    "ѵ": "и",
    "э": "е",
    # Common Latin homoglyphs in archival OCR/transcriptions
    "a": "а",
    "c": "с",
    "e": "е",
    "i": "и",
    "o": "о",
    "p": "р",
    "x": "х",
    "k": "к",
    "m": "м",
    "t": "т",
})

# Cyrillic -> ASCII transliteration table for Daitch-Mokotoff Soundex
CYR_TO_LATIN: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "ґ": "g", "д": "d", "е": "e",
    "є": "ye", "ё": "e", "ж": "zh", "з": "z", "и": "i", "і": "i", "ї": "yi",
    "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e",
    "ю": "yu", "я": "ya", "ѣ": "e", "ѳ": "f", "ѵ": "i",
}

# Compact Daitch-Mokotoff coding rules: (prefix, start_codes, before_vowel_codes, other_codes)
# Each slot is a tuple of branching digit strings ("" means drop).
DM_RULES: list[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = [
    ("shch", ("2",), ("4",), ("4",)),
    ("sch", ("4",), ("4",), ("4",)),
    ("tch", ("4",), ("4",), ("4",)),
    ("dzh", ("4",), ("4",), ("4",)),
    ("kh", ("5",), ("5",), ("5",)),
    ("ch", ("5", "4"), ("5", "4"), ("5", "4")),
    ("sh", ("4",), ("4",), ("4",)),
    ("zh", ("4",), ("4",), ("4",)),
    ("ts", ("4",), ("4",), ("4",)),
    ("tz", ("4",), ("4",), ("4",)),
    ("dz", ("4",), ("4",), ("4",)),
    ("ye", ("1",), ("",), ("",)),
    ("yi", ("1",), ("",), ("",)),
    ("yu", ("1",), ("",), ("",)),
    ("ya", ("1",), ("",), ("",)),
    ("a", ("0",), ("",), ("",)),
    ("e", ("0",), ("",), ("",)),
    ("i", ("0",), ("",), ("",)),
    ("o", ("0",), ("",), ("",)),
    ("u", ("0",), ("",), ("",)),
    ("y", ("1",), ("",), ("",)),
    ("b", ("7",), ("7",), ("7",)),
    ("c", ("5", "4"), ("5", "4"), ("5", "4")),
    ("d", ("3",), ("3",), ("3",)),
    ("f", ("7",), ("7",), ("7",)),
    ("g", ("5",), ("5",), ("5",)),
    ("h", ("5",), ("5",), ("",)),
    ("j", ("1", "4"), ("", "4"), ("", "4")),
    ("k", ("5",), ("5",), ("5",)),
    ("l", ("8",), ("8",), ("8",)),
    ("m", ("6",), ("6",), ("6",)),
    ("n", ("6",), ("6",), ("6",)),
    ("p", ("7",), ("7",), ("7",)),
    ("q", ("5",), ("5",), ("5",)),
    ("r", ("9",), ("9",), ("9",)),
    ("s", ("4",), ("4",), ("4",)),
    ("t", ("3",), ("3",), ("3",)),
    ("v", ("7",), ("7",), ("7",)),
    ("w", ("7",), ("7",), ("7",)),
    ("x", ("5",), ("54",), ("54",)),
    ("z", ("4",), ("4",), ("4",)),
]
DM_VOWELS = set("aeiouy")


@lru_cache(maxsize=8192)
def normalize_slavic(text: str) -> str:
    """Fold NFKC, Latin homoglyphs, pre-1918 & Ukrainian/Russian orthographic variants."""
    nfkc = unicodedata.normalize("NFKC", text or "")
    low = nfkc.casefold().translate(NORM_TABLE)
    low = re.sub(r"['’ʼ`]", "", low)
    low = re.sub(r"[ъь]\b", "", low)
    low = re.sub(r"[^\w\s-]", " ", low)
    return " ".join(low.split())


@lru_cache(maxsize=8192)
def daitch_mokotoff_cyrillic(word: str) -> list[str]:
    """Compute branching 6-digit Daitch-Mokotoff Soundex codes for a Cyrillic/Latin token."""
    cleaned = "".join(ch for ch in unicodedata.normalize("NFKC", word or "").casefold() if ch.isalpha())
    if not cleaned:
        return []
    lat = "".join(CYR_TO_LATIN.get(ch, ch if "a" <= ch <= "z" else "") for ch in cleaned)
    if not lat:
        return []

    branches: list[tuple[str, str]] = [("", "")]  # (digits, prev_code)
    pos = 0
    n = len(lat)
    while pos < n:
        matched = False
        for pref, c_start, c_vowel, c_other in DM_RULES:
            if lat.startswith(pref, pos):
                nxt = pos + len(pref)
                if pos == 0:
                    opts = c_start
                elif nxt < n and lat[nxt] in DM_VOWELS:
                    opts = c_vowel
                else:
                    opts = c_other
                new_branches: list[tuple[str, str]] = []
                for digits, prev in branches:
                    for code in opts:
                        if not code:
                            new_branches.append((digits, ""))
                        elif code != prev:
                            new_branches.append((digits + code, code))
                        else:
                            new_branches.append((digits, prev))
                # Cap branching explosion
                branches = list(dict.fromkeys(new_branches))[:8]
                pos = nxt
                matched = True
                break
        if not matched:
            pos += 1

    codes = sorted({(d + "000000")[:6] for d, _ in branches if d})
    return codes


def dm_tokens_for_text(text: str) -> str:
    """Extract unique 6-digit Daitch-Mokotoff codes for alpha words (len >= 3) in text."""
    seen: set[str] = set()
    for tok in re.findall(r"[А-Яа-яЁёІіЇїЄєҐґѢѣѲѳѴѵA-Za-z]{3,}", text or ""):
        for code in daitch_mokotoff_cyrillic(tok):
            seen.add(code)
    return " ".join(sorted(seen))


def compute_sources_fingerprint(data_dir: Path) -> str:
    h = hashlib.sha256()
    h.update(b"schema_v3_dual_fts_dm_inbox|")
    for name in ("evidence.jsonl", "candidates.json", "promoted_candidates_archive.jsonl", "frontier_queue.json", "research_log.md", "gazetteer_and_variants.md"):
        fp = data_dir / name
        if fp.is_file():
            st = fp.stat()
            h.update(f"{name}:{st.st_size}:{st.st_mtime_ns}|".encode("utf-8"))
    inbox_dir = data_dir.parent / "inbox"
    if inbox_dir.is_dir():
        for fname in ("findings.md", "findings_archive.md"):
            for fmd in sorted(inbox_dir.glob(f"*/{fname}")):
                if fmd.is_file():
                    st = fmd.stat()
                    h.update(f"inbox/{fmd.parent.name}/{fname}:{st.st_size}:{st.st_mtime_ns}|".encode("utf-8"))
    return h.hexdigest()[:16]


def iter_records(data_dir: Path) -> list[tuple[str, str, str, str, str]]:
    """Yield (doc_type, doc_id, title, body, meta_json) tuples from Lineage Kit data/."""
    rows: list[tuple[str, str, str, str, str]] = []

    ev_path = data_dir / "evidence.jsonl"
    if ev_path.is_file():
        for raw in ev_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw.strip():
                continue
            try:
                e = json.loads(raw)
            except json.JSONDecodeError:
                continue
            eid = str(e.get("id") or "")
            title = f"{e.get('repository', '')} | {e.get('citation', '')}".strip(" |")
            body = " ".join(
                str(e.get(k) or "")
                for k in ("verbatim_quote", "notes", "date_old_style", "date_new_style", "url_or_scan")
            ).strip()
            meta = json.dumps(
                {
                    "source_form": e.get("source_form"),
                    "info_quality": e.get("info_quality"),
                    "utility": e.get("utility"),
                    "date_old_style": e.get("date_old_style"),
                    "url_or_scan": e.get("url_or_scan"),
                },
                ensure_ascii=False,
            )
            rows.append(("evidence", eid, title, body, meta))

    cand_path = data_dir / "candidates.json"
    if cand_path.is_file():
        cands = json.loads(cand_path.read_text(encoding="utf-8", errors="replace")).get("candidates", [])
        for c in cands:
            cid = str(c.get("id") or "")
            prop = c.get("proposed") or {}
            title = f"{c.get('kind', '')} | {prop.get('name', '')} | {c.get('branch', '')}".strip(" |")
            body = f"{json.dumps(prop, ensure_ascii=False)} {c.get('notes', '')}"
            meta = json.dumps(
                {
                    "status": c.get("status"),
                    "verdict": (c.get("gate_result") or {}).get("verdict"),
                    "evidence_ids": c.get("evidence_ids"),
                    "promoted_xref": c.get("promoted_xref"),
                },
                ensure_ascii=False,
            )
            rows.append(("candidate", cid, title, body, meta))

    prom_arch = data_dir / "promoted_candidates_archive.jsonl"
    if prom_arch.is_file():
        for raw in prom_arch.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw.strip():
                continue
            try:
                c = json.loads(raw)
            except json.JSONDecodeError:
                continue
            cid = str(c.get("id") or "")
            prop = c.get("proposed") or {}
            title = f"{c.get('kind', '')} | {prop.get('name', '')} | {c.get('branch', '')}".strip(" |")
            body = f"{json.dumps(prop, ensure_ascii=False)} {c.get('notes', '')}"
            meta = json.dumps(
                {
                    "status": c.get("status"),
                    "verdict": (c.get("gate_result") or {}).get("verdict"),
                    "evidence_ids": c.get("evidence_ids"),
                    "promoted_xref": c.get("promoted_xref"),
                },
                ensure_ascii=False,
            )
            rows.append(("candidate", cid, title, body, meta))

    fq_path = data_dir / "frontier_queue.json"
    if fq_path.is_file():
        fq = json.loads(fq_path.read_text(encoding="utf-8", errors="replace"))
        for lead in fq.get("leads", []):
            lid = str(lead.get("id") or "")
            title = f"{lead.get('place', '')} | {', '.join(lead.get('surnames') or [])}"
            body = f"{lead.get('repository', '')} {lead.get('collection', '')} {lead.get('next_step', '')}"
            meta = json.dumps({"status": lead.get("status"), "tier": lead.get("tier"), "branch": lead.get("branch")}, ensure_ascii=False)
            rows.append(("lead", lid, title, body, meta))
        for idx, sc in enumerate(fq.get("checked_scopes", []), 1):
            sid = f"SCOPE-{idx:03d}"
            title = f"{sc.get('repo', '')} | {sc.get('collection', '')} ({sc.get('years', '')})"
            body = f"{sc.get('query', '')} {sc.get('hits', '')} {sc.get('roles', '')}"
            meta = json.dumps({"status": sc.get("status"), "lead_id": sc.get("lead_id"), "date": sc.get("date")}, ensure_ascii=False)
            rows.append(("scope", sid, title, body, meta))

    for md_name, dtype in (("research_log.md", "log"), ("gazetteer_and_variants.md", "gazetteer")):
        md_path = data_dir / md_name
        if md_path.is_file():
            text = md_path.read_text(encoding="utf-8", errors="replace")
            sections = re.split(r"(?=^#{1,3}\s+)", text, flags=re.M)
            for idx, sec in enumerate(sections, 1):
                sec = sec.strip()
                if not sec:
                    continue
                first_line = sec.splitlines()[0].lstrip("# ").strip()
                rows.append((dtype, f"{dtype.upper()}-{idx:03d}", first_line, sec[:2500], json.dumps({"file": md_name})))

    inbox_dir = data_dir.parent / "inbox"
    if inbox_dir.is_dir():
        for fname in ("findings.md", "findings_archive.md"):
            for fmd in sorted(inbox_dir.glob(f"*/{fname}")):
                if not fmd.is_file():
                    continue
                chat_name = fmd.parent.name
                text = fmd.read_text(encoding="utf-8", errors="replace")
                sections = re.split(r"(?=^##\s+)", text, flags=re.M)
                prefix = "arch" if fname == "findings_archive.md" else "s"
                for idx, sec in enumerate(sections, 1):
                    sec = sec.strip()
                    if len(sec) < 40:
                        continue
                    heading = sec.splitlines()[0].lstrip("# ").strip()[:120]
                    rows.append((
                        "inbox_finding",
                        f"{chat_name}#{prefix}{idx}",
                        f"{chat_name}: {heading}",
                        sec[:2500],
                        json.dumps({"file": f"inbox/{chat_name}/{fname}", "chat": chat_name}, ensure_ascii=False),
                    ))
    return rows



def _atomic_replace(src: Path, dst: Path, retries: int = 8) -> None:
    """Windows NTFS-safe os.replace with exponential backoff on transient Defender/AV PermissionError."""
    delay = 0.02
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


def build_index(data_dir: Path, db_path: Path, force: bool = False) -> dict[str, Any]:
    fp = compute_sources_fingerprint(data_dir)
    if not force and db_path.is_file():
        try:
            with closing(sqlite3.connect(str(db_path))) as con:
                row = con.execute("SELECT value FROM meta WHERE key='fingerprint'").fetchone()
            if row and row[0] == fp:
                return {"rebuilt": False, "fingerprint": fp, "db": str(db_path)}
        except sqlite3.Error:
            pass

    t0 = time.perf_counter()
    rows = iter_records(data_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{db_path.name}.", suffix=".tmp", dir=str(db_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    has_trigram = False
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(str(tmp_path))
        con.execute("PRAGMA journal_mode = WAL;")
        con.execute("PRAGMA synchronous = NORMAL;")
        con.execute("PRAGMA temp_store = MEMORY;")
        con.execute("PRAGMA cache_size = -64000;")
        con.execute("PRAGMA busy_timeout = 5000;")
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute(
            """
            CREATE VIRTUAL TABLE docs_fts USING fts5(
                doc_type UNINDEXED,
                doc_id UNINDEXED,
                title,
                body,
                norm_text,
                dm_codes,
                meta_json UNINDEXED,
                tokenize='unicode61 remove_diacritics 2',
                prefix='2 3'
            )
            """
        )
        tri_tok = "trigram remove_diacritics 1" if sqlite3.sqlite_version_info >= (3, 45, 0) else "trigram"
        try:
            con.execute(
                f"""
                CREATE VIRTUAL TABLE docs_trigram USING fts5(
                    doc_type UNINDEXED,
                    doc_id UNINDEXED,
                    title UNINDEXED,
                    body UNINDEXED,
                    norm_text,
                    meta_json UNINDEXED,
                    tokenize='{tri_tok}'
                )
                """
            )
            has_trigram = True
        except sqlite3.OperationalError:
            has_trigram = False

        enriched = [
            (dt, did, title, body, normalize_slavic(f"{title} {body}"), dm_tokens_for_text(f"{title} {body}"), meta)
            for dt, did, title, body, meta in rows
        ]
        con.executemany(
            "INSERT INTO docs_fts (doc_type, doc_id, title, body, norm_text, dm_codes, meta_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            enriched,
        )
        if has_trigram:
            con.executemany(
                "INSERT INTO docs_trigram (doc_type, doc_id, title, body, norm_text, meta_json) VALUES (?, ?, ?, ?, ?, ?)",
                [(dt, did, title, body, nt, meta) for dt, did, title, body, nt, _dm, meta in enriched],
            )
        con.execute("INSERT INTO meta (key, value) VALUES ('fingerprint', ?)", (fp,))
        con.execute("INSERT INTO meta (key, value) VALUES ('has_trigram', ?)", ("1" if has_trigram else "0",))
        con.execute("INSERT INTO docs_fts(docs_fts) VALUES('optimize')")
        if has_trigram:
            con.execute("INSERT INTO docs_trigram(docs_trigram) VALUES('optimize')")
        con.execute("PRAGMA optimize;")
        con.commit()
        con.close()
        con = None
        cached = _RO_CONN_CACHE.pop(str(db_path.resolve()), None)
        if cached is not None:
            try:
                cached[1].close()
            except sqlite3.Error:
                pass
        _atomic_replace(tmp_path, db_path)
    except Exception:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return {
        "rebuilt": True,
        "fingerprint": fp,
        "records_indexed": len(rows),
        "has_trigram": has_trigram,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "db_bytes": db_path.stat().st_size,
    }



MAX_FTS5_QUERY_CHARS = 512
RE_FTS5_SAFE_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁёІіЇїЄєҐґ]+")


def sanitize_fts5_tokens(query: str, min_len: int = 2) -> list[str]:
    """Safely tokenize and sanitize arbitrary user input for FTS5 MATCH.

    Neutralizes FTS5 syntax injection (hyphens, dots, colons, parentheses,
    unmatched quotes, and reserved operators AND/OR/NOT/NEAR) and caps length <= 512.
    """
    clipped = (query or "")[:MAX_FTS5_QUERY_CHARS]
    norm = normalize_slavic(clipped)
    raw_tokens = RE_FTS5_SAFE_TOKEN.findall(norm)
    return [t.replace('"', '""') for t in raw_tokens if len(t) >= min_len]


_RO_CONN_CACHE: dict[str, tuple[tuple[int, int], sqlite3.Connection]] = {}


def connect_readonly(db_path: Path, timeout: float = 5.0) -> sqlite3.Connection:
    """Open SQLite FTS5 index strictly read-only via percent-encoded URI + PRAGMA query_only."""
    resolved = db_path.resolve()
    uri_path = quote(resolved.as_posix(), safe="/:")
    uri = f"file:{uri_path}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=timeout)
    con.execute("PRAGMA query_only = ON;")
    con.execute("PRAGMA temp_store = MEMORY;")
    con.execute("PRAGMA cache_size = -64000;")
    con.execute("PRAGMA busy_timeout = 5000;")
    return con


def close_cached_connections() -> None:
    """Close all cached read-only SQLite connections and clear the cache."""
    for _, con in list(_RO_CONN_CACHE.values()):
        try:
            con.close()
        except sqlite3.Error:
            pass
    _RO_CONN_CACHE.clear()


def _get_cached_readonly(db_path: Path) -> sqlite3.Connection:
    """Reuse warm read-only connection, auto-invalidating on (mtime_ns, size) change."""
    resolved = db_path.resolve()
    st = resolved.stat()
    sig = (st.st_mtime_ns, st.st_size)
    key = str(resolved)
    cached = _RO_CONN_CACHE.get(key)
    if cached is not None and cached[0] == sig:
        return cached[1]
    if cached is not None:
        try:
            cached[1].close()
        except sqlite3.Error:
            pass
    con = connect_readonly(resolved)
    _RO_CONN_CACHE[key] = (sig, con)
    return con


def search_index(
    db_path: Path,
    query: str,
    doc_type: str | None = None,
    limit: int = 8,
    offset: int = 0,
    phonetic_fallback: bool = True,
) -> list[dict[str, Any]]:
    norm_q = normalize_slavic((query or "")[:MAX_FTS5_QUERY_CHARS])
    tokens = sanitize_fts5_tokens(query, min_len=2)
    if not tokens:
        return []
    fts_expr = " AND ".join(f'norm_text:"{t}"*' for t in tokens)

    is_tmp_db = db_path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    con = connect_readonly(db_path) if is_tmp_db else _get_cached_readonly(db_path)
    try:
        sql = (
            "SELECT doc_type, doc_id, title, snippet(docs_fts, 3, '[', ']', '...', 28), meta_json, "
            "bm25(docs_fts, 0.0, 0.0, 10.0, 2.0, 1.0, 0.5, 0.0) AS score "
            "FROM docs_fts WHERE docs_fts MATCH ? "
        )
        params: list[Any] = [fts_expr]
        if doc_type:
            sql += "AND doc_type = ? "
            params.append(doc_type)
        sql += "ORDER BY score LIMIT ? OFFSET ?"
        params.extend([limit, max(0, int(offset))])

        hits = [
            {
                "type": r[0],
                "id": r[1],
                "title": r[2],
                "snippet": r[3],
                "meta": json.loads(r[4]) if r[4] else {},
                "score": round(float(r[5]), 3),
                "match_mode": "unicode61",
            }
            for r in con.execute(sql, params).fetchall()
        ]

        # Fallback 1: Trigram substring search (for OCR-damaged / mid-word fragments >=3 chars)
        if not hits and len(norm_q) >= 3:
            has_tri = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs_trigram'").fetchone()
            if has_tri:
                tri_tokens = [t for t in tokens if len(t) >= 3]
                if tri_tokens:
                    tri_expr = " AND ".join(f'norm_text:"{t}"' for t in tri_tokens)
                    tsql = (
                        "SELECT doc_type, doc_id, title, substr(body, 1, 220), meta_json, bm25(docs_trigram) "
                        "FROM docs_trigram WHERE docs_trigram MATCH ? "
                    )
                    tparams: list[Any] = [tri_expr]
                    if doc_type:
                        tsql += "AND doc_type = ? "
                        tparams.append(doc_type)
                    tsql += "ORDER BY bm25(docs_trigram) LIMIT ? OFFSET ?"
                    tparams.extend([limit, max(0, int(offset))])
                    hits = [
                        {
                            "type": r[0],
                            "id": r[1],
                            "title": r[2],
                            "snippet": r[3],
                            "meta": json.loads(r[4]) if r[4] else {},
                            "score": round(float(r[5]), 3),
                            "match_mode": "trigram",
                        }
                        for r in con.execute(tsql, tparams).fetchall()
                    ]

        # Fallback 2: Daitch-Mokotoff Soundex phonetic fallback for Slavic surname variants
        if not hits and phonetic_fallback:
            dm_q = dm_tokens_for_text(query).split()
            if dm_q:
                dm_expr = " OR ".join(f'dm_codes:"{code}"' for code in dm_q[:6])
                dsql = (
                    "SELECT doc_type, doc_id, title, substr(body, 1, 220), meta_json, bm25(docs_fts) "
                    "FROM docs_fts WHERE docs_fts MATCH ? "
                )
                dparams: list[Any] = [dm_expr]
                if doc_type:
                    dsql += "AND doc_type = ? "
                    dparams.append(doc_type)
                dsql += "ORDER BY bm25(docs_fts) LIMIT ? OFFSET ?"
                dparams.extend([limit, max(0, int(offset))])
                hits = [
                    {
                        "type": r[0],
                        "id": r[1],
                        "title": r[2],
                        "snippet": r[3],
                        "meta": json.loads(r[4]) if r[4] else {},
                        "score": round(float(r[5]), 3),
                        "match_mode": "daitch_mokotoff",
                    }
                    for r in con.execute(dsql, dparams).fetchall()
                ]
        return hits
    finally:
        if is_tmp_db:
            try:
                con.close()
            except sqlite3.Error:
                pass
        else:
            pass  # Cached read-only connection stays warm until DB (mtime_ns, size) changes


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("build", help="Build or refresh SQLite FTS5 index from data/")
    pb.add_argument("--data-dir", type=Path, default=Path(os.environ.get("LINEAGE_DATA_DIR", "data")) if (Path(os.environ.get("LINEAGE_DATA_DIR", "data")) / "family.ged").is_file() else Path("sample_data"))
    pb.add_argument("--db", type=Path, default=Path("data/cache/lineage_fts.db"))
    pb.add_argument("--force", action="store_true")

    ps = sub.add_parser("search", help="Query local FTS5 index and return compact JSON snippets")
    ps.add_argument("query", help="Search query (surname, village, archive, year)")
    ps.add_argument("--data-dir", type=Path, default=Path(os.environ.get("LINEAGE_DATA_DIR", "data")) if (Path(os.environ.get("LINEAGE_DATA_DIR", "data")) / "family.ged").is_file() else Path("sample_data"))
    ps.add_argument("--db", type=Path, default=Path("data/cache/lineage_fts.db"))
    ps.add_argument("--type", choices=("evidence", "candidate", "lead", "scope", "log", "gazetteer"))
    ps.add_argument("--limit", type=int, default=8)
    ps.add_argument("--offset", type=int, default=0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "build":
        info = build_index(args.data_dir, args.db, force=args.force)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    build_index(args.data_dir, args.db, force=False)
    t0 = time.perf_counter()
    hits = search_index(args.db, args.query, doc_type=args.type, limit=args.limit, offset=args.offset)
    out = {
        "query": args.query,
        "hits": len(hits),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "results": hits,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
