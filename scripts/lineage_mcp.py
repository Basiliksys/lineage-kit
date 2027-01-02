#!/usr/bin/env python3
"""Read-only JSON-RPC 2.0 MCP server for Lineage Kit (OpenCode V2 + Antigravity).

Sprint 2–6 upgrades:
- MCP 2025-06-18 protocol negotiation with read-only annotations, outputSchema, and structuredContent.
- `detail`: `"concise"` (default) or `"detailed"` + opaque base64 cursor pagination (`nextCursor`).
- agy-fast inspired patterns (Sprint 6):
  1. `MAX_INLINE_BYTES = 8800` (8.8 KB UTF-8 inline cap so MCP hosts never spill responses to disk).
  2. `batch_get_persons` composite tool (fetch up to 20 GEDCOM individuals in 1 round-trip).
  3. `session_snapshot` tool + `--session-snapshot` CLI mode (sub-50 ms, <= 1.5 KB SessionStart hook).
- Strictly --readonly: zero mutations to family.ged, evidence.jsonl, candidates.json.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import audit_health  # noqa: E402
import lineage_fts_index  # noqa: E402

SERVER_INFO = {"name": "lineage-kit-readonly-mcp", "version": "2.1.0"}
PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_VERSIONS: tuple[str, ...] = ("2025-06-18", "2025-03-26", "2024-11-05")
__lazy_modules__ = ["subprocess", "difflib"]
MAX_INLINE_BYTES = 8800
MAX_STDIN_LINE_BYTES = 1_048_576
MAX_SNAPSHOT_BYTES = 1500



_WIN_RESERVED_NAMES = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in ("1", "2", "3", "4", "5", "6", "7", "8", "9", "¹", "²", "³")}
    | {f"LPT{i}" for i in ("1", "2", "3", "4", "5", "6", "7", "8", "9", "¹", "²", "³")}
)


def safe_resolve_under(base_dir: Path, rel_path: str) -> Path:
    """Resolve rel_path strictly inside base_dir with Windows NTFS & traversal guards."""
    if (
        not rel_path
        or "\x00" in rel_path
        or rel_path.startswith(("\\", "//", "/"))
        or re.match(r"^[A-Za-z]:", rel_path)
    ):
        raise ValueError("Invalid relative path")
    for seg in re.split(r"[/\\]+", rel_path):
        if not seg:
            continue
        if seg in (".", ".."):
            if seg == "..":
                raise ValueError(f"Path traversal blocked: {rel_path}")
            continue
        if seg.endswith((" ", ".")) or ":" in seg or any(ord(c) < 32 for c in seg):
            raise ValueError(f"Unsafe NTFS path segment: {seg!r}")
        stem = seg.split(".", 1)[0].rstrip(" .").upper()
        if stem in _WIN_RESERVED_NAMES:
            raise ValueError(f"Reserved Windows device name blocked: {seg!r}")
    norm_segs = [s.lower() for s in re.split(r"[/\\]+", rel_path) if s and s != "."]
    if any(s in (".git", "backups") or s == ".env" or s.startswith(".env.") or s == "lineage.config.json" or s.endswith((".key", ".pem", ".local.json")) for s in norm_segs):
        raise ValueError(f"Sensitive file blocked by MCP privacy policy: {rel_path}")
    root = base_dir.resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Path traversal blocked: {rel_path}")
    return target


def encode_cursor(offset: int) -> str:
    raw = json.dumps({"o": max(0, int(offset))}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        obj = json.loads(raw.decode("utf-8"))
        return max(0, int(obj.get("o", 0)))
    except Exception:
        return 0



_KEEP_EMPTY_KEYS = frozenset({"hits", "persons", "leads", "cited_evidence", "targets", "anomalies", "error", "events", "names", "sources", "families", "missing_evidence_ids", "attention_queue"})


def _prune_empty(obj: Any) -> Any:
    """Strip empty string / None dict entries to minimize Antigravity MCP token consumption."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if v is None or v == "":
                if k in _KEEP_EMPTY_KEYS:
                    out[k] = v
                continue
            pv = _prune_empty(v)
            if pv == [] and k not in _KEEP_EMPTY_KEYS:
                continue
            out[k] = pv
        return out
    if isinstance(obj, list):
        return [_prune_empty(x) for x in obj]
    return obj

