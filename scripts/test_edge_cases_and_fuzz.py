#!/usr/bin/env python3
"""
test_edge_cases_and_fuzz.py — Comprehensive Edge-Case, Security & Fuzz Stress Suite
for Lineage Kit (GEDCOM 5.5.1/7.0, JDN Calendars, Slavic Orthography, SQLite FTS5,
MCP 2025-06-18 Stdio JSON-RPC, Windows NTFS Path Guard, JSONL Playbook Durability,
and 500-person synthetic performance stress test).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
DATA_DIR = ROOT / "sample_data"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import lineage_analyzer as la  # noqa: E402
import lineage_fts_index as fts  # noqa: E402
import lineage_mcp as mcp  # noqa: E402
import ast
import self_improve_engine as sie  # noqa: E402
import slavic_linkage as sl  # noqa: E402


class TestGedcomAndCalendarEdgeCases(unittest.TestCase):
    def test_empty_and_header_only_gedcom(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "empty.ged"
            p1.write_text("", encoding="utf-8")
            r1 = la.analyze_gedcom(p1)
            self.assertEqual(r1["summary"]["persons_total"], 0)
            self.assertEqual(r1["summary"]["errors"], 0)

            p2 = Path(td) / "header_only.ged"
            p2.write_bytes(b"\xef\xbb\xbf0 HEAD\r\n1 GEDC\r\n2 VERS 7.0\r\n0 TRLR\r\n")
            r2 = la.analyze_gedcom(p2)
            self.assertEqual(r2["summary"]["persons_total"], 0)

    def test_twins_duplicate_xref_split_year_and_adoptive_pedi(self):
        ged = (
            b"\xef\xbb\xbf0 HEAD\r\n1 GEDC\r\n2 VERS 7.0\r\n"
            b"0 @I1@ INDI\r\n1 NAME \xd0\x9c\xd0\xb0\xd1\x82\xd0\xb8 /\xd0\xa2\xd0\xb5\xd1\x81\xd1\x82/\r\n1 SEX F\r\n1 BIRT\r\n2 DATE @#DJULIAN@ 29 FEB 1800\r\n1 FAMS @F1@\r\n1 FAMS @F2@\r\n"
            b"0 @I2@ INDI\r\n1 NAME \xd0\x91\xd0\xbb\xd0\xb8\xd0\xb7\xd0\xbd\xd1\x8e\xd0\xba1 /\xd0\xa2\xd0\xb5\xd1\x81\xd1\x82/\r\n1 SEX X\r\n1 BIRT\r\n2 DATE 10 MAY 1825\r\n1 FAMC @F1@\r\n"
            b"0 @I3@ INDI\r\n1 NAME \xd0\x91\xd0\xbb\xd0\xb8\xd0\xb7\xd0\xbd\xd1\x8e\xd0\xba2 /\xd0\xa2\xd0\xb5\xd1\x81\xd1\x82/\r\n1 SEX U\r\n1 BIRT\r\n2 DATE 11 MAY 1825\r\n1 FAMC @F1@\r\n"
            b"0 @I3@ INDI\r\n1 NAME \xd0\x94\xd1\x83\xd0\xb1\xd0\xbb\xd1\x8c /\xd0\xa2\xd0\xb5\xd1\x81\xd1\x82/\r\n1 BIRT\r\n2 DATE 10 FEB 1799/00\r\n"
            b"0 @I4@ INDI\r\n1 NAME \xd0\x9f\xd1\x80\xd0\xb8\xd0\xb9\xd0\xbe\xd0\xbc\xd0\xbd\xd0\xb8\xd0\xb9 /\xd0\xa2\xd0\xb5\xd1\x81\xd1\x82/\r\n1 SEX M\r\n1 BIRT\r\n2 DATE 1805\r\n1 FAMC @F2@\r\n2 PEDI ADOPTED\r\n"
            b"0 @F1@ FAM\r\n1 WIFE @I1@\r\n1 CHIL @I2@\r\n1 CHIL @I3@\r\n"
            b"0 @F2@ FAM\r\n1 WIFE @I1@\r\n1 CHIL @I4@\r\n"
            b"0 TRLR\r\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "edge.ged"
            p.write_bytes(ged)
            rep = la.analyze_gedcom(p)
            codes = {f["code"] for f in rep["findings"]}
            self.assertNotIn("SIBLING_SPACING_SHORT", codes)
            self.assertIn("DUPLICATE_XREF", codes)
            # Adoptive child born when mother was 5 must NOT trigger MOTHER_TOO_YOUNG
            self.assertNotIn("MOTHER_TOO_YOUNG", codes)

    def test_jdn_julian_leap_year_and_upr_1918_drift(self):
        # 1800-02-29 is valid in Julian, invalid in Gregorian
        jdn_jul = la.date_to_jdn(1800, 2, 29, julian=True)
        self.assertGreater(jdn_jul, 0)
        with self.assertRaises(ValueError):
            la.date_to_jdn(1800, 2, 29, julian=False)
        # Century drifts: +11 (1700s), +12 (1800s), +13 (1900s)
        self.assertEqual(la.julian_gregorian_drift_days(1750, 6, 15), 11)
        self.assertEqual(la.julian_gregorian_drift_days(1850, 6, 15), 12)
        self.assertEqual(la.julian_gregorian_drift_days(1918, 2, 15), 13)
        # UPR switch: 1918-02-15 OS -> 1918-03-01 NS is exactly 1 day apart (16 Feb OS = 1 Mar NS)
        j_os = la.date_to_jdn(1918, 2, 15, julian=True)
        j_ns = la.date_to_jdn(1918, 3, 1, julian=False)
        self.assertEqual(j_ns - j_os, 1)

    def test_split_year_date_parsing(self):
        d1 = la.parse_gedcom_date("10 FEB 1799/00")
        self.assertEqual(d1.year, 1800)
        self.assertTrue(d1.has_dual_marker)
        d2 = la.parse_gedcom_date("20 MAR 1751/52")
        self.assertEqual(d2.year, 1752)
        self.assertTrue(d2.has_dual_marker)

    def test_synthetic_500_person_stress_benchmark(self):
        lines = ["0 HEAD", "1 GEDC", "2 VERS 5.5.1"]
        for i in range(1, 501):
            gen = (i - 1) // 50
            by = 1780 + gen * 24
            lines.extend([
                f"0 @I{i}@ INDI",
                f"1 NAME Особа{i} /Коваленко/",
                f"1 SEX {'M' if i % 2 else 'F'}",
                "1 BIRT",
                f"2 DATE {by}",
                "2 PLAC м. Миргород, Полтавська губ.",
            ])
        for f_idx in range(1, 200):
            h = f_idx * 2 - 1
            w = f_idx * 2
            c = min(500, 50 + f_idx)
            lines.extend([
                f"0 @F{f_idx}@ FAM",
                f"1 HUSB @I{h}@",
                f"1 WIFE @I{w}@",
                f"1 CHIL @I{c}@",
            ])
        lines.append("0 TRLR")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "stress500.ged"
            p.write_text("\n".join(lines), encoding="utf-8")
            t0 = time.perf_counter()
            rep = la.analyze_gedcom(p)
            dt_ms = (time.perf_counter() - t0) * 1000
            self.assertEqual(rep["summary"]["persons_total"], 500)
            self.assertLess(dt_ms, 2000.0, f"500-person audit took too long: {dt_ms:.1f}ms")


class TestMcpAndPathSecurityEdgeCases(unittest.TestCase):
    def test_windows_ntfs_reserved_names_and_traversal_blocked(self):
        bad_paths = [
            "CON", "PRN", "AUX", "NUL", "NUL.txt", "con.tar.gz",
            "COM1", "COM9", "COM\u00b9", "LPT1", "LPT\u00b2",
            "record.json ", "record.json...", "record.json:hidden",
            "record.json::$DATA", "a\x00b", "\\\\evil\\share\\x",
            "//evil/share/x", "C:\\Windows\\win.ini", "C:rel.txt",
            "../../etc/passwd", "sub/../../secret.txt",
        ]
        for bad in bad_paths:
            with self.assertRaises(ValueError, msg=f"Should have blocked: {bad!r}"):
                mcp.safe_resolve_under(ROOT, bad)
        # Valid relative path still resolves cleanly
        ok = mcp.safe_resolve_under(ROOT, "sample_data/family.ged")
        self.assertTrue(ok.is_relative_to(ROOT.resolve()))

    def test_mcp_id_zero_id_null_notification_and_batch_rejection(self):
        td_db = tempfile.TemporaryDirectory(); self.addCleanup(td_db.cleanup); svc = mcp.LineageReadOnlyService(DATA_DIR, ROOT, Path(td_db.name) / "test_fts_edge.db")
        # id: 0 (falsy in Python) MUST reply with id: 0
        r0 = mcp.handle_rpc({"jsonrpc": "2.0", "id": 0, "method": "ping"}, svc)
        self.assertIsNotNone(r0)
        self.assertEqual(r0["id"], 0)
        # id: null MUST reply with id: None
        r_null = mcp.handle_rpc({"jsonrpc": "2.0", "id": None, "method": "ping"}, svc)
        self.assertIsNotNone(r_null)
        self.assertIsNone(r_null["id"])
        # Notification (no id key) MUST return None
        r_notif = mcp.handle_rpc({"jsonrpc": "2.0", "method": "unknown_notification"}, svc)
        self.assertIsNone(r_notif)
        # MCP 2025-06-18 rejects batch arrays with -32600
        r_batch = mcp.handle_rpc([{"jsonrpc": "2.0", "id": 1, "method": "ping"}], svc)
        self.assertEqual(r_batch["error"]["code"], -32600)
        # Non-dict JSON rejected with -32600
        r_scalar = mcp.handle_rpc(42, svc)
        self.assertEqual(r_scalar["error"]["code"], -32600)
        # Bool id rejected with -32600
        r_bool = mcp.handle_rpc({"jsonrpc": "2.0", "id": True, "method": "ping"}, svc)
        self.assertEqual(r_bool["error"]["code"], -32600)


class TestJsonlFts5AndSlavicEdgeCases(unittest.TestCase):
    def test_corrupt_midfile_and_truncated_jsonl_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            pb = Path(td) / "lessons_playbook.jsonl"
            pb.write_bytes(
                b'{"id":"L1","category":"ocr","rule":"r1","status":"CANDIDATE"}\n'
                b'{corrupt json line\n'
                b'[1,2,3]\n'
                b'\xff\xfe\n'
                b'{"id":"L2","category":"ocr","rule":"r2","status":"VERIFIED"}\n'
                b'{"id":"L3","truncated":true'
            )
            loaded = sie.load_playbook(pb)
            self.assertEqual(len(loaded), 2)
            self.assertEqual([r["id"] for r in loaded], ["L1", "L2"])

    def test_fts5_adversarial_queries_zero_crashes(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "fts_fuzz.db"
            try:
                fts.build_index(ROOT, db)
                adversarial = [
                    "", "   ", "NOT", "AND OR", "Smith AND", "NEAR(a b, -1)",
                    '""', '"unclosed', "^", "*", "*abc", "col:val",
                    "{col1 col2}:val", "-term", "()", "Ivan\x00Petrov",
                    "a" * 10240, "\u0456\u0308", "Władysław", "Łukasz Żółć",
                ]
                for q in adversarial:
                    res = fts.search_index(db, q, limit=3)
                    self.assertIsInstance(res, list)
            finally:
                fts.close_cached_connections()

    def test_slavic_orthography_polish_nfd_and_empty_guards(self):
        self.assertEqual(fts.normalize_slavic("Władysław"), fts.normalize_slavic("Wladyslaw"))
        self.assertEqual(fts.normalize_slavic("\u0456\u0308"), fts.normalize_slavic("\u0457"))
        self.assertEqual(fts.normalize_slavic(""), "")
        self.assertEqual(fts.sanitize_fts5_tokens("   ---   "), [])
        # Invariant Ukrainian surname must NOT be corrupted
        self.assertEqual(sl.strip_slavic_feminine_suffix("Шевчук"), "шевчук")
        self.assertEqual(sl.jaro_winkler("", ""), 0.0)
        self.assertEqual(sl.jaro_winkler("І", "І"), 1.0)

    def test_safe_json_for_html_script_blocks_breakout(self):
        src = (SCRIPT_DIR / "research_engine.py").read_text(encoding="utf-8")
        self.assertIn("def safe_json_for_html_script", src)
        self.assertIn("\\u003c", src)
        self.assertIn("\\u003e", src)
        self.assertIn("\\u2028", src)
        self.assertIn("\\u2029", src)




class TestSprint10ArchivalDossierAndDeploy(unittest.TestCase):
    def test_archive_dossier_builder_real_gedcom(self):
        import archive_dossier_builder as adb
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rep"
            rc = adb.main([str(DATA_DIR / "family.ged"), "--out-dir", str(out), "--top", "5"])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "archival_dossier.json").exists())
            plan = (out / "archival_action_plan.md").read_text(encoding="utf-8")
            req = (out / "archive_request_davio.md").read_text(encoding="utf-8")
            self.assertIn("ДАПО", plan)
            self.assertIn("ДАПО", req)
            self.assertIn("Полтавська", req)

    def test_mcp_get_brick_wall_dossier_tool(self):
        td_db = tempfile.TemporaryDirectory(); self.addCleanup(td_db.cleanup); svc = mcp.LineageReadOnlyService(DATA_DIR, ROOT, Path(td_db.name) / "test_fts_edge2.db")
        resp = mcp.handle_rpc({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "get_brick_wall_dossier", "arguments": {"top_n": 3}},
        }, svc)
        self.assertIsNotNone(resp)
        self.assertEqual(resp["id"], 99)
        self.assertFalse(resp["result"]["isError"])
        sc = resp["result"]["structuredContent"]
        self.assertEqual(len(sc["targets"]), 3)
        self.assertIsInstance(sc["anomalies"], list)

    def test_deploy_ps1_v10_literalpath_and_retry(self):
        ps = (SCRIPT_DIR / "deploy_and_verify.ps1").read_text(encoding="utf-8")
        self.assertIn("function Copy-ItemWithRetry", ps)
        self.assertIn("-LiteralPath", ps)
        self.assertIn("archive_dossier_builder.py", ps)
        self.assertIn("lineage_analyzer.py", ps)
        self.assertIn("test_edge_cases_and_fuzz.py", ps)




class TestSprint11ArchiveProxyRouter(unittest.TestCase):
    def test_route_classification_direct_vs_proxy(self):
        import archive_proxy_router as apr
        self.assertEqual(apr.classify_url_route("https://www.familysearch.org/uk/"), "DIRECT")
        self.assertEqual(apr.classify_url_route("https://davio.gov.ua/pub/book/davio-mk-2012.pdf"), "DIRECT")
        self.assertEqual(apr.classify_url_route("https://collections.arolsen-archives.org/"), "DIRECT")
        self.assertEqual(apr.classify_url_route("https://pamyat-naroda.ru/heroes/"), "PROXY")
        self.assertEqual(apr.classify_url_route("https://yandex.ru/archive"), "PROXY")
        self.assertEqual(apr.classify_url_route("https://forum.vgd.ru/123"), "PROXY")

    def test_generate_pac_script_valid_js(self):
        import archive_proxy_router as apr
        pac = apr.generate_pac_script("SOCKS5 127.0.0.1:1080; DIRECT")
        self.assertIn("function FindProxyForURL", pac)
        self.assertIn("pamyat-naroda.ru", pac)
        self.assertIn('return "DIRECT";', pac)

    def test_cached_archive_fetcher_sqlite_hit_and_scheme_guard(self):
        import archive_proxy_router as apr
        with tempfile.TemporaryDirectory() as td:
            fetcher = apr.CachedArchiveFetcher(Path(td) / "cache.db")
            fetcher.put_cached("https://pamyat-naroda.ru/test", 200, "application/json", b'{"ok":true}')
            hit = fetcher.fetch("https://pamyat-naroda.ru/test")
            self.assertTrue(hit["from_cache"])
            self.assertEqual(hit["body"], b'{"ok":true}')
            with self.assertRaises(ValueError):
                fetcher.fetch("file:///etc/passwd")




class TestSprint12QualityGateAndSkills(unittest.TestCase):
    def test_quality_gate_catches_sqlite_closing_without_commit(self):
        import code_quality_gate as cqg
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad_sqlite.py"
            bad.write_text(
                "import contextlib, sqlite3\n"
                "def f(p):\n"
                "    with contextlib.closing(sqlite3.connect(p)) as conn:\n"
                "        conn.execute('INSERT INTO t VALUES (1)')\n",
                encoding="utf-8",
            )
            findings = cqg.audit_python_file(bad)
            rules = {x["rule"] for x in findings}
            self.assertIn("PY_SQLITE_CLOSING_NO_COMMIT", rules)

            good = Path(td) / "good_sqlite.py"
            good.write_text(
                "import contextlib, sqlite3\n"
                "def f(p):\n"
                "    with contextlib.closing(sqlite3.connect(p)) as conn:\n"
                "        with conn:\n"
                "            conn.execute('INSERT INTO t VALUES (1)')\n",
                encoding="utf-8",
            )
            self.assertEqual(cqg.audit_python_file(good), [])

    def test_quality_gate_catches_stray_pyc_and_broken_skill_ref(self):
        import code_quality_gate as cqg
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            sdir = repo / ".agents" / "skills" / "demo"
            sdir.mkdir(parents=True)
            (sdir / "SKILL.md").write_text("Run `scripts/nonexistent_tool.py` now.\n", encoding="utf-8")
            pycache = sdir / "__pycache__"
            pycache.mkdir()
            (pycache / "evil.pyc").write_bytes(b"fake")
            count, findings = cqg.audit_skills_dir(repo)
            self.assertEqual(count, 1)
            rules = {x["rule"] for x in findings}
            self.assertIn("SKILL_STRAY_PYC", rules)
            self.assertIn("SKILL_BROKEN_REF", rules)


if __name__ == "__main__":
    unittest.main(verbosity=2)
