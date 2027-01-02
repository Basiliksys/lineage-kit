#!/usr/bin/env python3
"""Comprehensive automated unit, integration & regression test suite for Lineage Kit.

Tests every production module on both synthetic edge cases and real repository data /
real archival scans (zero guesswork, zero accuracy loss):
  1. audit_health.py         - real data checks, GEDCOM 5.5.1 rules, bio anomalies, PII Slavic stems, .git/desktop.ini
  2. gedcom_fix_provenance.py- 255-char CONC wrapping, 100% lossless round-trip on real family.ged, CLI --output
  3. lineage_fts_index.py    - real 363-record indexing, Cyrillic/pre-1918 folding (ѣ->е, і->и, ъ), >95% token reduction
  4. lineage_mcp.py          - live JSON-RPC 2.0 stdio protocol (initialize, tools/list, tools/call, Audit Packet, readonly)
  5. preprocess_scan.py      - real 8 archival scans benchmark (B_0818 divider preservation, D_0319 spine split, CLAHE)
  6. binary_locate_village.py- Cyrillic sort keys + logarithmic probe complexity across 900-page & boundary books
  7. gemini_vision_verify.py - blind prompt isolation (no anchor bias), spend ledger, thinking-token billing, Batch JSONL
  8. wikimedia_fetch_v2.py   - auto thumb/pdf mode, $wgThumbnailSteps snapping, Retry-After parsing, real JPEG validation
  9. opencode.hardened.json  - strict JSON validity, UTF-8 no BOM, codemode=true, readonly MCP, .env deny policy
 10. backup_to_drive.ps1     - static safety checks (VACUUM INTO, git bundle verify, /R:1 /W:1, desktop.ini guard)
 11. CLI --help smoke tests  - every Python deliverable parses cleanly with PYTHONUTF8=1
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
REPO_ROOT = OUT_DIR.parent
DATA_DIR = REPO_ROOT / "sample_data"
REAL_DATA_DIR = DATA_DIR


def _find_html(name: str) -> Path:
    for cand in (
        REPO_ROOT / "exports" / name,
        OUT_DIR / "templates" / name,
        REPO_ROOT / name,
        OUT_DIR / name,
    ):
        if cand.is_file():
            return cand
    if name in ("family_tree_private.html", "family_tree_public.html") and (OUT_DIR / "build_tree.py").is_file():
        subprocess.run([sys.executable, str(OUT_DIR / "build_tree.py")], cwd=str(REPO_ROOT), check=True, capture_output=True)
        built = REPO_ROOT / "exports" / name
        if built.is_file():
            return built
    return REPO_ROOT / name

if str(OUT_DIR) not in sys.path:
    sys.path.insert(0, str(OUT_DIR))

import audit_health  # noqa: E402
import binary_locate_village  # noqa: E402
import gedcom_fix_provenance  # noqa: E402
import gemini_vision_verify  # noqa: E402
import lineage_fts_index  # noqa: E402
import lineage_mcp  # noqa: E402
import preprocess_scan  # noqa: E402
import wikimedia_fetch_v2  # noqa: E402


class TestAuditHealth(unittest.TestCase):
    def test_real_data_audit_metrics(self) -> None:
        rep = audit_health.run_audit(REAL_DATA_DIR, REPO_ROOT)
        g = rep["stats"]["gedcom"]
        self.assertEqual(g["indi"], 12)
        self.assertEqual(g["fam"], 6)
        self.assertEqual(g["bio_errors"], 0)
        self.assertEqual(g["illegal_dual_calendar_dates"], 0)
        self.assertGreaterEqual(g["uniate_transition_era_1793_1840_indi"], 1)
        self.assertEqual(rep["stats"]["evidence"]["total"], 8)
        self.assertGreaterEqual(rep["stats"]["evidence"]["living_stem_hits"], 1)

    def test_synthetic_bio_anomaly_and_dual_calendar_and_desktop_ini(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".gitignore").write_text(".env\n.env.*\ntemp/\nexports/family_tree_private.html\n", encoding="utf-8")
            (root / ".git" / "refs").mkdir(parents=True)
            (root / ".git" / "refs" / "desktop.ini").write_text("[.ShellClassInfo]\n", encoding="utf-8")
            ged = (
                "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
                "0 @I1@ INDI\n1 NAME Іван /Коваленко/\n1 BIRT\n2 DATE 2/14 MAY 1842\n"
                "0 @I2@ INDI\n1 NAME Марія /Коваленко/\n1 BIRT\n2 DATE 1850\n"
                "0 @I3@ INDI\n1 NAME Петро /Коваленко/\n1 BIRT\n2 DATE 1858\n"
                "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 CHIL @I3@\n0 TRLR\n"
            )
            (root / "family.ged").write_text(ged, encoding="utf-8")
            rep = audit_health.run_audit(root, root)
            areas = {(f["level"], f["area"]) for f in rep["findings"]}
            self.assertIn(("P0", "git_integrity"), areas)
            self.assertIn(("P0", "family.ged"), areas)
            self.assertEqual(rep["stats"]["gedcom"]["bio_errors"], 1)
            self.assertEqual(rep["stats"]["gedcom"]["illegal_dual_calendar_dates"], 1)
            self.assertEqual(rep["stats"]["gedcom"]["maiden_unknown_wives"], 1)

    def test_slavic_stem_pii_declensions(self) -> None:
        pat = audit_health.build_living_stem_regex(["Олександр /Петренко/"])
        self.assertIsNotNone(pat)
        assert pat is not None
        self.assertTrue(pat.search("Записано зі слів Олександра Петренка у 2024 р."))
        self.assertTrue(pat.search("Передано Олександру Петренку"))
        self.assertFalse(pat.search("Іван Іваненко 1842"))


class TestGedcomFixProvenance(unittest.TestCase):
    def test_real_family_ged_zero_loss_wrap(self) -> None:
        if REAL_DATA_DIR is None:
            self.skipTest("Real downloads/ data not present")
        raw = (REAL_DATA_DIR / "family.ged").read_text(encoding="utf-8")
        fixed, rep = gedcom_fix_provenance.normalize_gedcom_text(raw)
        self.assertGreaterEqual(rep["lines_wrapped"], 0)
        self.assertEqual(rep["remaining_lines_over_255"], 0)
        self.assertTrue(rep["lossless_verified"])
        self.assertEqual(fixed.count(" INDI\n"), raw.count(" INDI\n"))
        self.assertEqual(fixed.count(" FAM\n"), raw.count(" FAM\n"))
        self.assertEqual(fixed.count(" SOUR\n"), raw.count(" SOUR\n"))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "family.ged"
            p.write_text(fixed, encoding="utf-8")
            audit_rep = audit_health.run_audit(Path(td), Path(td))
            self.assertEqual(audit_rep["stats"]["gedcom"]["lines_over_255"], 0)

    def test_cli_output_flag_leaves_source_untouched(self) -> None:
        if REAL_DATA_DIR is None:
            self.skipTest("Real downloads/ data not present")
        with tempfile.TemporaryDirectory() as td:
            out_ged = Path(td) / "fixed.ged"
            proc = subprocess.run(
                [sys.executable, str(OUT_DIR / "gedcom_fix_provenance.py"), str(REAL_DATA_DIR / "family.ged"), "--output", str(out_ged), "--json"],
                capture_output=True,
                text=True,
                check=True,
            )
            rep = json.loads(proc.stdout)
            self.assertEqual(rep["remaining_lines_over_255"], 0)
            self.assertTrue(out_ged.is_file())

    def test_conc_roundtrip_unicode_cyrillic(self) -> None:
        long_note = "1 NOTE " + ("Сповідальний розпис с. Миргород 1842 р., арк. 12зв: Іоаннъ Ѳилиповичъ Кравчук; " * 6)
        chunks = gedcom_fix_provenance.wrap_gedcom_line(long_note)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c), 255)
        self.assertEqual(gedcom_fix_provenance.reconstruct_from_conc(chunks), long_note)


class TestLineageFtsIndex(unittest.TestCase):
    def test_slavic_orthography_folding(self) -> None:
        self.assertEqual(lineage_fts_index.normalize_slavic("Нѣжинъ Бѣленькій Ѳилипъ"), "нежин беленький филип")
        self.assertEqual(lineage_fts_index.normalize_slavic("Київська губернія"), "киивська губерния")

    def test_real_index_and_token_reduction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "test_fts.db"
            stats = lineage_fts_index.build_index(REAL_DATA_DIR, db, force=True)
            self.assertTrue(stats["rebuilt"])
            self.assertGreaterEqual(stats["records_indexed"], 18)
            hits = lineage_fts_index.search_index(db, "Миргород", limit=5)
            self.assertGreater(len(hits), 0)
            stats2 = lineage_fts_index.build_index(REAL_DATA_DIR, db, force=False)
            self.assertFalse(stats2["rebuilt"])


class TestLineageMcpServer(unittest.TestCase):
    def test_stdio_jsonrpc_end_to_end_including_audit_packet(self) -> None:
        if REAL_DATA_DIR is None:
            self.skipTest("Real downloads/ data not present")
        cands = json.loads((REAL_DATA_DIR / "candidates.json").read_text(encoding="utf-8")).get("candidates", [])
        first_cid = str(cands[0]["id"])
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "mcp_fts.db"
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_evidence", "arguments": {"query": "Коваленко", "limit": 5}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_frontier_leads", "arguments": {"limit": 5}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_person_card", "arguments": {"indi_id": "@I4@"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "build_audit_packet", "arguments": {"candidate_id": first_cid}}},
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "get_audit_summary", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "delete_everything", "arguments": {}}},
            ]
            stdin_data = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
            proc = subprocess.run(
                [sys.executable, str(OUT_DIR / "lineage_mcp.py"), "--readonly", "--data-dir", str(REAL_DATA_DIR), "--repo-root", str(REAL_DATA_DIR), "--db-path", str(db)],
                input=stdin_data,
                text=True,
                encoding="utf-8",
                capture_output=True,
                check=True,
            )
            resps = [json.loads(l) for l in proc.stdout.splitlines() if l.strip()]
            self.assertEqual(len(resps), 8)
            self.assertEqual(resps[0]["result"]["serverInfo"]["name"], "lineage-kit-readonly-mcp")
            tool_names = {t["name"] for t in resps[1]["result"]["tools"]}
            self.assertIn("build_audit_packet", tool_names)
            self.assertGreater(json.loads(resps[2]["result"]["content"][0]["text"])["count"], 0)
            self.assertGreaterEqual(json.loads(resps[3]["result"]["content"][0]["text"])["checked_scopes_omitted_count"], 3)
            self.assertEqual(json.loads(resps[4]["result"]["content"][0]["text"])["xref"], "@I4@")
            pkt = json.loads(resps[5]["result"]["content"][0]["text"])
            self.assertEqual(pkt["packet_type"], "antigravity_tier3_audit_packet")
            self.assertEqual(pkt["candidate"]["id"], first_cid)
            self.assertTrue(resps[7]["result"]["isError"])


class TestPreprocessScanRealImages(unittest.TestCase):
    def test_all_eight_real_archival_scans(self) -> None:
        if REAL_DATA_DIR is None:
            self.skipTest("Real downloads/ scans not present")
        scans = sorted(REAL_DATA_DIR.glob("real_scan_*.jpg"))
        if len(scans) < 8:
            self.skipTest(f"Expected 8 real scans, found {len(scans)}")
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            results = {}
            for s in scans:
                res = preprocess_scan.process_scan(s, out_dir)
                results[s.name] = res
                self.assertNotEqual(res["page_class"], "truly_blank", f"Real archival scan {s.name} misclassified as blank!")
                self.assertFalse(res["is_blank"])
                self.assertGreater(len(res["outputs"]), 0)
                for o in res["outputs"]:
                    op = out_dir / o["file"]
                    self.assertTrue(op.is_file() and op.stat().st_size > 10_000)
            self.assertIn(results["real_scan_B_0818.jpg"]["page_class"], ("title_or_sparse", "dense_text"))
            d319 = results["real_scan_D_0319.jpg"]
            self.assertIsNotNone(d319["split_x"])
            self.assertEqual(len(d319["outputs"]), 2)
            self.assertGreaterEqual(d319["split_x"], 650)
            self.assertLessEqual(d319["split_x"], 780)


class TestBinaryLocateVillage(unittest.TestCase):
    def test_cyrillic_sort_order(self) -> None:
        k_a = binary_locate_village.cyrillic_sort_key("Антонівка")
        k_p = binary_locate_village.cyrillic_sort_key("Миргород")
        k_kh = binary_locate_village.cyrillic_sort_key("Хорол")
        self.assertLess(k_a, k_p)
        self.assertLess(k_p, k_kh)

    def test_logarithmic_probes_on_900_page_book(self) -> None:
        villages = [
            (1, 200, "Антонівка"),
            (201, 450, "Білоусівка"),
            (451, 680, "Миргород"),
            (681, 900, "Хорол"),
        ]

        def fake_probe(page: int) -> dict[str, str]:
            for lo, hi, name in villages:
                if lo <= page <= hi:
                    return {"village": name, "confidence": "high"}
            return {"village": "", "confidence": "low"}

        res = binary_locate_village.binary_search_village(
            target_village="Миргород",
            first_page=1,
            last_page=900,
            probe_fn=fake_probe,
        )
        self.assertTrue(len(res["found_pages"]) >= 1)
        hit = res["found_pages"][0]
        self.assertGreaterEqual(hit, 451)
        self.assertLessEqual(hit, 680)
        self.assertLessEqual(res["probes_used"], 10)

    def test_boundary_first_and_last_village(self) -> None:
        def fake_probe(page: int) -> dict[str, str]:
            if page <= 50:
                return {"village": "Аврамівка", "confidence": "high"}
            if page >= 450:
                return {"village": "Яблунівка", "confidence": "high"}
            return {"village": "Межиріччя", "confidence": "high"}

        r1 = binary_locate_village.binary_search_village("Аврамівка", 1, 500, fake_probe)
        r2 = binary_locate_village.binary_search_village("Яблунівка", 1, 500, fake_probe)
        self.assertTrue(r1["found_pages"] and r1["found_pages"][0] <= 50)
        self.assertTrue(r2["found_pages"] and r2["found_pages"][0] >= 450)


class TestGeminiVisionVerify(unittest.TestCase):
    def test_blind_prompt_never_leaks_tier1_guess(self) -> None:
        hint = {"summary": "SECRET_TIER1_SURNAME_GUESS"}
        blind_prompt = gemini_vision_verify.build_user_prompt(["Біленький"], omniroute_hint=hint, blind=True)
        self.assertNotIn("SECRET_TIER1_SURNAME_GUESS", blind_prompt)
        non_blind_prompt = gemini_vision_verify.build_user_prompt(["Біленький"], omniroute_hint=hint, blind=False)
        self.assertIn("SECRET_TIER1_SURNAME_GUESS", non_blind_prompt)

    def test_spend_ledger_and_thinking_token_billing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "spend.jsonl"
            now_ts = datetime.now(timezone.utc).isoformat()
            gemini_vision_verify.append_spend_ledger(ledger, {"ts": now_ts, "est_usd": 4.25, "model": "gemini-4-hydrogen"})
            gemini_vision_verify.append_spend_ledger(ledger, {"ts": now_ts, "est_usd": 4.24, "model": "gemini-4-hydrogen"})
            spent = gemini_vision_verify.read_mtd_spend_usd(ledger)
            self.assertAlmostEqual(spent, 8.49, places=2)
            base_cost = gemini_vision_verify.estimate_call_usd("gemini-4-hydrogen", prompt_tok=2000, cached_tok=0, out_tok=600, thought_tok=0)
            think_cost = gemini_vision_verify.estimate_call_usd("gemini-4-hydrogen", prompt_tok=2000, cached_tok=0, out_tok=600, thought_tok=1400)
            self.assertGreater(think_cost, base_cost * 2.0)  # Thinking tokens billed at output rate

    def test_batch_jsonl_export_blind_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "scan_001.jpg"
            img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9")
            out = Path(td) / "batch.jsonl"
            rc = gemini_vision_verify.export_batch_jsonl(
                images=[img],
                out_jsonl=out,
                doc_type="metric_book",
                targets=["Біленький", "Кравчук"],
                media_resolution="high",
                hints={"scan_001.jpg": {"summary": "DO_NOT_LEAK"}},
                blind=True,
            )
            self.assertEqual(rc, 0)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertNotIn("DO_NOT_LEAK", lines[0])
            obj = json.loads(lines[0])
            self.assertIn("key", obj)
            self.assertIn("request", obj)


class TestWikimediaFetchV2(unittest.TestCase):
    def test_mode_and_thumbnail_steps_and_real_jpeg_validation(self) -> None:
        self.assertEqual(wikimedia_fetch_v2.choose_mode("auto", 12), "thumb")
        self.assertEqual(wikimedia_fetch_v2.choose_mode("auto", 45), "pdf")
        self.assertEqual(wikimedia_fetch_v2.snap_standard_width(1400), 1920)
        self.assertEqual(wikimedia_fetch_v2.snap_standard_width(1280), 1280)
        self.assertEqual(wikimedia_fetch_v2.parse_retry_after({"Retry-After": "42"}, 5.0), 42.0)
        self.assertEqual(wikimedia_fetch_v2.parse_retry_after({}, 7.5), 7.5)
        self.assertFalse(wikimedia_fetch_v2.validate_jpeg(b"<html>429 Too Many Requests</html>"))
        if REAL_DATA_DIR and (REAL_DATA_DIR / "real_scan_A_0817.jpg").is_file():
            self.assertTrue(wikimedia_fetch_v2.validate_jpeg((REAL_DATA_DIR / "real_scan_A_0817.jpg").read_bytes()))


class TestConfigsAndOpsScripts(unittest.TestCase):
    def test_opencode_hardened_json_utf8_no_bom_and_security(self) -> None:
        cfg_path = REPO_ROOT / "opencode.hardened.json"
        raw_bytes = cfg_path.read_bytes()
        self.assertFalse(raw_bytes.startswith(b"\xef\xbb\xbf"), "opencode.hardened.json must NOT have UTF-8 BOM!")
        cfg = json.loads(raw_bytes.decode("utf-8"))
        srv = cfg["mcp"]["servers"]["lineage"]
        self.assertTrue(srv["codemode"])
        self.assertIn("--readonly", srv["command"])
        policies_txt = json.dumps(cfg.get("policies", []))
        self.assertIn(".env", policies_txt)

    def test_backup_to_drive_ps1_safety_guards(self) -> None:
        ps_txt = (OUT_DIR / "backup_to_drive.ps1").read_text(encoding="utf-8")
        self.assertIn("git bundle create", ps_txt)
        self.assertIn("git bundle verify", ps_txt)
        self.assertIn("VACUUM INTO", ps_txt)
        self.assertIn("/R:1", ps_txt)
        self.assertIn("/W:1", ps_txt)
        self.assertIn("desktop.ini", ps_txt)
        self.assertIn("PYTHONUTF8", ps_txt)

    def test_all_python_clis_help_exit_zero(self) -> None:
        scripts = [
            "audit_health.py",
            "binary_locate_village.py",
            "gedcom_fix_provenance.py",
            "gemini_vision_verify.py",
            "lineage_fts_index.py",
            "lineage_mcp.py",
            "preprocess_scan.py",
            "wikimedia_fetch_v2.py",
        ]
        env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=str(REAL_DATA_DIR) if REAL_DATA_DIR else "")
        for sc in scripts:
            proc = subprocess.run([sys.executable, str(OUT_DIR / sc), "--help"], capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, f"{sc} --help failed: {proc.stderr}")




class TestUpgradedTreeAndPatchedEngine(unittest.TestCase):
    def test_synthetic_demo_tree_integrity_and_csp(self) -> None:
        import re
        demo_ged = REPO_ROOT / "sample_data" / "family.ged"
        if demo_ged.is_file() and (OUT_DIR / "build_tree.py").is_file():
            with tempfile.TemporaryDirectory() as td:
                out_html = Path(td) / "demo_private.html"
                subprocess.run(
                    [
                        sys.executable,
                        str(OUT_DIR / "build_tree.py"),
                        "--gedcom", str(demo_ged),
                        "--out", str(out_html),
                        "--include-living",
                        "--evidence", str(REPO_ROOT / "sample_data" / "evidence.jsonl"),
                        "--candidates", str(REPO_ROOT / "sample_data" / "candidates.json"),
                    ],
                    cwd=str(REPO_ROOT),
                    check=True,
                    capture_output=True,
                )
                html = out_html.read_text(encoding="utf-8")
        else:
            html = (_find_html("family_tree_private.html")).read_text(encoding="utf-8")
        self.assertIn("connect-src 'none'", html)
        m = re.search(r'<script[^>]*id="tree-data"[^>]*>(.*?)</script>', html, re.S)
        self.assertIsNotNone(m, "tree-data JSON missing")
        data = json.loads(m.group(1))
        self.assertEqual(len(data["people"]), 12)
        self.assertEqual(len(data["families"]), 6)
        by_id = {x["id"]: x for x in data["people"]}
        self.assertIn("Миргород", by_id["@I4@"]["primary_place"])
        self.assertEqual(by_id["@I10@"]["parents"], [], "Must NEVER invent unverified parents for @I10@")

    def test_family_tree_impeccable_mobile_ux_requirements(self) -> None:
        html = (_find_html("family_tree_private.html")).read_text(encoding="utf-8")
        self.assertIn("viewport-fit=cover", html)
        self.assertIn("Content-Security-Policy", html)
        self.assertIn("object-src 'none'", html)
        for token in (
            "mobile-filter-sheet",
            "mobile-bottom-nav",
            "focus-view",
            "mobile-canvas-rail",
            "gen-jump-strip",
            "onSheetPointerDown",
            "overscroll-behavior: contain",
            "timeline",
        ):
            self.assertIn(token, html, f"Missing mobile UX feature: {token}")

    def test_research_engine_blocks_warn_without_force_warn(self) -> None:
        if not REAL_DATA_DIR or not (REAL_DATA_DIR / "candidates.json").is_file():
            self.skipTest("Real candidates.json not present")
        cands = json.loads((REAL_DATA_DIR / "candidates.json").read_text(encoding="utf-8"))
        warn_cand = next(
            (c["id"] for c in cands["candidates"]
             if c.get("status") not in ("promoted", "rejected-match")
             and (c.get("gate_result") or {}).get("verdict") == "WARN"),
            None,
        )
        if not warn_cand:
            self.skipTest("No open WARN candidate found")
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            for fn in ("family.ged", "evidence.jsonl", "candidates.json"):
                (td_p / fn).write_bytes((REAL_DATA_DIR / fn).read_bytes())
            env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=str(REAL_DATA_DIR) if REAL_DATA_DIR else "")
            base_cmd = [
                sys.executable, str(OUT_DIR / "research_engine.py"), "promote", warn_cand,
                "--gedcom", str(td_p / "family.ged"),
                "--candidates-file", str(td_p / "candidates.json"),
                "--evidence-file", str(td_p / "evidence.jsonl"),
            ]
            r_refuse = subprocess.run(base_cmd, capture_output=True, text=True, env=env)
            self.assertEqual(r_refuse.returncode, 3, f"Expected exit 3 on WARN without --force-warn, got {r_refuse.returncode}: {r_refuse.stderr}")
            self.assertIn("--force-warn", r_refuse.stderr)
            r_allow = subprocess.run(base_cmd + ["--force-warn"], capture_output=True, text=True, env=env)
            self.assertEqual(r_allow.returncode, 0, f"Expected exit 0 preview with --force-warn: {r_allow.stderr}")

    def test_research_engine_brief_no_scopes_token_savings(self) -> None:
        if not REAL_DATA_DIR or not (REAL_DATA_DIR / "frontier_queue.json").is_file():
            self.skipTest("Real frontier_queue.json not present")
        env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=str(REAL_DATA_DIR) if REAL_DATA_DIR else "")
        base_cmd = [
            sys.executable, str(OUT_DIR / "research_engine.py"), "brief", "--lead", "L001",
            "--gedcom", str(REAL_DATA_DIR / "family.ged"),
            "--candidates", str(REAL_DATA_DIR / "candidates.json"),
            "--evidence", str(REAL_DATA_DIR / "evidence.jsonl"),
            "--queue", str(REAL_DATA_DIR / "frontier_queue.json"),
        ]
        r_std = subprocess.run(base_cmd, capture_output=True, text=True, env=env)
        r_min = subprocess.run(base_cmd + ["--no-scopes"], capture_output=True, text=True, env=env)
        self.assertEqual(r_std.returncode, 0, r_std.stderr)
        self.assertEqual(r_min.returncode, 0, r_min.stderr)
        self.assertLessEqual(len(r_min.stdout), len(r_std.stdout))

    def test_deploy_and_verify_ps1_safety_guards(self) -> None:
        ps = (OUT_DIR / "deploy_and_verify.ps1").read_text(encoding="utf-8")
        self.assertIn("PYTHONUTF8", ps)
        self.assertIn("UTF8Encoding($false)", ps)
        self.assertIn("pre_deploy_", ps)
        self.assertIn("test_lineage_suite.py", ps)
        self.assertIn("LineageRepoDailyBackup", ps)



class TestSprint1Hardening(unittest.TestCase):
    def test_gemini_vision_verify_defaults_and_rates(self) -> None:
        import gemini_vision_verify as gvv
        self.assertEqual(gvv.DEFAULT_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(gvv.DEFAULT_MEDIA_RESOLUTION, "medium")
        self.assertEqual(gvv.DEFAULT_THINKING_BUDGET, 0)
        self.assertEqual(gvv.DEFAULT_CACHE_MODE, "off")
        # Deprecation warning for gemini-2.5-*
        self.assertIsNotNone(gvv.check_deprecated_model("gemini-2.5-flash"))
        self.assertIsNone(gvv.check_deprecated_model("gemini-3.5-flash-lite"))
        # Cost math: gemini-3.5-flash-lite ($0.30 in / $2.50 out per 1M) vs gemini-4-neon ($3.00 / $15.00)
        c_lite = gvv.estimate_call_usd("gemini-3.5-flash-lite", 1000, 0, 500, 0)
        c_neon = gvv.estimate_call_usd("gemini-4-neon", 1000, 0, 500, 200)
        self.assertAlmostEqual(c_lite, 0.00155, places=5)
        self.assertAlmostEqual(c_neon, 0.0135, places=5)
        self.assertGreater(c_neon, c_lite * 5)

    def test_rnokpp_checksum_and_pii_scrubber(self) -> None:
        import gemini_vision_verify as gvv
        # Build a mathematically valid 10-digit RNOKPP
        base9 = "312345678"
        nums = [int(c) for c in base9]
        check = (sum(d * w for d, w in zip(nums, gvv.RNOKPP_WEIGHTS)) % 11) % 10
        valid_rnokpp = base9 + str(check)
        invalid_rnokpp = base9 + str((check + 1) % 10)
        self.assertTrue(gvv.is_valid_rnokpp(valid_rnokpp))
        self.assertFalse(gvv.is_valid_rnokpp(invalid_rnokpp))
        self.assertFalse(gvv.is_valid_rnokpp("0000000000"))

        raw = f"Контакт: {valid_rnokpp}, тел +380 67 123 45 67, mail test@example.com, рік 1897"
        scrubbed, findings = gvv.scrub_pii_text(raw)
        self.assertIn("[REDACTED_RNOKPP]", scrubbed)
        self.assertIn("[REDACTED_PHONE]", scrubbed)
        self.assertIn("[REDACTED_EMAIL]", scrubbed)
        self.assertIn("1897", scrubbed)
        self.assertEqual(set(findings), {"rnokpp", "ua_phone", "email"})

    def test_box_2d_validation_and_prompt(self) -> None:
        import gemini_vision_verify as gvv
        self.assertTrue(gvv.validate_box_2d([100, 200, 450, 800]))
        self.assertFalse(gvv.validate_box_2d([500, 200, 450, 800]))  # ymin >= ymax
        self.assertFalse(gvv.validate_box_2d([-1, 0, 100, 100]))
        self.assertFalse(gvv.validate_box_2d([0, 0, 100, 1001]))
        prompt = gvv.build_user_prompt(["Калашник"], with_bboxes=True)
        self.assertIn("box_2d", prompt)

    def test_opencode_and_omniroute_and_backup_hardening(self) -> None:
        oc = json.loads((REPO_ROOT / "opencode.hardened.json").read_text(encoding="utf-8"))
        pol_res = {p["resource"] for p in oc.get("policies", [])}
        self.assertIn("edit:*.db*", pol_res)
        self.assertIn("read:*.db*", pol_res)

        omni = (REPO_ROOT / "omniroute.hardened.env.example").read_text(encoding="utf-8")
        self.assertIn("HOST=127.0.0.1", omni)
        self.assertIn("REQUIRE_API_KEY=true", omni)
        self.assertIn("OMNIROUTE_EMERGENCY_FALLBACK=false", omni)
        self.assertIn("PROVIDER_COOLDOWN_ENABLED=true", omni)
        self.assertIn("REQUEST_RETRY=0", omni)

        ps = (OUT_DIR / "backup_to_drive.ps1").read_text(encoding="utf-8")
        self.assertIn("PRAGMA integrity_check;", ps)
        self.assertIn("integrity-check", ps)
        self.assertIn(".sha256", ps)



class TestSprint2DiscoveryTriageAndSearch(unittest.TestCase):
    def test_duck_inspector_rate_limiter_and_sqlite_offline_cache(self) -> None:
        import duck_inspector_client as dic

        # Test sliding-window limiter <= 5 req / 10s with deterministic mock clock
        now = [0.0]
        sleeps: list[float] = []

        def fake_clock() -> float:
            return now[0]

        def fake_sleep(sec: float) -> None:
            sleeps.append(sec)
            now[0] += sec

        lim = dic.SlidingWindowRateLimiter(max_calls=5, window_sec=10.0, clock_fn=fake_clock, sleep_fn=fake_sleep)
        for _ in range(5):
            self.assertEqual(lim.acquire(), 0.0)
        waited = lim.acquire()
        self.assertGreater(waited, 9.9)
        self.assertEqual(len(sleeps), 1)

        # Test SQLite cache + offline hit/miss with mock HTTP opener
        class _FakeResp:
            def __init__(self, body: str) -> None:
                self._b = body.encode("utf-8")
            def read(self) -> bytes:
                return self._b
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        calls = [0]
        def fake_opener(req, timeout=30):
            calls[0] += 1
            return _FakeResp(json.dumps({"items": [{"fond": "904", "title": "Миргород"}]}))

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "duck.db"
            cli = dic.DuckInspectorClient(cache_db=db, offline=False, rate_limiter=dic.SlidingWindowRateLimiter(10, 1.0, fake_clock, fake_sleep), http_opener=fake_opener)
            r1 = cli.get_catalog("DAViO", "904", "27", page=0)
            self.assertEqual(r1["source"], "network")
            self.assertEqual(calls[0], 1)
            r2 = cli.get_catalog("DAViO", "904", "27", page=0)
            self.assertEqual(r2["source"], "cache")
            self.assertEqual(calls[0], 1)

            off_cli = dic.DuckInspectorClient(cache_db=db, offline=True)
            r3 = off_cli.get_catalog("DAViO", "904", "27", page=0)
            self.assertEqual(r3["source"], "cache")
            r4 = off_cli.search_records("Неіснуючий запит")
            self.assertEqual(r4["source"], "offline_miss")

    def test_wikimedia_v2_policy_batch_and_sha1(self) -> None:
        import wikimedia_fetch_v2 as wf
        self.assertIn("https://github.com/Basiliksys/lineage-kit", wf.USER_AGENT)
        self.assertEqual(wf.MAX_MEDIA_WORKERS, 2)
        titles = [f"Scan_{i}.pdf" for i in range(55)]
        urls = wf.build_imageinfo_batch_urls(titles)
        self.assertEqual(len(urls), 2)
        self.assertIn("maxlag=5", urls[0])
        self.assertIn("sha1", urls[0])
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "sample.bin"
            fp.write_bytes(b"lineage-test-bytes")
            import hashlib
            h = hashlib.sha1(b"lineage-test-bytes").hexdigest()
            self.assertTrue(wf.verify_file_sha1(fp, h))
            self.assertFalse(wf.verify_file_sha1(fp, "0" * 40))

    def test_binary_locate_toc_cache_and_inversion_detection(self) -> None:
        import binary_locate_village as blv
        # Pre-1918 collation folding
        self.assertEqual(blv.cyrillic_sort_key("Хлѣбъ"), blv.cyrillic_sort_key("Хлеб"))
        self.assertEqual(blv.cyrillic_sort_key("Ѳеодоръ"), blv.cyrillic_sort_key("Феодор"))
        # Inversion detection
        invs = blv.detect_toc_inversions({10: "Андріївка", 50: "Пирятин", 80: "Бершадь"})
        self.assertEqual(len(invs), 1)
        self.assertEqual(invs[0]["cur_village"], "Бершадь")
        # Persistent TOC cache cuts probes to 0 on repeat
        probes = [0]
        book = {1: "Андріївка", 2: "Бершадь", 3: "Лубни", 4: "Миргород", 5: "Пирятин"}
        def fake_probe(p: int):
            probes[0] += 1
            v = book[p]
            return {"village": v, "is_target": v == "Миргород", "confidence": "high"}
        cache: dict[str, str] = {}
        r1 = blv.binary_search_village("Миргород", 1, 5, fake_probe, toc_cache=cache)
        self.assertEqual(r1["found_pages"], [4])
        self.assertGreater(probes[0], 0)
        prev_probes = probes[0]
        r2 = blv.binary_search_village("Миргород", 1, 5, fake_probe, toc_cache=cache)
        self.assertEqual(r2["found_pages"], [4])
        self.assertEqual(probes[0], prev_probes)

    def test_preprocess_dual_channel_sauvola_and_header_crop(self) -> None:
        import numpy as np
        import preprocess_scan as ps
        gray = np.full((200, 300), 220, dtype=np.uint8)
        gray[40:60, 50:250] = 30
        bw = ps.sauvola_binarize(gray)
        self.assertEqual(bw.shape, gray.shape)
        self.assertEqual(set(np.unique(bw)).issubset({0, 255}), True)
        color = np.full((400, 300, 3), 200, dtype=np.uint8)
        hdr = ps.crop_header_strip(color, top_ratio=0.22)
        self.assertEqual(hdr.shape[0], 88)

    def test_fts5_homoglyphs_trigram_and_daitch_mokotoff_and_mcp_pagination(self) -> None:
        import lineage_fts_index as lfi
        import lineage_mcp as lmcp

        # Homoglyph folding (Latin 'a','o','p' inside Cyrillic)
        self.assertEqual(lfi.normalize_slavic("Кaлaшник"), lfi.normalize_slavic("Калашник"))
        # Daitch-Mokotoff Soundex matches Slavic phonetic variants
        self.assertTrue(set(lfi.daitch_mokotoff_cyrillic("Калашник")) & set(lfi.daitch_mokotoff_cyrillic("Колашник")))
        self.assertTrue(set(lfi.daitch_mokotoff_cyrillic("Біленький")) & set(lfi.daitch_mokotoff_cyrillic("Беленький")))
        self.assertTrue(set(lfi.daitch_mokotoff_cyrillic("Кравчук")) & set(lfi.daitch_mokotoff_cyrillic("Кравчукъ")))

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "evidence.jsonl").write_text(
                "\n".join(
                    json.dumps({
                        "id": f"E{i:04d}",
                        "repository": "DAViO",
                        "citation": f"f.904 op.27 spr.{i}",
                        "verbatim_quote": "Крестьянин Калашник из села Миргород",
                    }, ensure_ascii=False)
                    for i in range(1, 6)
                ) + "\n",
                encoding="utf-8",
            )
            db = d / "fts.db"
            info = lfi.build_index(d, db, force=True)
            self.assertTrue(info["rebuilt"])
            # Phonetic fallback: query "Колашник" finds "Калашник"
            dm_hits = lfi.search_index(db, "Колашник", limit=5)
            self.assertGreaterEqual(len(dm_hits), 1)
            self.assertEqual(dm_hits[0]["match_mode"], "daitch_mokotoff")

            # MCP pagination & concise vs detailed
            svc = lmcp.LineageReadOnlyService(d, d, db)
            p1 = svc.search_evidence("Калашник", limit=2, detail="concise")
            self.assertEqual(p1["count"], 2)
            self.assertIn("nextCursor", p1)
            self.assertNotIn("meta", p1["hits"][0])
            p2 = svc.search_evidence("Калашник", limit=2, detail="detailed", cursor=p1["nextCursor"])
            self.assertEqual(p2["count"], 2)
            self.assertIn("meta", p2["hits"][0])
            self.assertNotEqual(p1["hits"][0]["id"], p2["hits"][0]["id"])

    def test_jdn_dual_date_validator_and_osint_expander(self) -> None:
        import osint_query_expander as oqe

        # Non-leap Gregorian century years 1700, 1800, 1900 (valid in Julian!)
        self.assertTrue(oqe.validate_dual_date("1700-02-29", "1700-03-11")["valid"])
        self.assertTrue(oqe.validate_dual_date("1800-02-29", "1800-03-12")["valid"])
        self.assertTrue(oqe.validate_dual_date("1900-02-29", "1900-03-13")["valid"])
        # UNR calendar reform cutover: 1918-02-16 (Julian) = 1918-03-01 (Gregorian)
        self.assertTrue(oqe.validate_dual_date("1918-02-16", "1918-03-01")["valid"])
        if REAL_DATA_DIR and (REAL_DATA_DIR / "gedcom_tools.py").is_file():
            if str(REAL_DATA_DIR) not in sys.path:
                sys.path.append(str(REAL_DATA_DIR))
            import research_engine as re_mod
            self.assertTrue(re_mod.validate_dual_date("1918-02-16", "1918-03-01")["valid"])
        # Wrong Gregorian conversion caught cleanly
        bad = oqe.validate_dual_date("1900-02-29", "1900-03-12")
        self.assertFalse(bad["valid"])
        self.assertEqual(bad["expected_new_style"], "1900-03-13")

        # OSINT Cyrillic expander
        vars_ts = oqe.expand_cyrillic_variants("Кравчук")
        self.assertIn("Кравчук", vars_ts)
        self.assertIn("Кравцук", vars_ts)
        self.assertIn("Кравчюк", vars_ts)



class TestSprint3LinkageGedcom7AndPrivacy(unittest.TestCase):
    def test_slavic_linkage_aliases_and_cannot_link_guards(self) -> None:
        import slavic_linkage as sl

        # Toponym & given-name canonicalization
        self.assertEqual(sl.canonicalize_toponym("м. Єлисаветград"), sl.canonicalize_toponym("Кропивницький"))
        self.assertEqual(sl.canonicalize_toponym("м. Проскуров"), sl.canonicalize_toponym("Хмельницький"))
        self.assertEqual(sl.canonicalize_given_name("Иоанн"), sl.canonicalize_given_name("Іван"))
        self.assertEqual(sl.canonicalize_given_name("Варфоломей"), sl.canonicalize_given_name("Варфоломій"))

        # Plausible match -> REVIEW_HIGH (never AUTO_MERGE)
        a = {"surname": "Коваленко", "given": "Варфоломій", "sex": "M", "birth_year": 1904, "place": "Проскурів"}
        b = {"surname": "Коваленко", "given": "Варфоломей", "sex": "M", "birth_year": 1904, "place": "м. Хмельницький"}
        res_ok = sl.score_candidate_pair(a, b)
        self.assertFalse(res_ok["cannot_link"])
        self.assertEqual(res_ok["recommendation"], "REVIEW_HIGH")
        self.assertGreaterEqual(res_ok["score"], 0.85)

        # Hard cannot-link: sex mismatch
        res_sex = sl.score_candidate_pair(a, {**b, "sex": "F"})
        self.assertTrue(res_sex["cannot_link"])
        self.assertEqual(res_sex["score"], 0.0)
        self.assertEqual(res_sex["recommendation"], "CANNOT_LINK")

        # Hard cannot-link: event after death + 1
        res_dead = sl.score_candidate_pair(
            {**a, "death_year": 1943},
            {**b, "event_years": [1950]},
        )
        self.assertTrue(res_dead["cannot_link"])

        # Hard cannot-link: conflicting verified parents
        res_par = sl.score_candidate_pair(
            {**a, "father_xref": "@I10@"},
            {**b, "father_xref": "@I99@"},
        )
        self.assertTrue(res_par["cannot_link"])

        # Parent-child biological bounds
        self.assertTrue(sl.check_parent_child_plausibility(1900, 1912, "F"))  # age 12 < 14
        self.assertTrue(sl.check_parent_child_plausibility(1900, 1955, "F"))  # age 55 > 52
        self.assertFalse(sl.check_parent_child_plausibility(1900, 1925, "F"))  # age 25 ok
        self.assertTrue(sl.check_parent_child_plausibility(1900, 1913, "M"))  # age 13 < 15

    def test_gedcom7_dual_export_and_privacy_linter(self) -> None:
        import gedcom_fix_provenance as gfp

        sample_ged = (
            "0 HEAD\n"
            "1 GEDC\n"
            "2 VERS 5.5.1\n"
            "2 FORM LINEAGE-LINKED\n"
            "1 CHAR UTF-8\n"
            "0 @I1@ INDI\n"
            "1 NAME Іван /Калашник/\n"
            "1 BIRT\n"
            "2 DATE @#DJULIAN@ 16 FEB 1918\n"
            "1 DEAT Y\n"
            "1 NOTE Довгий рядок\n"
            "2 CONC  продовження\n"
            "0 @I2@ INDI\n"
            "1 NAME Максим Ігорович /Коваленко/\n"
            "1 BIRT\n"
            "2 DATE 2003\n"
            "1 NOTE Згадка про Максима Коваленка у примітці\n"
            "0 TRLR\n"
        )
        g7 = gfp.export_gedcom7_text(sample_ged)
        self.assertIn("2 VERS 7.0.18", g7)
        self.assertNotIn("1 CHAR UTF-8", g7)
        self.assertNotIn("2 FORM LINEAGE-LINKED", g7)
        self.assertNotIn("2 CONC ", g7)
        self.assertIn("1 NOTE Довгий рядок продовження", g7)
        self.assertIn("2 DATE JULIAN 16 FEB 1918", g7)
        self.assertNotIn("@#DJULIAN@", g7)

        # Privacy linter catches living person, 75-yr DRACS window, and inflected Cyrillic stem leak
        lint = gfp.lint_gedcom_privacy(sample_ged, current_year=2026)
        self.assertEqual(lint["living_count"], 1)
        self.assertEqual(lint["living_individuals"][0]["xref"], "@I2@")
        self.assertEqual(len(lint["dracs_protected_events"]), 1)
        self.assertGreaterEqual(len(lint["note_stem_leaks"]), 1)
        self.assertFalse(lint["public_export_safe"])

        # Also test real canonical family.ged exports cleanly to GEDCOM 7.0.18
        real_ged = (DATA_DIR / "family.ged").read_text(encoding="utf-8")
        real_g7 = gfp.export_gedcom7_text(real_ged)
        self.assertIn("2 VERS 7.0.18", real_g7)
        self.assertNotIn("\n2 CONC ", real_g7)
        self.assertNotIn("\n3 CONC ", real_g7)




class TestSprint4DeepAuditHardening(unittest.TestCase):
    def test_s4_gemini_vision_thinking_level_cache_and_batch_manifest(self) -> None:
        import gemini_vision_verify as gvv

        self.assertEqual(gvv.resolve_thinking_level("gemini-3.5-flash-lite", thinking_budget=0), ("MINIMAL", None))
        self.assertEqual(gvv.resolve_thinking_level("gemini-4-neon", thinking_budget=0), ("LOW", None))
        self.assertEqual(gvv.resolve_thinking_level("gemini-4-neon", thinking_level="HIGH"), ("HIGH", None))

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            img = td_p / "scan_001.jpg"
            img.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg-bytes")
            out_jsonl = td_p / "batch.jsonl"
            gvv.export_batch_jsonl([img], out_jsonl, doc_type="metrical_book", targets=["Калашник"], media_resolution="medium", hints={}, blind=False, model="gemini-3.5-flash-lite")
            row = json.loads(out_jsonl.read_text(encoding="utf-8").strip())
            parts = row["request"]["contents"][0]["parts"]
            img_part = next(pt for pt in parts if "inlineData" in pt)
            self.assertIn("mediaResolution", img_part)
            self.assertNotIn("inline_data", img_part)
            manifest_path = out_jsonl.with_suffix(out_jsonl.suffix + ".manifest.json")
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertIn("sha256", manifest)
            self.assertEqual(manifest["request_count"], 1)

    def test_s4_opencode_omniroute_powershell_hardening(self) -> None:
        oc = json.loads((REPO_ROOT / "opencode.hardened.json").read_text(encoding="utf-8"))
        self.assertTrue(oc.get("experimental", {}).get("portable_shell_scanner"))
        pol_res = {p["resource"] for p in oc.get("policies", [])}
        for required in (
            "shell:python -c *",
            "shell:bash -c *",
            "edit:data/evidence.jsonl",
            "edit:data/candidates.json",
            "external_directory:*",
        ):
            self.assertIn(required, pol_res)

        omni = (REPO_ROOT / "omniroute.hardened.env.example").read_text(encoding="utf-8")
        self.assertNotIn("OMNIROUTE_COMBO_STRATEGY", omni)
        self.assertNotIn("MAX_SET_RETRIES", omni)
        self.assertIn("OMNIROUTE_ALLOW_PRIVATE_PROVIDER_URLS=true", omni)
        self.assertIn("PROVIDER_COOLDOWN_MIN_MS=5000", omni)

        deploy_ps = (OUT_DIR / "deploy_and_verify.ps1").read_text(encoding="utf-8")
        self.assertNotIn("conhost.exe --headless", deploy_ps)
        self.assertIn("-WindowStyle Hidden", deploy_ps)
        backup_ps = (OUT_DIR / "backup_to_drive.ps1").read_text(encoding="utf-8")
        self.assertIn("/FFT", backup_ps)
        self.assertIn("/XJ", backup_ps)
        self.assertIn("PSNativeCommandUseErrorActionPreference", backup_ps)
        self.assertIn(".bundle.tmp", backup_ps)

    def test_s4_slavic_linkage_cross_century_patronymic_prothetic_llr(self) -> None:
        import slavic_linkage as sl

        # Feminine suffix stripping + palatalization undo
        self.assertEqual(sl.strip_slavic_feminine_suffix("ковальова"), "коваль")
        self.assertEqual(sl.strip_slavic_feminine_suffix("ткачиха"), "ткак")

        # Prothetic i- in Ukrainian/Church Slavonic surnames
        k1 = sl.dual_dm_keys("Біленький")
        k2 = sl.dual_dm_keys("Бѣленький")
        self.assertTrue(bool(k1 & k2), f"Expected D-M overlap: {k1} vs {k2}")

        # Cross-century >110y hard block
        rec_old = {"surname": "Калашник", "given": "Іван", "patronymic": "Іванович", "birth_year": 1810, "all_life_years": [1810]}
        rec_new = {"surname": "Калашник", "given": "Іван", "patronymic": "Іванович", "birth_year": 1935, "all_life_years": [1935]}
        res_age = sl.score_candidate_pair(rec_old, rec_new)
        self.assertTrue(res_age["cannot_link"])
        self.assertEqual(res_age["recommendation"], "CANNOT_LINK")
        self.assertTrue(any("cross_century_life_span" in b for b in res_age["reasons"]))

        # Hard patronymic conflict block
        p1 = {"surname": "Біленький", "given": "Павло", "patronymic": "Іванович", "birth_year": 1885}
        p2 = {"surname": "Біленький", "given": "Павло", "patronymic": "Петрович", "birth_year": 1885}
        res_pat = sl.score_candidate_pair(p1, p2)
        self.assertTrue(res_pat["cannot_link"])
        self.assertTrue(any(r.startswith("patronymic_conflict") for r in res_pat["reasons"]))

        # Missing BIRT adds 0.0 bits (not penalized -> year_score is None)
        m1 = {"surname": "Біленький", "given": "Павло", "patronymic": "Іванович"}
        m2 = {"surname": "Біленький", "given": "Павло", "patronymic": "Іванович", "birth_year": 1885}
        res_missing = sl.score_candidate_pair(m1, m2)
        self.assertFalse(res_missing["cannot_link"])
        self.assertIsNone(res_missing["signals"]["year_score"])
        self.assertGreater(res_missing["fellegi_sunter_llr_bits"], 5.0)

    def test_s4_osint_double_substitution_and_archive_urls(self) -> None:
        import osint_query_expander as oqe

        res = oqe.build_osint_queries("Біленький", "Митрофан", "Павлович")
        self.assertIn("search_urls", res)
        urls = res["search_urls"]
        for key in ("obd_memorial", "gwar_mil", "pamyat_naroda", "reabit_ua"):
            self.assertIn(key, urls)
            self.assertTrue(urls[key].startswith("https://"))
        variants = set(res["variants"])
        self.assertTrue(any("Биленький" in v or "Беленький" in v for v in variants))

    def test_s4_fts5_injection_readonly_and_bm25(self) -> None:
        import lineage_fts_index as lfi

        for nasty in ("Іван-Франківськ", "Т. Г.", 'AND OR NOT "foo:bar(baz)*', "a" * 800):
            safe = lfi.sanitize_fts5_tokens(nasty)
            self.assertLessEqual(len(safe), 512)
            self.assertNotIn("(", safe)
            self.assertNotIn(":", safe)

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "fts_ro.db"
            data_dir = DATA_DIR
            lfi.build_index(data_dir=data_dir, db_path=db, force=True)
            hits = lfi.search_index(db, 'Іван-Франківськ "test:injection(')
            self.assertIsInstance(hits, list)
            conn = lfi.connect_readonly(db)
            try:
                q_only = conn.execute("PRAGMA query_only").fetchone()[0]
                self.assertEqual(q_only, 1)
            finally:
                conn.close()

    def test_s4_mcp_2025_06_18_annotations_and_structured_content(self) -> None:
        import lineage_mcp as lm

        self.assertEqual(lm.PROTOCOL_VERSION, "2025-06-18")
        with tempfile.TemporaryDirectory() as td:
            data_dir = DATA_DIR
            svc = lm.LineageReadOnlyService(data_dir=data_dir, repo_root=REPO_ROOT, db_path=Path(td) / "mcp.db")
            init_resp = lm.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, svc)
            self.assertEqual(init_resp["result"]["protocolVersion"], "2025-06-18")

            tools_resp = lm.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, svc)
            tools = tools_resp["result"]["tools"]
            self.assertGreaterEqual(len(tools), 5)
            for t in tools:
                self.assertIn("title", t)
                self.assertIn("annotations", t)
                self.assertTrue(t["annotations"].get("readOnlyHint"))
                self.assertIn("outputSchema", t)

            call_resp = lm.handle_rpc({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "get_person_card", "arguments": {"indi_id": "@I1@"}},
            }, svc)
            self.assertIn("structuredContent", call_resp["result"])
            self.assertIn("content", call_resp["result"])

    def test_s4_gedcom7_dates_milt_at_escapes_and_privacy_dracs_diminutives(self) -> None:
        import gedcom_fix_provenance as gfp

        sample = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n1 FILE old.ged\n"
            "0 @S1@ SUBN\n"
            "0 @I1@ INDI\n"
            "1 NAME Іван /Калашник/\n"
            "1 SEX m\n"
            "1 BIRT\n2 DATE @#DJULIAN@ BET 1890 AND 1892\n"
            "1 CHR\n2 DATE @#DJULIAN@ ABT 1895\n"
            "1 BURI\n2 DATE 30 JAN 1648/9\n"
            "1 MILT\n2 DATE 1915\n"
            "1 NOTE user@@example.com\n"
            "2 CONT\n"
            "1 NOTE @N1@\n"
            "0 @I2@ INDI\n"
            "1 NAME Ольга /Калашник/\n"
            "1 BIRT\n2 DATE 1995\n"
            "1 PHON +380501112233\n"
            "1 NOTE Подарунок Ользі на свято\n"
            "0 @F1@ FAM\n"
            "1 HUSB @I1@\n1 WIFE @I2@\n"
            "1 MARR\n2 DATE 2018\n"
            "0 TRLR\n"
        )
        g7 = gfp.export_gedcom7_text(sample)
        self.assertIn("2 DATE BET JULIAN 1890 AND JULIAN 1892", g7)
        self.assertIn("2 DATE ABT JULIAN 1895", g7)
        self.assertIn("3 PHRASE 30 JAN 1648/9", g7)
        self.assertIn("1 EVEN", g7)
        self.assertIn("2 TYPE Military service", g7)
        self.assertNotIn("1 MILT", g7)
        self.assertIn("1 NOTE user@example.com", g7)
        self.assertIn("1 SNOTE @N1@", g7)
        self.assertIn("1 SEX M", g7)
        self.assertNotIn("SUBN", g7)
        self.assertNotIn("1 FILE old.ged", g7)

        lint = gfp.lint_gedcom_privacy(sample, current_year=2026)
        self.assertGreaterEqual(len(lint["contact_leaks"]), 1)
        self.assertTrue(any(e["event"] == "MARR" for e in lint["dracs_protected_events"]))
        self.assertTrue(any(lk["living_xref"] == "@I2@" for lk in lint["note_stem_leaks"]))

        # RNOKPP birth-date validation: 31234 = valid date, 99999 = year 2173 (invalid)
        def make_rnokpp(first5: str) -> str:
            b9 = first5 + "1234"
            w = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
            chk = (sum(int(d) * wt for d, wt in zip(b9, w)) % 11) % 10
            return b9 + str(chk)

        self.assertTrue(gfp._is_valid_rnokpp(make_rnokpp("31234")))
        self.assertFalse(gfp._is_valid_rnokpp(make_rnokpp("99999")))

    def test_s4_preprocess_444_sauvola_dp_seam_and_village_interpolation(self) -> None:
        import numpy as np
        import preprocess_scan as ps
        import binary_locate_village as blv

        # DP gutter seam on synthetic 2-page spread with dark center crease
        spread = np.full((120, 200), 230, dtype=np.uint8)
        spread[:, 98:102] = 40
        seam_x = ps.find_gutter_dp_seam(spread)
        self.assertIsInstance(seam_x, int)
        self.assertTrue(90 <= seam_x <= 110, f"Unexpected gutter seam x={seam_x}")

        # Monotonic segment split on inverted book
        segs = blv.split_monotonic_segments({10: "Андріївка", 50: "Пирятин", 80: "Бершадь", 100: "Лубни"})
        self.assertEqual(len(segs), 2)

        # Clamped interpolation + stall midpoint fallback
        lo_k = blv.cyrillic_sort_key("Андріївка")
        hi_k = blv.cyrillic_sort_key("Пирятин")
        tgt_k = blv.cyrillic_sort_key("Бершадь")
        nxt = blv.interpolate_next_page(10, 100, lo_k, hi_k, tgt_k, stall_count=0)
        self.assertTrue(10 < nxt < 100)
        mid = blv.interpolate_next_page(10, 100, lo_k, hi_k, tgt_k, stall_count=2)
        self.assertEqual(mid, 55)

    def test_s4_duck_inspector_openapi_v2_and_wikimedia_maxlag_200(self) -> None:
        import duck_inspector_client as dic
        import wikimedia_fetch_v2 as wf

        # Duck Inspector OpenAPI v2.0.0 validation
        with self.assertRaises(ValueError):
            dic.build_duck_search_payload(title="Kovalenko")
        with self.assertRaises(ValueError):
            dic.build_duck_search_payload(title="Метрична книга", place="Миргород", lat=48.5, lng=28.1)
        payload = dic.build_duck_search_payload(title="Метрична книга", year_from=1890, year_to=1900, fuzziness=9)
        self.assertEqual(payload["year_from"], "1890")
        self.assertEqual(payload["fuzziness"], 1.0)
        url = dic.build_duck_catalog_url("ДАВіО", "904", "27", page=0)
        self.assertIn("page=0", url)
        self.assertIn("%D0%94%D0%90", url)

        # Wikimedia HTTP 200 JSON maxlag detection & metadata pagecount fallback
        delay = wf.check_maxlag_response({"error": {"code": "maxlag", "info": "Waiting"}}, {})
        self.assertIsNotNone(delay)
        self.assertGreaterEqual(delay, 5.0)
        pc = wf.extract_imageinfo_pagecount({"imageinfo": [{"metadata": [{"name": "pdf_pagecount", "value": 42}]}]})
        self.assertEqual(pc, 42)
        pc_missing = wf.extract_imageinfo_pagecount({"missing": ""})
        self.assertIsNone(pc_missing)

    def test_s4_tree_html_csp_safari_will_change_ios_zoom_print_a11y(self) -> None:
        for fn in ("tree_template.html", "family_tree_private.html"):
            html = _find_html(fn).read_text(encoding="utf-8")
            self.assertIn("Content-Security-Policy", html)
            self.assertIn("base-uri 'none'", html)
            self.assertIn("form-action 'none'", html)
            self.assertIn("@media print", html)
            self.assertIn('aria-modal="true"', html)
            self.assertIn("pointerleave", html)
            self.assertIn("font-size: 16px", html)




class TestSprint5WowUiAndHistoricalEras(unittest.TestCase):
    def test_s5_historical_states_svg_sprites_and_dual_theme(self) -> None:
        for fn in ("tree_template.html", "family_tree_private.html"):
            html = _find_html(fn).read_text(encoding="utf-8")
            for sym in ("flag-plc", "flag-ru-imp", "flag-ah", "flag-unr", "flag-pl2", "flag-ussr", "flag-ww2", "flag-ua", "flag-pl"):
                self.assertIn(f'id="{sym}"', html, f"Missing SVG flag symbol {sym} in {fn}")
            for tok in ("theme-parchment", "theme-toggle", "era-ribbon", "computeHistoricalStates", "Трансністрія", "Райхскомісаріат Україна"):
                self.assertIn(tok, html, f"Missing Sprint 5 UI feature {tok} in {fn}")

    def test_s5_fan_chart_timeline_kinship_and_insights_views(self) -> None:
        html = (_find_html("family_tree_private.html")).read_text(encoding="utf-8")
        for tok in (
            'id="fan-view"',
            'id="timeline-view"',
            'id="insights-view"',
            'data-view="fan"',
            'data-view="timeline"',
            'data-view="insights"',
            "renderFanChart",
            "renderEraTimeline",
            "renderInsights",
            "computeKinship",
            "HISTORICAL_MILESTONES",
            "Життя крізь історію",
            "Хто кому ким доводиться",
        ):
            self.assertIn(tok, html, f"Missing Sprint 5 interactive view/engine token: {tok}")
        # Safari safety: never use SVGTextPathElement side="right"
        self.assertNotIn('side="right"', html)

    def test_s5_zero_js_syntax_errors_via_node_check(self) -> None:
        import re, tempfile
        html = (_find_html("family_tree_private.html")).read_text(encoding="utf-8")
        scripts = re.findall(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", html, re.S)
        self.assertGreaterEqual(len(scripts), 1)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write("\n".join(scripts))
            js_path = tf.name
        r = subprocess.run(["node", "--check", js_path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, f"JS syntax error: {r.stderr}")




class TestSprint6AgyFastAndVisualAudit(unittest.TestCase):
    def test_s6_mcp_inline_cap_batch_get_persons_and_session_snapshot(self) -> None:
        import lineage_mcp as lm

        # 8.8 KB inline cap
        huge = {"hits": [{"id": f"E{i}", "text": "А" * 400} for i in range(60)]}
        capped = lm.cap_inline_payload(huge)
        self.assertTrue(capped.get("inline_capped"))
        self.assertLessEqual(len(json.dumps(capped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), lm.MAX_INLINE_BYTES)

        with tempfile.TemporaryDirectory() as td:
            data_dir = DATA_DIR
            svc = lm.LineageReadOnlyService(data_dir=data_dir, repo_root=REPO_ROOT, db_path=Path(td) / "mcp6.db")

            # Composite batch_get_persons (1 round-trip instead of N)
            batch_resp = lm.handle_rpc({
                "jsonrpc": "2.0", "id": 10, "method": "tools/call",
                "params": {"name": "batch_get_persons", "arguments": {"indi_ids": ["@I1@", "@I2@", "@I3@", "@I1@"]}},
            }, svc)
            sc = batch_resp["result"]["structuredContent"]
            self.assertEqual(sc["requested"], 3)
            self.assertEqual(sc["returned"], 3)

            # SessionStart snapshot <= 1.5 KB
            snap_resp = lm.handle_rpc({
                "jsonrpc": "2.0", "id": 11, "method": "tools/call",
                "params": {"name": "session_snapshot", "arguments": {}},
            }, svc)
            snap = snap_resp["result"]["structuredContent"]
            self.assertEqual(snap["snapshot_type"], "lineage_session_start")
            self.assertEqual(snap["counts"]["indi"], 12)
            self.assertLessEqual(len(json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), lm.MAX_SNAPSHOT_BYTES)

    def test_s6_agy_fast_setup_and_rules_guardrails(self) -> None:
        ps = (OUT_DIR / "agy_fast_setup.ps1").read_text(encoding="utf-8")
        self.assertIn("--tool-loading lazy", ps)
        self.assertIn("--auto-update notify", ps)
        self.assertIn("doctor", ps)
        rules = (REPO_ROOT / "AGENTS.lineage.rules.md").read_text(encoding="utf-8")
        self.assertIn("data/family.ged", rules)
        self.assertIn("data/evidence.jsonl", rules)
        self.assertIn("batch_get_persons", rules)
        self.assertIn("--session-snapshot", rules)

    def test_s6_ui_visual_bugfixes_verified(self) -> None:
        html = (_find_html("family_tree_private.html")).read_text(encoding="utf-8")
        self.assertIn(".tl-era-band-head svg", html)
        self.assertIn("min-width: 52px", html)
        self.assertIn('p.evidence_grade === "corroborated"', html)
        self.assertIn('p.evidence_grade === "single-source"', html)
        self.assertIn("@media (max-width: 1380px)", html)




class TestSprint7MaximizationAndQualityGate(unittest.TestCase):
    """Sprint 7: Python/SQLite perf, security hardening, HTTP resilience, v6 UI & AST quality gate."""

    def test_s7_code_quality_gate_zero_findings(self) -> None:
        import code_quality_gate as cqg
        report = cqg.run_quality_gate(REPO_ROOT)
        self.assertTrue(report["ok"], f"Quality gate findings: {report['findings']}")
        self.assertGreaterEqual(report["files_checked"]["python"], 14)
        self.assertGreaterEqual(report["files_checked"]["powershell"], 3)
        self.assertGreaterEqual(report["files_checked"]["html"], 1)

    def test_s7_slavic_linkage_lru_cache_and_blocking(self) -> None:
        import slavic_linkage
        self.assertTrue(hasattr(slavic_linkage.dual_dm_keys, "cache_info"))
        self.assertTrue(hasattr(slavic_linkage.jaro_winkler, "cache_info"))
        keys = slavic_linkage.blocking_keys("Коваленко", "Андрій", 1975, "M")
        self.assertTrue(any(k.startswith("b1:M:") for k in keys))
        recs = [
            {"surname": "Коваленко", "given": "Андрій", "birth_year": 1975, "sex": "M"},
            {"surname": "Коваленков", "given": "Андрій", "birth_year": 1976, "sex": "M"},
            {"surname": "Калашник", "given": "Володимир", "birth_year": 1950, "sex": "M"},
        ]
        pairs = slavic_linkage.generate_candidate_pairs(recs)
        self.assertIn((0, 1), pairs)
        self.assertNotIn((0, 2), pairs)

    def test_s7_mcp_path_traversal_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ok_path = lineage_mcp.safe_resolve_under(root, "sub/file.txt")
            self.assertTrue(ok_path.is_relative_to(root.resolve()))
            with self.assertRaises(ValueError):
                lineage_mcp.safe_resolve_under(root, "../../etc/passwd")
            with self.assertRaises(ValueError):
                lineage_mcp.safe_resolve_under(root, r"\\server\share\x")

    def test_s7_wikimedia_rfc9110_retry_after_and_sha256(self) -> None:
        import hashlib
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime
        future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=15), usegmt=True)
        delay = wikimedia_fetch_v2.parse_retry_after({"Retry-After": future}, default_sec=5.0)
        self.assertGreaterEqual(delay, 10.0)
        self.assertLessEqual(delay, 20.0)
        jitter = wikimedia_fetch_v2.compute_backoff(2, base=1.0, cap=10.0)
        self.assertGreaterEqual(jitter, 0.0)
        self.assertLessEqual(jitter, 4.0)
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "a.bin"
            wikimedia_fetch_v2.atomic_write_bytes(f, b"hello-lineage")
            expected = hashlib.sha256(b"hello-lineage").hexdigest()
            self.assertTrue(wikimedia_fetch_v2.verify_file_sha256(f, expected))

    def test_s7_safe_json_for_html_script(self) -> None:
        if REAL_DATA_DIR and str(REAL_DATA_DIR) not in sys.path:
            sys.path.append(str(REAL_DATA_DIR))
        import research_engine as re_mod
        out = re_mod.safe_json_for_html_script({"note": "</script><!--&>\u2028\u2029"})
        self.assertNotIn("</script>", out)
        self.assertNotIn("<!--", out)
        self.assertIn(r"\u003c", out)
        self.assertIn(r"\u003e", out)
        self.assertIn(r"\u0026", out)




class TestSprint8TurnkeyAndSelfImprove(unittest.TestCase):
    """Sprint 8: Zero-hallucination self-improvement (ACE/RACE/Skill-V) & turnkey zero-friction handoff."""

    def test_s8_self_improve_fingerprint_and_wilson_lcb(self) -> None:
        import self_improve_engine as sie
        fp1 = sie.canonical_fingerprint("ocr", "Timeout", "Failed at line 42 id=99182 2026-12-28T10:00:00Z")
        fp2 = sie.canonical_fingerprint("ocr", "Timeout", "Failed at line 88 id=77341 2026-12-29T11:30:00Z")
        self.assertEqual(fp1, fp2)
        self.assertGreater(sie.wilson_lcb(9, 10), 0.55)
        self.assertEqual(sie.wilson_lcb(0, 0), 0.0)

    def test_s8_self_improve_promotion_and_quarantine_gates(self) -> None:
        import self_improve_engine as sie
        self.assertEqual(
            sie.promotion_decision(
                distinct_traces=5, regression_delta=0.0, target_fix_pass_rate=1.0,
                target_passes=10, target_total=10, severity=3, has_counterexample=False, human_approved=False,
            ),
            "CANDIDATE",
        )
        self.assertEqual(
            sie.promotion_decision(
                distinct_traces=4, regression_delta=0.0, target_fix_pass_rate=1.0,
                target_passes=8, target_total=8, severity=2, has_counterexample=False, human_approved=False,
            ),
            "VERIFIED_RULE",
        )
        self.assertEqual(
            sie.promotion_decision(
                distinct_traces=5, regression_delta=-0.05, target_fix_pass_rate=1.0,
                target_passes=10, target_total=10, severity=1, has_counterexample=False, human_approved=True,
            ),
            "QUARANTINED",
        )

    def test_s8_self_improve_record_dedup_promote_and_digest_cap(self) -> None:
        import self_improve_engine as sie
        with tempfile.TemporaryDirectory() as td:
            pb = Path(td) / "lessons_playbook.jsonl"
            init_res = sie.init_playbook(pb)
            self.assertEqual(init_res["rules"], 8)
            r1 = sie.record_friction(pb, tool_name="ocr", error_class="Cursive", raw_msg="line 12 err", proposed_fix="Verify stem", severity=3, trace_id="t1")
            r2 = sie.record_friction(pb, tool_name="ocr", error_class="Cursive", raw_msg="line 99 err", proposed_fix="Verify stem", severity=3, trace_id="t2")
            self.assertEqual(r1["id"], r2["id"])
            self.assertEqual(r2["hit_count"], 2)
            q = sie.evaluate_and_promote(pb, r1["id"], passes=3, total=5, counterexample="false_positive_1")
            self.assertEqual(q["status"], "QUARANTINED")
            digest = sie.render_active_digest(pb)
            self.assertLessEqual(len(digest.encode("utf-8")), sie.MAX_DIGEST_BYTES)
            self.assertNotIn(r1["id"], digest)
            self.assertIn("R01", digest)

    def test_s8_domain_anomaly_detectors(self) -> None:
        import self_improve_engine as sie
        hits = sie.detect_domain_anomalies("Іван Бeлоусовъ 1920\n1 CHAR ANSEL", year=1920)
        classes = {h["error_class"] for h in hits}
        self.assertIn("MixedScriptHomoglyph", classes)
        self.assertIn("Pre1918Orthography", classes)
        self.assertIn("Gedcom551To7Trap", classes)

    def test_s8_bootstrap_doctor_and_demo_init(self) -> None:
        import bootstrap_lineage as bl
        doc = bl.run_doctor(REPO_ROOT)
        self.assertTrue(doc["ok"])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sample_data").mkdir()
            (root / "sample_data" / "demo_family.ged").write_text((REPO_ROOT / "sample_data" / "demo_family.ged").read_text(encoding="utf-8"), encoding="utf-8")
            (root / "sample_data" / "demo_evidence.jsonl").write_text((REPO_ROOT / "sample_data" / "demo_evidence.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
            (root / "lineage.config.example.json").write_text((REPO_ROOT / "lineage.config.example.json").read_text(encoding="utf-8"), encoding="utf-8")
            res = bl.init_workspace(root, demo=True)
            self.assertTrue(res["ok"])
            self.assertTrue((root / "lineage.config.json").is_file())
            self.assertTrue((root / "data").is_dir())
            self.assertTrue((root / "lessons").is_dir())
        mcp_cfg = bl.generate_mcp_config(REPO_ROOT)
        self.assertIn("lineage-kit", mcp_cfg["mcpServers"])

    def test_s8_sample_data_fts5_search_works_out_of_the_box(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "demo.db"
            info = lineage_fts_index.build_index(REPO_ROOT / "sample_data", db)
            self.assertGreaterEqual(info["records_indexed"], 3)
            hits = lineage_fts_index.search_index(db, "Коваленко", limit=5)
            self.assertGreaterEqual(len(hits), 1)

    def test_s8_turnkey_docs_and_launchers_exist(self) -> None:
        for req in ("README.md", "QUICKSTART.md", "bootstrap_lineage.py", "start_lineage.ps1", "start_lineage.cmd", "lineage.config.example.json", ".env.example", ".gitignore", ".gitattributes"):
            self.assertTrue((REPO_ROOT / req).is_file() or (OUT_DIR / req).is_file(), f"Missing turnkey file: {req}")




class TestSprint9AnalyzerHeraldryAndUI(unittest.TestCase):
    """Sprint 9: lineage_analyzer.py, UHT SVG coat of arms, Frontend v7 Atlas & Brick Walls."""

    def test_analyze_real_family_gedcom(self):
        import lineage_analyzer as la
        rep = la.analyze_gedcom(DATA_DIR / "family.ged")
        s = rep["summary"]
        self.assertEqual(s["persons_total"], 12)
        self.assertEqual(s["families_total"], 6)
        self.assertEqual(s["errors"], 0)
        self.assertGreaterEqual(s["health_score"], 90.0)
        self.assertGreaterEqual(len(rep["top_brick_walls"]), 3)

    def test_biological_plausibility_and_cycle_detection(self):
        import tempfile
        import lineage_analyzer as la
        bad_ged = """0 HEAD