def cap_inline_payload(payload: dict[str, Any], max_bytes: int = MAX_INLINE_BYTES) -> dict[str, Any]:
    """Prune empty fields and ensure UTF-8 JSON size stays <= max_bytes (8.8 KB default)."""
    payload = _prune_empty(payload)
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) <= max_bytes:
        return payload

    capped = dict(payload)
    capped["inline_capped"] = True
    capped["inline_cap_bytes"] = max_bytes

    # Progressively trim list-valued fields from the tail until within budget
    list_keys = [k for k in ("hits", "persons", "leads", "cited_evidence", "notes", "events") if isinstance(capped.get(k), list)]
    for key in list_keys:
        items = list(capped[key])
        while items and len(json.dumps(capped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > max_bytes:
            items.pop()
            capped[key] = items
            capped["truncated_items"] = True

    # Final hard safety fallback if a single field (e.g., verbatim quote) is huge
    if len(json.dumps(capped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > max_bytes:
        for k, v in list(capped.items()):
            if isinstance(v, str) and len(v) > 400:
                capped[k] = v[:380] + "…"
                capped["truncated_items"] = True
    return capped


TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "search_evidence",
        "description": "FTS5 search over evidence, candidates, leads, scopes (8.8KB cap).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Cyrillic/surname/village/fond query."},
                "doc_type": {"type": "string", "enum": ["evidence", "candidate", "lead", "scope"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 8},
                "detail": {"type": "string", "enum": ["concise", "detailed"], "default": "concise"},
                "cursor": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_person_card",
        "description": "Structured card for one GEDCOM INDI (@I12@ or I12).",
        "inputSchema": {
            "type": "object",
            "properties": {"indi_id": {"type": "string"}},
            "required": ["indi_id"],
        },
    },
    {
        "name": "batch_get_persons",
        "description": "Fetch up to 20 GEDCOM INDI cards in 1 call (8.8KB cap).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "indi_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20},
                "include_notes": {"type": "boolean", "default": False},
            },
            "required": ["indi_ids"],
        },
    },
    {
        "name": "list_frontier_leads",
        "description": "Active frontier leads without checked_scopes bloat (8.8KB cap).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10},
                "detail": {"type": "string", "enum": ["concise", "detailed"], "default": "concise"},
                "cursor": {"type": "string"},
            },
        },
    },
    {
        "name": "get_audit_summary",
        "description": "Deterministic health, GEDCOM 5.5.1 provenance, and PII audit.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "build_audit_packet",
        "description": "Minimal audit packet for one candidate ID + cited evidence.",
        "inputSchema": {
            "type": "object",
            "properties": {"candidate_id": {"type": "string"}},
            "required": ["candidate_id"],
        },
    },
    {
        "name": "session_snapshot",
        "description": "Fast <=1.5KB workspace snapshot (counts, top-3 leads, git branch).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_brick_wall_dossier",
        "description": "ROI-ranked archival brick walls and chronology anomalies.",
        "inputSchema": {
            "type": "object",
            "properties": {"top_n": {"type": "integer", "minimum": 1, "maximum": 15, "default": 5}},
            "additionalProperties": False,
        },
    },
]


