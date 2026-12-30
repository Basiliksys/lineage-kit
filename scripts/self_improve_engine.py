#!/usr/bin/env python3
"""Zero-Hallucination Self-Improving Engine for Lineage Kit (ACE + RACE + Skill-V).

Accumulates recurring archival, OCR, calendar, linkage, and tooling friction into an
itemized, versioned JSONL playbook (`lessons_playbook.jsonl`) with deterministic
guardrails against context collapse, brevity bias, and self-poisoning:
  - Canonical SHA-256 error fingerprinting & frequency x severity priority ranking
  - Wilson Lower Confidence Bound (LCB) + zero-regression promotion gate
  - Mandatory HITL (`--approve`) for high-severity (3-4) rules
  - Immediate QUARANTINE on counterexamples or regressions (filtered BEFORE retrieval)
  - Prompt-cache-aligned <=1.5 KB compact digest (`active_lessons_digest.md`) with zero
    volatile timestamps/counters inside the injected prefix
  - Deterministic Ukrainian genealogy anomaly detectors (pre-1918 orthography,
    mixed-script homoglyphs, UNR/RSFSR/centennial calendar traps, age-heaping)
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

MAX_DIGEST_BYTES = 1500
SEVERITY_WEIGHTS = {1: 1.0, 2: 2.0, 3: 4.0, 4: 10.0}

_VOLATILE_PATTERNS = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<UUID>"),
    (re.compile(r"0x[0-9a-f]+", re.I), "<HEX>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?", re.I), "<TS>"),
    (re.compile(r"line \d+", re.I), "line <N>"),
    (re.compile(r"\b\d{4,}\b"), "<NUM>"),
]

_RE_PRE1918 = re.compile(r"[ѢѣѲѳѴѵ]|(?<=[\u0400-\u04FF])ъ\b")
_RE_MIXED_TOKEN = re.compile(r"\b(?=[A-Za-z\u0400-\u04FF]*[A-Za-z])(?=[A-Za-z\u0400-\u04FF]*[\u0400-\u04FF])[A-Za-z\u0400-\u04FF]+\b")
_RE_GEDCOM_551_TRAP = re.compile(r"(?m)^(?:1 CHAR (?!UTF-8)|[0-9]+ CONC\b|.*@#DJULIAN@|2 AGE (?:CHILD|INFANT|STILLBORN)\b)")


def canonical_fingerprint(tool_name: str, error_class: str, raw_msg: str) -> str:
    """Compute stable 16-hex-char SHA-256 fingerprint stripping volatile tokens."""
    msg = (raw_msg or "").strip().lower()
    for pat, repl in _VOLATILE_PATTERNS:
        msg = pat.sub(repl, msg)
    msg = re.sub(r"\s+", " ", msg)[:240]
    raw = f"{(tool_name or '').strip().lower()}|{(error_class or '').strip().lower()}|{msg}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def wilson_lcb(successes: int, total: int, z: float = 1.96) -> float:
    """Wilson score lower confidence bound (95% default) for empirical rule utility."""
    if total <= 0:
        return 0.0
    p = max(0.0, min(1.0, successes / total))
    denom = 1.0 + (z * z) / total
    center = p + (z * z) / (2.0 * total)
    margin = z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)
    return max(0.0, (center - margin) / denom)


def priority_score(freq: int, severity: int, pass_rate: float = 0.0) -> float:
    """Rank recurring friction clusters by log1p(freq) * severity_weight * (1 - pass_rate)."""
    w = SEVERITY_WEIGHTS.get(int(severity), 1.0)
    return round(math.log1p(max(0, int(freq))) * w * max(0.05, 1.0 - max(0.0, min(1.0, pass_rate))), 4)


def promotion_decision(
    *,
    distinct_traces: int,
    regression_delta: float,
    target_fix_pass_rate: float,
    target_passes: int,
    target_total: int,
    severity: int,
    has_counterexample: bool,
    human_approved: bool,
) -> str:
    """Evidence-gated promotion: blocks self-poisoning and mandates HITL for severity >= 3."""
    if has_counterexample or regression_delta < 0.0:
        return "QUARANTINED"
    if human_approved and regression_delta >= 0.0:
        return "VERIFIED_RULE"
    if int(severity) >= 3:
        return "CANDIDATE"
    lcb = wilson_lcb(target_passes, target_total)
    if distinct_traces >= 3 and target_total >= 5 and lcb >= 0.65 and target_fix_pass_rate >= 0.90:
        return "VERIFIED_RULE"
    return "CANDIDATE"


_INPROC_PLAYBOOK_LOCK = threading.Lock()


@contextlib.contextmanager
def _playbook_lock(target_path: Path):
    lock_path = target_path.parent / f".{target_path.name}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _INPROC_PLAYBOOK_LOCK, open(lock_path, "a+", encoding="utf-8") as lf:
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


def _atomic_write_text(path: Path, text: str, retries: int = 8) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        delay = 0.02
        for attempt in range(retries):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == retries - 1:
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 0.5)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def load_playbook(path: Path) -> list[dict[str, Any]]:
    """Fault-tolerant JSONL loader: skips corrupt/non-UTF-8/truncated/non-dict lines without crashing."""
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("rb") as fh:
        for raw in fh:
            raw_s = raw.strip()
            if not raw_s:
                continue
            try:
                obj = json.loads(raw_s.decode("utf-8", errors="strict"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def save_playbook(path: Path, rows: list[dict[str, Any]]) -> None:
    lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows]
    _atomic_write_text(path, "\n".join(lines) + ("\n" if lines else ""))


def seed_ukrainian_genealogy_lessons() -> list[dict[str, Any]]:
    """Canonical domain-verified rules for Ukrainian archival genealogy pipelines."""
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    seeds = [
        (
            "R01", "orthography", "ocr_text", "Pre1918Orthography", 3,
            "Keep raw pre-1918 text immutable; fold ѣ->е, ѳ->ф, ѵ->и, trailing ъ only in norm_key.",
            "Pre-1918 Russian Empire records use ѣ/ѳ/і/ъ causing false mismatches against modern Ukrainian.",
        ),
        (
            "R02", "orthography", "ocr_text", "MixedScriptHomoglyph", 3,
            "Normalize Latin homoglyphs (A,B,C,E,H,K,M,O,P,T,X,i) inside Cyrillic tokens before indexing.",
            "Mixed Polish/Latin/Cyrillic OCR emits Latin codepoints inside Cyrillic names, breaking exact joins.",
        ),
        (
            "R03", "calendar", "date_verify", "UNRCalendarCutover", 4,
            "Use UNR cutover 1918-02-16 O.S.->1918-03-01 N.S. for Right-Bank/Podillia/Kyiv; never hardcode +13d for 1800s.",
            "Century leap-year drift (+11d 1700s, +12d 1800s, +13d 1900s) and regional cutovers shift dates by 1-14 days.",
        ),
        (
            "R04", "calendar", "date_verify", "AgeHeapingTrap", 2,
            "When inferred birth year comes from age ending in 0 or 5, widen linkage window to +-5y as ABT/BET.",
            "Metrical deaths and confession lists exhibit severe Whipple age heaping on multiples of 5.",
        ),
        (
            "R05", "linkage", "slavic_linkage", "VillageNamesakeGuard", 4,
            "Never auto-merge village namesakes (тезки) with conflicting house_number, spouse, or godparents; keep WARN.",
            "Small Podillia/Kyiv villages repeat identical given+patronymic+surname combinations across cousin lines.",
        ),
        (
            "R06", "linkage", "slavic_linkage", "GenderSurnameStem", 2,
            "Stem -ський/-ська, -ов/-ова, -ін/-іна for blocking while preserving maiden TYPE BIRTH vs TYPE MARRIED.",
            "Inflected feminine surnames split sibling/spouse clusters when compared verbatim.",
        ),
        (
            "R07", "gedcom", "gedcom_export", "Gedcom7Migration", 3,
            "In GEDCOM 7.0 use UTF-8 only, JULIAN keyword (not @#DJULIAN@), ordered BET/AND, and SNOTE/pointer SOUR.",
            "Silent 5.5.1->7.0 conversion drops dual-date PHRASEs and breaks inline OBJE/SOUR/CONC structures.",
        ),
        (
            "R08", "provenance", "lineage_mcp", "ZeroGuessworkGate", 4,
            "Never invent unverified dates/parents or run bulk apply_edits on data/*.ged|jsonl; cite fond/opys/sprava.",
            "Unverified self-reinforcement corrupts canonical genealogy graphs and breaks auditability.",
        ),
    ]
    out: list[dict[str, Any]] = []
    for rid, section, tool, err_cls, sev, compact, cause in seeds:
        fp = canonical_fingerprint(tool, err_cls, cause)
        out.append({
            "id": rid,
            "version": 1,
            "status": "VERIFIED_RULE",
            "section": section,
            "trigger_signature": {"fingerprint_sha256": fp, "tool_name": tool, "error_class": err_cls},
            "root_cause": cause,
            "compact_line": compact,
            "utility": {"hit_count": 5, "distinct_traces": 5, "passes": 5, "total": 5, "severity": sev},
            "counterexamples": [],
            "provenance": {"discovered_at": now, "approved_by": "seed:domain_verified"},
        })
    return out


def init_playbook(path: Path, force: bool = False) -> dict[str, Any]:
    """Initialize playbook with canonical domain rules if absent (or when force=True)."""
    if path.is_file() and not force:
        rows = load_playbook(path)
        return {"initialized": False, "path": str(path), "rules": len(rows)}
    rows = seed_ukrainian_genealogy_lessons()
    save_playbook(path, rows)
    return {"initialized": True, "path": str(path), "rules": len(rows)}


def record_friction(
    playbook_path: Path,
    *,
    tool_name: str,
    error_class: str,
    raw_msg: str,
    proposed_fix: str,
    section: str = "runtime_pitfalls",
    severity: int = 2,
    trace_id: str = "",
) -> dict[str, Any]:
    """Record a friction event, deduplicating by canonical fingerprint and updating utility counters."""
    with _playbook_lock(playbook_path):
        return _record_friction_locked(
            playbook_path,
            tool_name=tool_name,
            error_class=error_class,
            raw_msg=raw_msg,
            proposed_fix=proposed_fix,
            section=section,
            severity=severity,
            trace_id=trace_id,
        )


def _record_friction_locked(
    playbook_path: Path,
    *,
    tool_name: str,
    error_class: str,
    raw_msg: str,
    proposed_fix: str,
    section: str = "runtime_pitfalls",
    severity: int = 2,
    trace_id: str = "",
) -> dict[str, Any]:
    rows = load_playbook(playbook_path)
    fp = canonical_fingerprint(tool_name, error_class, raw_msg)
    now = dt.datetime.now(dt.timezone.utc).isoformat()

    for r in rows:
        if r.get("trigger_signature", {}).get("fingerprint_sha256") == fp:
            u = r.setdefault("utility", {"hit_count": 0, "distinct_traces": 0, "passes": 0, "total": 0, "severity": severity})
            u["hit_count"] = int(u.get("hit_count", 0)) + 1
            traces = r.setdefault("provenance", {}).setdefault("source_trace_ids", [])
            if trace_id and trace_id not in traces:
                traces.append(trace_id)
                u["distinct_traces"] = len(traces)
            elif not trace_id:
                u["distinct_traces"] = int(u.get("distinct_traces", 0)) + 1
            u["severity"] = max(int(u.get("severity", 1)), int(severity))
            r["provenance"]["last_seen_at"] = now
            save_playbook(playbook_path, rows)
            return {"action": "incremented", "id": r["id"], "fingerprint": fp, "hit_count": u["hit_count"], "status": r["status"]}

    existing_nums = [
        int(m.group(1))
        for r in rows
        if (m := re.fullmatch(r"L(\d+)", str(r.get("id", ""))))
    ]
    next_num = (max(existing_nums) if existing_nums else 0) + 1
    rid = f"L{next_num:03d}"
    entry = {
        "id": rid,
        "version": 1,
        "status": "CANDIDATE",
        "section": section,
        "trigger_signature": {"fingerprint_sha256": fp, "tool_name": tool_name, "error_class": error_class},
        "root_cause": (raw_msg or "")[:240],
        "compact_line": (proposed_fix or "").strip()[:140],
        "utility": {"hit_count": 1, "distinct_traces": 1, "passes": 0, "total": 0, "severity": int(severity)},
        "counterexamples": [],
        "provenance": {"discovered_at": now, "source_trace_ids": [trace_id] if trace_id else [], "approved_by": None},
    }
    rows.append(entry)
    save_playbook(playbook_path, rows)
    return {"action": "created", "id": rid, "fingerprint": fp, "hit_count": 1, "status": "CANDIDATE"}


def evaluate_and_promote(
    playbook_path: Path,
    rule_id: str,
    *,
    passes: int,
    total: int,
    regression_delta: float = 0.0,
    counterexample: str | None = None,
    human_approved: bool = False,
) -> dict[str, Any]:
    """Run evidence gate on a rule: promote to VERIFIED_RULE or QUARANTINE on regression."""
    with _playbook_lock(playbook_path):
        return _evaluate_and_promote_locked(
            playbook_path,
            rule_id,
            passes=passes,
            total=total,
            regression_delta=regression_delta,
            counterexample=counterexample,
            human_approved=human_approved,
        )


def _evaluate_and_promote_locked(
    playbook_path: Path,
    rule_id: str,
    *,
    passes: int,
    total: int,
    regression_delta: float = 0.0,
    counterexample: str | None = None,
    human_approved: bool = False,
) -> dict[str, Any]:
    rows = load_playbook(playbook_path)
    for r in rows:
        if r.get("id") == rule_id:
            u = r.setdefault("utility", {})
            u["passes"] = int(passes)
            u["total"] = int(total)
            if counterexample:
                r.setdefault("counterexamples", []).append(counterexample)
            new_status = promotion_decision(
                distinct_traces=int(u.get("distinct_traces", 1)),
                regression_delta=float(regression_delta),
                target_fix_pass_rate=(passes / total) if total > 0 else 0.0,
                target_passes=passes,
                target_total=total,
                severity=int(u.get("severity", 2)),
                has_counterexample=bool(r.get("counterexamples")),
                human_approved=human_approved,
            )
            r["status"] = new_status
            r["version"] = int(r.get("version", 1)) + 1
            if human_approved and new_status == "VERIFIED_RULE":
                r.setdefault("provenance", {})["approved_by"] = "human:cli"
            save_playbook(playbook_path, rows)
            return {"id": rule_id, "status": new_status, "version": r["version"]}
    raise KeyError(f"Rule not found: {rule_id}")


def detect_domain_anomalies(text: str, year: int | None = None) -> list[dict[str, Any]]:
    """Deterministic domain detector for Ukrainian archival text & GEDCOM payloads."""
    findings: list[dict[str, Any]] = []
    if not text:
        return findings
    mixed = _RE_MIXED_TOKEN.findall(text)
    if mixed:
        findings.append({
            "error_class": "MixedScriptHomoglyph",
            "severity": 3,
            "samples": mixed[:5],
            "hint": "Normalize Latin lookalike characters inside Cyrillic tokens.",
        })
    if _RE_PRE1918.search(text) and (year is None or year > 1918):
        findings.append({
            "error_class": "Pre1918Orthography",
            "severity": 2,
            "hint": "Pre-1918 Cyrillic letters (ѣ/ѳ/ѵ/trailing ъ) detected; fold in norm_key only.",
        })
    if _RE_GEDCOM_551_TRAP.search(text):
        findings.append({
            "error_class": "Gedcom551To7Trap",
            "severity": 3,
            "hint": "Legacy GEDCOM 5.5.1 construct detected (CHAR/CONC/@#DJULIAN@/AGE keyword).",
        })
    return findings


def render_active_digest(playbook_path: Path, max_bytes: int = MAX_DIGEST_BYTES) -> str:
    """Render deterministic, prompt-cache-aligned <=1.5 KB VERIFIED_RULES Markdown block.

    Zero volatile timestamps or counters inside the block so LLM KV prefix caches stay warm.
    Quarantined and unverified CANDIDATE rules are strictly excluded.
    """
    rows = load_playbook(playbook_path)
    verified = [r for r in rows if r.get("status") == "VERIFIED_RULE"]
    verified.sort(key=lambda r: (str(r.get("section", "")), str(r.get("id", ""))))

    # Deterministic content hash over verified rules
    sig_src = "|".join(f"{r.get('id')}:{r.get('version')}:{r.get('compact_line')}" for r in verified)
    short_sha = hashlib.sha256(sig_src.encode("utf-8")).hexdigest()[:8]
    header = f"## VERIFIED_RULES (sha:{short_sha} | count:{len(verified)})\n"
    lines = [header]
    used = len(header.encode("utf-8"))

    for r in verified:
        tool = r.get("trigger_signature", {}).get("tool_name", "core")
        line = f"- {r['id']} [{tool}] {r['compact_line']}\n"
        b = len(line.encode("utf-8"))
        if used + b > max_bytes:
            break
        lines.append(line)
        used += b
    return "".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lineage Kit Zero-Hallucination Self-Improving Engine")
    parser.add_argument("--playbook", type=Path, default=Path("lessons/lessons_playbook.jsonl"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Seed playbook with canonical Ukrainian genealogy rules")
    p_init.add_argument("--force", action="store_true")

    p_rec = sub.add_parser("record", help="Record a recurring friction/error event")
    p_rec.add_argument("--tool", required=True)
    p_rec.add_argument("--error-class", required=True)
    p_rec.add_argument("--message", required=True)
    p_rec.add_argument("--fix", required=True)
    p_rec.add_argument("--section", default="runtime_pitfalls")
    p_rec.add_argument("--severity", type=int, default=2)
    p_rec.add_argument("--trace-id", default="")

    p_prom = sub.add_parser("promote", help="Evaluate/promote or quarantine a rule")
    p_prom.add_argument("rule_id")
    p_prom.add_argument("--passes", type=int, default=5)
    p_prom.add_argument("--total", type=int, default=5)
    p_prom.add_argument("--regression-delta", type=float, default=0.0)
    p_prom.add_argument("--counterexample", default=None)
    p_prom.add_argument("--approve", action="store_true")

    p_dig = sub.add_parser("digest", help="Emit <=1.5 KB cache-aligned VERIFIED_RULES digest")
    p_dig.add_argument("--out", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "init":
        res = init_playbook(args.playbook, force=args.force)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "record":
        res = record_friction(
            args.playbook,
            tool_name=args.tool,
            error_class=args.error_class,
            raw_msg=args.message,
            proposed_fix=args.fix,
            section=args.section,
            severity=args.severity,
            trace_id=args.trace_id,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "promote":
        res = evaluate_and_promote(
            args.playbook,
            args.rule_id,
            passes=args.passes,
            total=args.total,
            regression_delta=args.regression_delta,
            counterexample=args.counterexample,
            human_approved=args.approve,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "digest":
        digest = render_active_digest(args.playbook)
        if args.out:
            _atomic_write_text(args.out, digest)
        print(digest, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