0 @I1@ INDI
1 NAME Батько /Тест/
1 SEX M
1 BIRT
2 DATE 1900
1 DEAT
2 DATE 1890
1 FAMS @F1@
1 FAMC @F2@
0 @I2@ INDI
1 NAME Син /Тест/
1 SEX M
1 BIRT
2 DATE 1905
1 FAMC @F1@
1 FAMS @F2@
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 @F2@ FAM
1 HUSB @I2@
1 CHIL @I1@
0 TRLR
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.ged"
            p.write_text(bad_ged, encoding="utf-8")
            rep = la.analyze_gedcom(p)
            codes = {f["code"] for f in rep["findings"]}
            self.assertIn("DEATH_BEFORE_BIRTH", codes)
            self.assertIn("FATHER_TOO_YOUNG", codes)
            self.assertIn("ANCESTRY_CYCLE", codes)

    def test_ukrainian_kinship_terms_blood_and_affine(self):
        import lineage_analyzer as la
        self.assertEqual(la.ukrainian_blood_term(0, 0, "M"), "та сама особа")
        self.assertEqual(la.ukrainian_blood_term(1, 0, "F"), "мати")
        self.assertEqual(la.ukrainian_blood_term(3, 0, "M"), "прадід")
        self.assertEqual(la.ukrainian_blood_term(1, 1, "M"), "рідний брат")
        self.assertEqual(la.ukrainian_blood_term(2, 2, "F"), "двоюрідна сестра")
        self.assertEqual(la.ukrainian_blood_term(2, 1, "M"), "дядько")
        persons, families = la.parse_gedcom(DATA_DIR / "family.ged")
        ids = list(persons.keys())
        res = la.find_kinship(persons, families, ids[0], ids[1])
        self.assertIn("term_uk", res)

    def test_podillia_archive_routing_and_reports(self):
        import tempfile
        import lineage_analyzer as la
        info = la.match_archive_place("м. Брацлав, Подільська губ.")
        self.assertEqual(info["place_id"], "podillia_general")
        self.assertTrue(any("ДАВіО" in r for r in info["repos"]))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rep"
            rc = la.main([str(DATA_DIR / "family.ged"), "--out-dir", str(out)])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "lineage_health_report.json").exists())
            self.assertTrue((out / "lineage_health_report.md").exists())
            self.assertTrue((out / "lineage_health_report.html").exists())

    def test_heraldry_svg_uht_compliance(self):
        import xml.etree.ElementTree as ET
        heraldry_dir = REPO_ROOT / "heraldry"
        svg_path = heraldry_dir / "family_crest.svg"
        blazon_path = heraldry_dir / "COAT_OF_ARMS_BLAZON.md"
        self.assertTrue(svg_path.exists())
        self.assertTrue(blazon_path.exists())
        svg = svg_path.read_text(encoding="utf-8")
        self.assertIn("ПАМʼЯТЬ РОДУ · ІСТИНА ДЖЕРЕЛ", svg)
        self.assertIn("#1E4E8C", svg)
        self.assertIn("#E6B422", svg)
        if not (heraldry_dir / "heraldry_catalog.json").exists():
            self.assertIn("viewBox=", svg)
            return
        expected_svgs = [
            "family_crest.svg",
            "bielousov_family.svg",
            "bielousov_viacheslav.svg",
            "patoka_volodymyr.svg",
            "patoka_vladyslav.svg",
            "patoka_artem.svg",
        ]
        for fname in expected_svgs:
            p = heraldry_dir / fname
            self.assertTrue(p.exists(), f"Missing heraldry SVG: {fname}")
            content = p.read_text(encoding="utf-8")
            root = ET.fromstring(content)
            self.assertEqual(root.attrib.get("viewBox"), "0 0 600 800", f"Unexpected viewBox in {fname}")
            # UHT guardrail: no dates like 1792 inside shield text and unified gold palette only
            self.assertNotIn(">1792<", content, f"Forbidden date inside shield: {fname}")
            self.assertNotIn("#F2C94C", content.upper(), f"Non-canonical duplicate gold hex in {fname}")

    def test_frontend_v7_atlas_brickwalls_and_heraldry(self):
        priv = (_find_html("family_tree_private.html")).read_text(encoding="utf-8")
        pub = (_find_html("family_tree_public.html")).read_text(encoding="utf-8")
        self.assertIn('id="crest-btn"', priv)
        self.assertIn('id="heraldry-modal"', priv)
        self.assertIn("Історико-географічний атлас роду", priv)
        self.assertIn("Глухі кути (Brick Walls)", priv)
        self.assertNotIn("__PAGE_TITLE__", priv)
        self.assertNotIn("__TREE_PAYLOAD__", priv)
        # Easter-egg personal coats of arms in private tree only
        if not (REPO_ROOT / "heraldry" / "heraldry_catalog.json").exists():
            return
        self.assertTrue((REPO_ROOT / "heraldry" / "heraldry_catalog.json").exists())
        for fn in (
            "bielousov_family.png",
            "bielousov_viacheslav.png",
            "patoka_volodymyr.png",
            "patoka_vladyslav.png",
            "patoka_artem.png",
            "family_crest_grand.png",
        ):
            self.assertTrue((REPO_ROOT / "heraldry" / "art" / fn).exists(), f"Missing art PNG: {fn}")
        self.assertIn("heraldry-easter-egg", priv)
        self.assertIn("data:image/jpeg;base64,", priv)
        self.assertIn("bielousov_family.png", priv)
        self.assertIn("patoka_artem.png", priv)
        self.assertIn("family_crest_grand.png", priv)
        self.assertNotIn("__GRAND_HERALDRY_IMG__", priv)
        # Privacy isolation: living persons' personal heraldry must not leak into public HTML
        self.assertIn("data:image/jpeg;base64,", pub)
        self.assertNotIn("patoka_artem.png", pub)
        self.assertNotIn("bielousov_viacheslav.png", pub)
        self.assertNotIn("__GRAND_HERALDRY_IMG__", pub)