class LineageReadOnlyService:
    def __init__(self, data_dir: Path, repo_root: Path, db_path: Path, redact_living: bool = False, cutoff_years: int = 105) -> None:
        resolved_data = data_dir
        if not (resolved_data / "family.ged").is_file() and (repo_root / "sample_data" / "family.ged").is_file() and data_dir == Path("data"):
            resolved_data = repo_root / "sample_data"
        self.data_dir = resolved_data
        self.repo_root = repo_root
        self.db_path = db_path
        self.redact_living = redact_living or (os.environ.get("LINEAGE_MCP_REDACT_LIVING") == "1")
        self.cutoff_years = max(105, int(cutoff_years))
        self._text_cache: dict[Path, tuple[tuple[int, int], str]] = {}
        self._json_cache: dict[Path, tuple[tuple[int, int], Any]] = {}
        self._living_cache: tuple[tuple[int, int], tuple[set[str], Any]] | None = None
        self._ensure_index()

    def _stat_sig(self, path: Path) -> tuple[int, int]:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)

    def _read_text_cached(self, path: Path) -> str:
        sig = self._stat_sig(path)
        hit = self._text_cache.get(path)
        if hit is not None and hit[0] == sig:
            return hit[1]
        txt = path.read_text(encoding="utf-8", errors="replace")
        self._text_cache[path] = (sig, txt)
        return txt

    def _read_json_cached(self, path: Path) -> Any:
        sig = self._stat_sig(path)
        hit = self._json_cache.get(path)
        if hit is not None and hit[0] == sig:
            return hit[1]
        obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        self._json_cache[path] = (sig, obj)
        return obj

    def _get_living_guard(self) -> tuple[set[str], Any]:
        ged = self.data_dir / "family.ged"
        if not self.redact_living or not ged.is_file():
            return set(), None
        sig = self._stat_sig(ged)
        if self._living_cache is not None and self._living_cache[0] == sig:
            return self._living_cache[1]
        import datetime as _dt
        import gedcom_tools as _gt
        recs, _ = _gt.parse_gedcom(ged)
        cur_yr = _dt.date.today().year
        liv_ids = {r.xref for r in recs if r.tag == "INDI" and r.xref and _gt.is_living(r, cur_yr, self.cutoff_years)}
        res = (liv_ids, _gt.collect_living_name_patterns(recs, liv_ids))
        self._living_cache = (sig, res)
        return res

    def _scrub_obj(self, obj: Any, liv_ids: set[str], pat: Any) -> Any:
        if isinstance(obj, dict):
            xref = obj.get("xref")
            if isinstance(xref, str) and xref in liv_ids:
                return {"xref": xref, "names": ["[LIVING / REDACTED]"], "redacted": True}
            return {k: self._scrub_obj(v, liv_ids, pat) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._scrub_obj(x, liv_ids, pat) for x in obj]
        if isinstance(obj, str) and pat is not None:
            return pat.sub("[REDACTED]", obj)
        return obj

    def _ensure_index(self) -> None:
        lineage_fts_index.build_index(self.data_dir, self.db_path, force=False)

    def _parse_person_from_text(self, txt: str, indi_id: str, include_notes: bool = True) -> dict[str, Any]:
        xref = indi_id.strip()
        if not xref.startswith("@"):
            xref = f"@{xref}@"
        m = re.search(rf"(^0 {re.escape(xref)} INDI\b.*?)(?=^0 |\Z)", txt, re.M | re.S)
        if not m:
            return {"xref": xref, "error": f"INDI {xref} not found"}
        blk = m.group(1).strip()
        names = re.findall(r"^1 NAME (.+)$", blk, re.M)
        sex_m = re.search(r"^1 SEX (\S+)", blk, re.M)
        sours = sorted(set(re.findall(r"^[12] SOUR (@S\d+@)", blk, re.M)))
        fams = re.findall(r"^1 (FAM[CS]) (@F\d+@)", blk, re.M)
        notes = re.findall(r"^1 NOTE (.+)$", blk, re.M) if include_notes else []
        events: list[dict[str, str]] = []
        for em in re.finditer(r"^1 (BIRT|CHR|DEAT|BURI|MARR|RESI|CENS)\b(.*?)(?=^1 |\Z)", blk, re.M | re.S):
            sub = em.group(2)
            dm = re.search(r"^2 DATE (.+)$", sub, re.M)
            pm = re.search(r"^2 PLAC (.+)$", sub, re.M)
            events.append({
                "tag": em.group(1),
                "date": dm.group(1).strip() if dm else "",
                "place": pm.group(1).strip() if pm else "",
            })
        card: dict[str, Any] = {
            "xref": xref,
            "names": names,
            "sex": sex_m.group(1) if sex_m else "",
            "events": events,
            "families": [{"role": r, "fam": f} for r, f in fams],
            "sources": sours,
        }
        if include_notes:
            card["notes"] = [n[:300] for n in notes]
        return card

    def search_evidence(
        self,
        query: str,
        doc_type: str | None = None,
        limit: int = 8,
        detail: str = "concise",
        cursor: str | None = None,
    ) -> dict[str, Any]:
        self._ensure_index()
        lim = max(1, min(25, int(limit)))
        offset = decode_cursor(cursor)
        raw_hits = lineage_fts_index.search_index(self.db_path, query, doc_type=doc_type, limit=lim + 1, offset=offset)
        has_more = len(raw_hits) > lim
        page_hits = raw_hits[:lim]
        if detail != "detailed":
            page_hits = [
                {
                    "type": h["type"],
                    "id": h["id"],
                    "title": h["title"][:120],
                    "snippet": h["snippet"][:180],
                    "match_mode": h.get("match_mode", "unicode61"),
                }
                for h in page_hits
            ]
        out: dict[str, Any] = {
            "query": query,
            "detail": detail,
            "count": len(page_hits),
            "hits": page_hits,
        }
        if has_more:
            out["nextCursor"] = encode_cursor(offset + lim)
        return cap_inline_payload(out)

    def get_person_card(self, indi_id: str) -> dict[str, Any]:
        ged_path = self.data_dir / "family.ged"
        if not ged_path.is_file():
            return {"error": "family.ged not found"}
        txt = self._read_text_cached(ged_path)
        return cap_inline_payload(self._parse_person_from_text(txt, indi_id, include_notes=True))

    def batch_get_persons(self, indi_ids: list[str], include_notes: bool = False) -> dict[str, Any]:
        ged_path = self.data_dir / "family.ged"
        if not ged_path.is_file():
            return {"error": "family.ged not found"}
        txt = self._read_text_cached(ged_path)
        seen: set[str] = set()
        persons: list[dict[str, Any]] = []
        for raw_id in indi_ids[:20]:
            norm = str(raw_id).strip()
            if not norm:
                continue
            key = norm if norm.startswith("@") else f"@{norm}@"
            if key in seen:
                continue
            seen.add(key)
            persons.append(self._parse_person_from_text(txt, key, include_notes=include_notes))
        return cap_inline_payload({
            "requested": len(seen),
            "returned": len(persons),
            "persons": persons,
        })

    def list_frontier_leads(
        self,
        status: str = "all",
        limit: int = 10,
        detail: str = "concise",
        cursor: str | None = None,
    ) -> dict[str, Any]:
        fq_path = self.data_dir / "frontier_queue.json"
        if not fq_path.is_file():
            return {"error": "frontier_queue.json not found"}
        fq = self._read_json_cached(fq_path)
        leads = fq.get("leads", [])
        if status and status.lower() != "all":
            leads = [l for l in leads if str(l.get("status", "")).lower() == status.lower()]
        lim = max(1, min(30, int(limit)))
        offset = decode_cursor(cursor)
        page = leads[offset : offset + lim]
        has_more = (offset + lim) < len(leads)
        if detail != "detailed":
            page = [
                {
                    "id": l.get("id"),
                    "branch": l.get("branch"),
                    "place": l.get("place"),
                    "surnames": l.get("surnames"),
                    "status": l.get("status"),
                    "tier": l.get("tier"),
                }
                for l in page
            ]
        out: dict[str, Any] = {
            "detail": detail,
            "total_leads_matching": len(leads),
            "checked_scopes_omitted_count": len(fq.get("checked_scopes", [])),
            "leads": page,
            "attention_queue": fq.get("attention_queue", []),
        }
        if has_more:
            out["nextCursor"] = encode_cursor(offset + lim)
        return cap_inline_payload(out)

    def get_audit_summary(self) -> dict[str, Any]:
        return cap_inline_payload(audit_health.run_audit(self.data_dir, self.repo_root))

    def build_audit_packet(self, candidate_id: str) -> dict[str, Any]:
        cand_path = self.data_dir / "candidates.json"
        ev_path = self.data_dir / "evidence.jsonl"
        if not cand_path.is_file():
            return {"error": "candidates.json not found"}
        cands = self._read_json_cached(cand_path).get("candidates", [])
        target = next((c for c in cands if str(c.get("id")) == candidate_id), None)
        if not target:
            return {"error": f"Candidate {candidate_id} not found"}
        wanted_eids = set(target.get("evidence_ids") or [])
        cited_evidence: list[dict[str, Any]] = []
        if ev_path.is_file() and wanted_eids:
            for line in self._read_text_cached(ev_path).splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("id") in wanted_eids:
                    cited_evidence.append({
                        "id": rec.get("id"),
                        "repository": rec.get("repository"),
                        "citation": rec.get("citation"),
                        "date_old_style": rec.get("date_old_style"),
                        "source_form": rec.get("source_form"),
                        "info_quality": rec.get("info_quality"),
                        "verbatim_quote": rec.get("verbatim_quote"),
                        "url_or_scan": rec.get("url_or_scan"),
                    })
        return cap_inline_payload({
            "packet_type": "antigravity_tier3_audit_packet",
            "candidate": target,
            "cited_evidence": cited_evidence,
            "missing_evidence_ids": sorted(wanted_eids - {e["id"] for e in cited_evidence}),
        })

    def session_snapshot(self) -> dict[str, Any]:
        """Fast <= 1.5 KB SessionStart workspace snapshot inspired by agy-fast."""
        counts: dict[str, int] = {"indi": 0, "fam": 0, "evidence": 0, "candidates_open": 0, "candidates_total": 0}
        ged_path = self.data_dir / "family.ged"
        if ged_path.is_file():
            gtxt = self._read_text_cached(ged_path)
            counts["indi"] = len(re.findall(r"^0 @I\d+@ INDI\b", gtxt, re.M))
            counts["fam"] = len(re.findall(r"^0 @F\d+@ FAM\b", gtxt, re.M))
        ev_path = self.data_dir / "evidence.jsonl"
        if ev_path.is_file():
            counts["evidence"] = sum(1 for ln in self._read_text_cached(ev_path).splitlines() if ln.strip())
        cand_path = self.data_dir / "candidates.json"
        if cand_path.is_file():
            cands = self._read_json_cached(cand_path).get("candidates", [])
            counts["candidates_total"] = len(cands)
            counts["candidates_open"] = sum(1 for c in cands if c.get("status") not in ("promoted", "rejected-match"))

        top_leads: list[dict[str, Any]] = []
        fq_path = self.data_dir / "frontier_queue.json"
        if fq_path.is_file():
            fq = self._read_json_cached(fq_path)
            for l in fq.get("leads", [])[:3]:
                top_leads.append({
                    "id": l.get("id"),
                    "branch": l.get("branch"),
                    "place": str(l.get("place") or "")[:60],
                    "status": l.get("status"),
                })

        git_branch = ""
        try:
            r = subprocess.run(
                ["git", "-C", str(self.repo_root), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, timeout=1.5,
            )
            if r.returncode == 0:
                git_branch = r.stdout.strip()
        except Exception:
            pass

        snap = {
            "snapshot_type": "lineage_session_start",
            "git_branch": git_branch or "n/a",
            "counts": counts,
            "top_leads": top_leads,
            "guardrails": ["No apply_edits on data/*; use batch_get_persons/search_evidence"],
        }
        try:
            import self_improve_engine as _sie
            _pb = self.data_dir / 'lessons' / 'lessons_playbook.jsonl'
            if not _pb.is_file():
                _pb = Path(__file__).resolve().parent / 'lessons' / 'lessons_playbook.jsonl'
            if _pb.is_file():
                _v = [r for r in _sie.load_playbook(_pb) if r.get('status') == 'VERIFIED_RULE']
                snap['active_lessons'] = {'verified': len(_v), 'ids': [r['id'] for r in _v[:8]]}
        except Exception:
            pass
        return cap_inline_payload(snap, max_bytes=MAX_SNAPSHOT_BYTES)

    def get_brick_wall_dossier(self, top_n: int = 5) -> dict[str, Any]:
        import archive_dossier_builder as adb
        ged = self.data_dir / "family.ged"
        if not ged.is_file():
            ged = self.repo_root / "family.ged"
        if not ged.is_file():
            return {"error": "family.ged not found", "targets": []}
        dossier = adb.build_dossier_payload(ged, top_n=max(1, min(15, int(top_n))))
        return cap_inline_payload({
            "source_file": dossier["source_file"],
            "summary": dossier["summary"],
            "anomalies": dossier["anomalies"][:5],
            "targets": dossier["targets"],
        })

    def dispatch(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        res = self._dispatch_raw(tool_name, arguments)
        if self.redact_living:
            liv_ids, pat = self._get_living_guard()
            if liv_ids or pat is not None:
                res = self._scrub_obj(res, liv_ids, pat)
        return res

    def _dispatch_raw(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "search_evidence":
            return self.search_evidence(
                query=str(arguments["query"]),
                doc_type=arguments.get("doc_type"),
                limit=int(arguments.get("limit", 8)),
                detail=str(arguments.get("detail", "concise")),
                cursor=arguments.get("cursor"),
            )
        if tool_name == "get_person_card":
            return self.get_person_card(str(arguments["indi_id"]))
        if tool_name == "batch_get_persons":
            return self.batch_get_persons(
                indi_ids=list(arguments["indi_ids"]),
                include_notes=bool(arguments.get("include_notes", False)),
            )
        if tool_name == "list_frontier_leads":
            return self.list_frontier_leads(
                status=str(arguments.get("status", "all")),
                limit=int(arguments.get("limit", 10)),
                detail=str(arguments.get("detail", "concise")),
                cursor=arguments.get("cursor"),
            )
        if tool_name == "get_audit_summary":
            return self.get_audit_summary()
        if tool_name == "build_audit_packet":
            return self.build_audit_packet(str(arguments["candidate_id"]))
        if tool_name == "session_snapshot":
            return self.session_snapshot()
        if tool_name == "get_brick_wall_dossier":
            return self.get_brick_wall_dossier(int(arguments.get("top_n", 5)))
        raise KeyError(f"Unknown or disallowed tool (readonly server): {tool_name}")


def handle_rpc(req: Any, svc: LineageReadOnlyService) -> dict[str, Any] | None:
    # MCP 2025-06-18 explicitly removed JSON-RPC batch arrays and requires dict objects
    if isinstance(req, list):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: JSON-RPC batching is not supported in MCP 2025-06-18"},
        }
    if not isinstance(req, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    has_id = "id" in req
    req_id = req.get("id")
    if has_id and (isinstance(req_id, bool) or not isinstance(req_id, (str, int, type(None)))):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: bad id type"}}
    if req.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": req_id if has_id else None, "error": {"code": -32600, "message": "Invalid Request: jsonrpc must be '2.0'"}}
    method = req.get("method")
    if not isinstance(method, str) or not method:
        return {"jsonrpc": "2.0", "id": req_id if has_id else None, "error": {"code": -32600, "message": "Invalid Request: missing method"}}
    raw_params = req.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        return {"jsonrpc": "2.0", "id": req_id if has_id else None, "error": {"code": -32602, "message": "Invalid params: expected object"}}
    params = raw_params or {}

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or "")
        negotiated = client_ver if client_ver in SUPPORTED_VERSIONS else PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "tools/list":
        enriched_tools = []
        for tool in TOOLS_SPEC:
            t = dict(tool)
            t.setdefault("title", t["name"].replace("_", " ").title())
            t.setdefault(
                "annotations",
                {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
            )
            t.setdefault("outputSchema", {"type": "object"})
            enriched_tools.append(t)
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": enriched_tools}}
    if method == "tools/call":
        raw_name = params.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: missing tool name"}}
        raw_args = params.get("arguments")
        if raw_args is not None and not isinstance(raw_args, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: arguments must be an object"}}
        name = raw_name.strip()
        args = raw_args or {}
        try:
            payload = svc.dispatch(name, args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}],
                    "structuredContent": payload if isinstance(payload, dict) else {"result": payload},
                    "isError": False,
                },
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }
    if not has_id:
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


import threading

_STDOUT_LOCK = threading.Lock()


def _configure_stdio_binary_utf8() -> None:
    """Force binary LF framing on Windows 11 Python 3.13+ so MCP stdio never emits CRLF."""
    if sys.platform == "win32":
        import msvcrt  # type: ignore[import-not-found]
        for stream in (sys.stdin, sys.stdout):
            try:
                msvcrt.setmode(stream.fileno(), os.O_BINARY)
            except (AttributeError, OSError, ValueError):
                pass


def _write_jsonrpc_frame(payload: dict[str, Any]) -> None:
    """Atomically write one single-line UTF-8 LF-delimited JSON-RPC frame."""
    encoded = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .replace("\r", "")
        .replace("\n", "")
        .encode("utf-8")
        + b"\n"
    )
    with _STDOUT_LOCK:
        buf = getattr(sys.stdout, "buffer", None)
        if buf is not None:
            buf.write(encoded)
            buf.flush()
        else:
            sys.stdout.write(encoded.decode("utf-8"))
            sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--readonly", action="store_true", default=True, help="Strictly read-only mode (always enforced).")
    p.add_argument("--data-dir", type=Path, default=Path(os.environ.get("LINEAGE_DATA_DIR", "data")))
    p.add_argument("--repo-root", type=Path, default=Path("."))
    p.add_argument("--db-path", type=Path, default=Path("data/cache/lineage_fts.db"))
    p.add_argument("--redact-living", action="store_true", help="Redact living relatives (>=105y cutoff + oblique Ukrainian forms) before returning MCP payloads.")
    p.add_argument("--session-snapshot", action="store_true", help="Print <= 1.5 KB SessionStart JSON snapshot and exit 0.")
    args = p.parse_args(argv)

    _configure_stdio_binary_utf8()
    svc = LineageReadOnlyService(args.data_dir, args.repo_root, args.db_path, redact_living=args.redact_living)
    if args.session_snapshot:
        _write_jsonrpc_frame(svc.session_snapshot())
        return 0

    in_buf = getattr(sys.stdin, "buffer", None)
    if in_buf is not None:
        raw_iter = (b.decode("utf-8", errors="replace") for b in in_buf)
    else:
        raw_iter = iter(sys.stdin)

    for raw in raw_iter:
        if len(raw.encode("utf-8", errors="replace")) > MAX_STDIN_LINE_BYTES:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request line exceeds 1 MiB limit"}}
            _write_jsonrpc_frame(resp)
            continue
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
        else:
            resp = handle_rpc(req, svc)
        if resp is not None:
            _write_jsonrpc_frame(resp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