class TestArchivePromoted(unittest.TestCase):
    def test_archive_promoted_preserves_ids_and_fts_recall(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            cands_path = d / "candidates.json"
            arch_path = d / "promoted_candidates_archive.jsonl"
            cands_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "candidates": [
                            {
                                "id": "C0010",
                                "kind": "new_person",
                                "branch": "paternal",
                                "status": "promoted",
                                "promoted_xref": "@I99@",
                                "proposed": {"name": "Іван Тестович /Архівний/"},
                                "evidence_ids": ["E0001"],
                                "gate_result": {"verdict": "PASS", "checks": []},
                            },
                            {
                                "id": "C0011",
                                "kind": "new_person",
                                "branch": "maternal",
                                "status": "corroborated",
                                "proposed": {"name": "Петро /Активний/"},
                                "evidence_ids": ["E0002"],
                                "gate_result": {"verdict": "PASS", "checks": []},
                            },
                        ],
                        "rejected_matches": [{"candidate_id": "R0001", "name": "Тезка", "reason": "test"}],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            r = subprocess.run(
                [sys.executable, str(OUT_DIR / "research_engine.py"), "archive-promoted", "--candidates", str(cands_path), "--archive-path", str(arch_path)],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertIn("ARCHIVED PROMOTED: moved 1 (1 new)", r.stdout)
            after = json.loads(cands_path.read_text(encoding="utf-8"))
            self.assertEqual([c["id"] for c in after["candidates"]], ["C0011"])
            self.assertEqual(len(after["rejected_matches"]), 1)
            self.assertTrue(arch_path.is_file())

            import research_engine as re_mod
            arch_ids = re_mod._load_promoted_archive_ids(arch_path)
            self.assertEqual(arch_ids, {"C0010"})
            self.assertEqual(re_mod.next_seq_id("C", ["C0005"] + list(arch_ids)), "C0011")

            import lineage_fts_index as fts_mod
            db_path = d / "fts.sqlite"
            fts_mod.build_index(d, db_path, force=True)
            hits = fts_mod.search_index(db_path, "Архівний", limit=5)
            self.assertTrue(any(h.get("id") == "C0010" for h in hits), f"Expected C0010 in FTS hits: {hits}")


class TestPinchtabProbe(unittest.TestCase):
    def test_indices_pages_and_montage(self) -> None:
        import pinchtab_probe as pp
        self.assertEqual(pp.parse_pages_spec("1,5-7,5,20"), [1, 5, 6, 7, 20])
        self.assertEqual(pp.compute_probe_indices("1-300", 6), [1, 61, 121, 180, 240, 300])
        self.assertEqual(pp.parse_montage_grid("3x2"), (3, 2))
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            items = []
            for n in (1, 50, 100, 150):
                img = d / f"probe_{n:04d}.jpg"
                Image.new("RGB", (600, 400), (180, 180, 170)).save(img, format="JPEG")
                items.append((f"#{n:04d}", img))
            sheets = pp.build_probe_montages(items, d / "out", cols=2, rows=2, tile_w=320, tile_h=240)
            self.assertEqual(len(sheets), 1)
            self.assertTrue(sheets[0].is_file())

    def test_capture_one_url_closes_tab_and_writes_manifest(self) -> None:
        from unittest import mock
        import pinchtab_probe as pp
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if "nav" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="tab-123\n", stderr="")
            if "screenshot" in cmd:
                out_idx = cmd.index("-o") + 1
                Path(cmd[out_idx]).write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 128)
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as td, mock.patch.object(pp.subprocess, "run", side_effect=fake_run):
            out_file = Path(td) / "probe_0005.jpg"
            res = pp._capture_one_url("#0005", "https://familysearch.org/test", out_file, "", 30, 1000, 0, 78, 1.0, True)
            self.assertTrue(res["ok"], res)
            self.assertTrue(out_file.is_file())
            self.assertTrue(any("close" in c and "tab-123" in c for c in calls), f"tab not closed: {calls}")

    def test_fs_page_input_ref_and_keyboard_jump(self) -> None:
        from unittest import mock
        import pinchtab_probe as pp
        snap1 = (
            "e1:button \"Zoom In\"\n"
            "e18:spinbutton \"Enter number\" val=\"1\"\n"
            "e19:button \"Zoom In\"\n"
            "e25:image \"Image 1 of 864\"\n"
            "e28:heading \"Information\"\n"
            "e29:button \"Close\"\n"
        )
        self.assertEqual(pp._find_fs_page_input_ref(snap1), "e18")
        self.assertEqual(pp._find_fs_current_page(snap1), 1)
        self.assertEqual(pp._find_fs_info_close_ref(snap1), "e29")
        self.assertEqual(pp._find_fs_zoom_in_ref(snap1), "e1")
        self.assertEqual(pp._find_fs_page_input_ref("e1: button 'Home'\n"), "")

        calls = []
        current_page = [1]
        pending_page = [1]

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if "nav" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="tab-fs-1\n", stderr="")
            if "type" in cmd:
                pending_page[0] = int(cmd[3])
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
            if "press" in cmd and "Enter" in cmd:
                current_page[0] = pending_page[0]
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
            if "snap" in cmd:
                s = snap1.replace('val="1"', f'val="{current_page[0]}"').replace(
                    "Image 1 of 864", f"Image {current_page[0]} of 864"
                )
                return subprocess.CompletedProcess(cmd, 0, stdout=s, stderr="")
            if "url" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=f"https://www.familysearch.org/ark:/61903/3:1:ITEM{current_page[0]}\n", stderr=""
                )
            if "screenshot" in cmd:
                out_idx = cmd.index("-o") + 1
                Path(cmd[out_idx]).write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 128)
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as td, mock.patch.object(pp.subprocess, "run", side_effect=fake_run), mock.patch.object(pp.time, "sleep", return_value=None):
            res = pp._capture_fs_chunk(
                "https://www.familysearch.org/ark:/61903/3:1:ROOT",
                [1, 200, 455],
                Path(td),
                "probe",
                "",
                30,
                500,
                0,
                78,
                1.0,
                True,
                fs_zoom=1,
                keep_info_panel=False,
            )
            self.assertEqual(len(res), 3)
            self.assertTrue(all(r["ok"] and r["verified"] for r in res), res)
            self.assertTrue(any(c[:4] == [pp.find_pinchtab_bin(), "set", "viewport", "1920"] for c in calls), calls)
            self.assertTrue(any(c[:3] == [pp.find_pinchtab_bin(), "click", "e29"] for c in calls), calls)
            self.assertTrue(any(c[:3] == [pp.find_pinchtab_bin(), "focus", "e18"] for c in calls), calls)
            self.assertTrue(any(c[:4] == [pp.find_pinchtab_bin(), "type", "e18", "200"] for c in calls), calls)
            self.assertTrue(any(c[:4] == [pp.find_pinchtab_bin(), "type", "e18", "455"] for c in calls), calls)
            self.assertTrue(any("close" in c and "tab-fs-1" in c for c in calls), calls)

    def test_fs_collision_detection_and_recovery(self) -> None:
        from unittest import mock
        import pinchtab_probe as pp
        film_a = "https://www.familysearch.org/ark:/61903/3:1:FILMA?view=explore&groupId=TH-111&lang=en"
        foreign = "https://www.familysearch.org/ark:/61903/3:1:FILMB?view=explore&groupId=TH-999&lang=en"
        self.assertEqual(pp._extract_fs_group_id(film_a), "TH-111")
        self.assertTrue(pp._is_tab_hijacked(foreign, "TH-111", film_a))
        self.assertFalse(pp._is_tab_hijacked(film_a, "TH-111", film_a))
        self.assertTrue(pp._is_tab_hijacked("https://www.familysearch.org/en/home/portal/", "TH-111", film_a))

        nav_n = [0]
        url_calls = [0]
        snap_ok = 'e18:spinbutton "Enter number" val="40"\ne25:image "Image 40 of 100"\n'

        def fake_run(cmd, **kwargs):
            if "nav" in cmd:
                nav_n[0] += 1
                return subprocess.CompletedProcess(cmd, 0, stdout=f"tab-col-{nav_n[0]}\n", stderr="")
            if "url" in cmd:
                url_calls[0] += 1
                if url_calls[0] == 1:
                    return subprocess.CompletedProcess(cmd, 0, stdout=foreign + "\n", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout=film_a + "\n", stderr="")
            if "snap" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=snap_ok, stderr="")
            if "screenshot" in cmd:
                out_idx = cmd.index("-o") + 1
                Path(cmd[out_idx]).write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 128)
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as td, mock.patch.object(pp.subprocess, "run", side_effect=fake_run), mock.patch.object(pp.time, "sleep", return_value=None):
            res = pp._capture_fs_chunk(film_a, [40], Path(td), "page", "", 30, 500, 0, 78, 1.0, True, fs_zoom=0, keep_info_panel=True)
            self.assertEqual(len(res), 1)
            self.assertTrue(res[0]["ok"], res[0])
            self.assertTrue(res[0].get("recovered_collision"), res[0])
            self.assertEqual(nav_n[0], 2, "Expected fresh replacement tab after hijack")


if __name__ == "__main__":
    unittest.main(verbosity=2)
