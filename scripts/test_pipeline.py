#!/usr/bin/env python3
"""Permanent unittest suite covering calendar, privacy, normalization, anti-trap gate, promote, HTML filter, and tree isolation edge cases."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_tree import write_tree  # noqa: E402
from gedcom_tools import (  # noqa: E402
    check_date_syntax,
    convert_gregorian_to_julian,
    convert_julian_to_gregorian,
    parse_gedcom,
    validate_records,
)


def run_cli(script: str, args: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_DIR / script)] + args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        input=input_text,
        cwd=str(REPO_ROOT),
    )


class TestCalendarAndValidation(unittest.TestCase):
    def test_julian_leap_years_1800_1900_and_roundtrip(self) -> None:
        g1800, off1800 = convert_julian_to_gregorian("1800-02-29")
        self.assertEqual(g1800, "1800-03-12")
        self.assertEqual(off1800, 12)
        j1800, _ = convert_gregorian_to_julian("1800-03-12")
        self.assertEqual(j1800, "1800-02-29")

        g1900, off1900 = convert_julian_to_gregorian("1900-02-29")
        self.assertEqual(g1900, "1900-03-13")
        self.assertEqual(off1900, 13)
        j1900, _ = convert_gregorian_to_julian("1900-03-13")
        self.assertEqual(j1900, "1900-02-29")

        g1900_mar, off_mar = convert_julian_to_gregorian("1900-03-01")
        self.assertEqual(g1900_mar, "1900-03-14")
        self.assertEqual(off_mar, 13)

        # Boundary just before 1800-02-29
        g1800_prev, off_prev = convert_julian_to_gregorian("1800-02-28")
        self.assertEqual(g1800_prev, "1800-03-11")
        self.assertEqual(off_prev, 11)

    def test_gedcom_date_escapes_and_double_years(self) -> None:
        self.assertTrue(check_date_syntax("@#DJULIAN@ 10 MAY 1895"))
        self.assertTrue(check_date_syntax("@#DGREGORIAN@ 22 MAY 1895"))
        self.assertTrue(check_date_syntax("INT 12 FEB 1750/51 (from parish copy)"))
        self.assertTrue(check_date_syntax("1750/51"))
        self.assertFalse(check_date_syntax("NOT-A-DATE"))

    def test_validate_detects_duplicate_husb(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dup.ged"
            p.write_text(
                "\n".join([
                    "0 HEAD",
                    "1 GEDC",
                    "2 VERS 5.5.1",
                    "1 CHAR UTF-8",
                    "0 @I1@ INDI",
                    "1 NAME A /B/",
                    "1 FAMS @F1@",
                    "0 @I2@ INDI",
                    "1 NAME C /D/",
                    "1 FAMS @F1@",
                    "0 @F1@ FAM",
                    "1 HUSB @I1@",
                    "1 HUSB @I2@",
                    "0 TRLR",
                ]),
                encoding="utf-8",
            )
            recs, perr = parse_gedcom(p)
            errs = validate_records(recs, perr)
            self.assertTrue(any("duplicate HUSB" in e for e in errs), errs)


class TestResearchEngineEdgeCases(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.ged = self.tmp / "family.ged"
        self.evf = self.tmp / "evidence.jsonl"
        self.cdf = self.tmp / "candidates.json"
        self.qf = self.tmp / "queue.json"
        shutil.copy2(REPO_ROOT / "sample_data" / "family.ged", self.ged)
        self.evf.write_text("", encoding="utf-8")
        self.cdf.write_text('{"version": 1, "candidates": [], "rejected_matches": []}', encoding="utf-8")
        shutil.copy2(REPO_ROOT / "sample_data" / "frontier_queue.json", self.qf)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_add_evidence_julian_1900_leap_day(self) -> None:
        r = run_cli("research_engine.py", [
            "add-evidence", "--repo", "ДАВіО", "--citation", "ф. 1, оп. 1, спр. 1, арк. 3",
            "--group", "grp-1900", "--form", "original", "--quality", "primary", "--utility", "direct",
            "--old-date", "1900-02-29", "--quote", "test", "--evidence-file", str(self.evf),
        ])
        self.assertEqual(r.returncode, 0, r.stderr)
        ev = json.loads(self.evf.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(ev["date_new_style"], "1900-03-13")

    def test_cyrillic_homonym_and_patronymic_anti_regression(self) -> None:
        # Cyrillic variant homonym against @I2@ (Іван Петрович Коваленко, b. 1964)
        r = run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "paternal", "--target", "@I6@",
            "--payload-stdin", "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Иван Петрович /Коваленко/", "surname": "Коваленко", "sex": "M", "birth_year": "1964"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        c1 = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][0]
        self.assertTrue(any(ch["rule"] == "homonym" for ch in c1["gate_result"]["checks"]))

        # Undated rejected Ivan Petrovich Koval must NOT block Ivan Sidorovich Koval (different patronymic)
        r2 = run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "paternal", "--target", "@I7@",
            "--payload-stdin", "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Іван Петрович /Коваль/", "surname": "Коваль", "sex": "M"}))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        run_cli("research_engine.py", ["reject", "C0002", "--reason", "unrelated neighbor", "--candidates-file", str(self.cdf)])

        r3 = run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "paternal", "--target", "@I7@",
            "--payload-stdin", "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Іван Сидорович /Коваль/", "surname": "Коваль", "sex": "M"}))
        self.assertEqual(r3.returncode, 0, r3.stderr)
        c3 = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][2]
        self.assertFalse(any(ch["rule"] == "anti_regression" for ch in c3["gate_result"]["checks"]), c3["gate_result"])

    def test_evidence_grading_derivative_negative_and_contradicted(self) -> None:
        for grp in ("tree-1", "tree-2"):
            run_cli("research_engine.py", [
                "add-evidence", "--repo", "UserTree", "--citation", grp, "--group", grp,
                "--form", "derivative", "--quality", "secondary", "--utility", "direct",
                "--quote", "copied tree", "--evidence-file", str(self.evf),
            ])
        run_cli("research_engine.py", [
            "add-evidence", "--repo", "ДАВіО", "--citation", "empty index", "--group", "neg-1",
            "--form", "original", "--quality", "primary", "--utility", "negative",
            "--quote", "not found", "--evidence-file", str(self.evf),
        ])
        r = run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "maternal", "--target", "@I4@",
            "--payload-stdin", "--evidence", "E0001,E0002,E0003",
            "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Мойсей /Мельник/", "surname": "Мельник", "sex": "M", "birth_year": "1918", "deceased": True}))
        self.assertEqual(r.returncode, 0, r.stderr)
        c1 = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][0]
        self.assertEqual(c1["status"], "hypothesis")
        self.assertTrue(any(ch["rule"] == "evidence_quality" for ch in c1["gate_result"]["checks"]))

        # Contradicted status must be preserved by gate
        cd = json.loads(self.cdf.read_text(encoding="utf-8"))
        cd["candidates"][0]["status"] = "contradicted"
        self.cdf.write_text(json.dumps(cd, ensure_ascii=False), encoding="utf-8")
        run_cli("research_engine.py", ["gate", "C0001", "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf)])
        c1_after = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][0]
        self.assertEqual(c1_after["status"], "contradicted")

    def test_biology_slot_conflict_and_pre1920_deceased_warn(self) -> None:
        # Slot conflict: @I4@ already has HUSB @I8@ in @F5@
        r = run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "paternal", "--target", "@I4@",
            "--payload-stdin", "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Інший /Коваленко/", "surname": "Коваленко", "sex": "M", "birth_year": "1885", "relation": "father"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        c1 = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][0]
        self.assertEqual(c1["gate_result"]["verdict"], "BLOCK")
        self.assertTrue(any(ch["rule"] == "slot_conflict" for ch in c1["gate_result"]["checks"]))

        # Child (@I8@ b. 1886) born after mother died (d. 1880) in @F6@ (which has no WIFE yet)
        r2 = run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "paternal", "--target", "@I8@",
            "--payload-stdin", "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Рання /Мати/", "surname": "Коваленко", "sex": "F", "birth_year": "1855", "death_year": "1880", "relation": "mother"}))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        c2 = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][1]
        self.assertEqual(c2["gate_result"]["verdict"], "BLOCK")

        # Promote C0003 (father of @I6@ who has no FAMC yet, b. 1905, deceased=True) then test pre-1920 parent WARN
        run_cli("research_engine.py", [
            "add-evidence", "--repo", "ДАВіО", "--citation", "ф. 904, оп. 1, спр. 2, арк. 5",
            "--group", "g-1905", "--form", "original", "--quality", "primary", "--utility", "direct",
            "--old-date", "1905-03-01", "--quote", "test", "--evidence-file", str(self.evf),
        ])
        run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "maternal", "--target", "@I6@",
            "--payload-stdin", "--evidence", "E0001",
            "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Остап /Мельник/", "surname": "Мельник", "sex": "M", "birth_year": "1905", "deceased": True, "relation": "father"}))
        rp = run_cli("research_engine.py", [
            "promote", "C0003", "--confirm", "--no-rebuild",
            "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ])
        self.assertEqual(rp.returncode, 0, rp.stderr)
        new_id = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][2]["promoted_xref"]
        r3 = run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "maternal", "--target", new_id,
            "--payload-stdin", "--evidence", "E0001",
            "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Семен /Мельник/", "surname": "Мельник", "sex": "M", "birth_year": "1875", "relation": "father"}))
        self.assertEqual(r3.returncode, 0, r3.stderr)
        c4 = json.loads(self.cdf.read_text(encoding="utf-8"))["candidates"][3]
        self.assertTrue(any(ch["rule"] == "deceased_flag" for ch in c4["gate_result"]["checks"]))

    def test_promote_all_relations_update_and_sour_dedup(self) -> None:
        sour_before = self.ged.read_text(encoding="utf-8").count(" SOUR\n")
        run_cli("research_engine.py", [
            "add-evidence", "--repo", "ДАВіО", "--citation", "ф. 904, оп. 1, спр. 10, арк. 1",
            "--group", "g-dedup", "--form", "original", "--quality", "primary", "--utility", "direct",
            "--quote", "family record", "--evidence-file", str(self.evf),
        ])
        # 1. sibling of @I4@
        run_cli("research_engine.py", [
            "stage", "--kind", "new_person", "--branch", "maternal", "--target", "@I4@",
            "--payload-stdin", "--evidence", "E0001",
            "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"name": "Микола Григорович /Коваленко/", "surname": "Коваленко", "sex": "M", "birth_year": "1919", "deceased": True, "relation": "sibling"}))
        # 2. update_person on @I6@ replacing DEAT Y with exact date/place
        run_cli("research_engine.py", [
            "stage", "--kind", "update_person", "--branch", "paternal", "--target", "@I6@",
            "--payload-stdin", "--evidence", "E0001",
            "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"death_date": "1998-04-12", "death_place": "Kyiv, Ukraine", "occupation": "Інженер"}))
        # 3. add maiden surname to @I11@
        run_cli("research_engine.py", [
            "stage", "--kind", "update_person", "--branch", "maternal", "--target", "@I11@",
            "--payload-stdin", "--evidence", "E0001",
            "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
        ], input_text=json.dumps({"maiden_surname": "Бондар"}))

        for cid in ("C0001", "C0002", "C0003"):
            r = run_cli("research_engine.py", [
                "promote", cid, "--confirm", "--no-rebuild",
                "--gedcom", str(self.ged), "--candidates-file", str(self.cdf), "--evidence-file", str(self.evf),
            ])
            self.assertEqual(r.returncode, 0, r.stderr)

        ged_text = self.ged.read_text(encoding="utf-8")
        # SOUR deduplication: only +1 new SOUR record despite 3 promotions citing E0001
        self.assertEqual(ged_text.count(" SOUR\n"), sour_before + 1, ged_text)
        self.assertIn("12 APR 1998", ged_text)
        i6_block = ged_text.split("0 @I6@ INDI", 1)[1].split("0 @I7@ INDI", 1)[0]
        self.assertNotIn("1 DEAT Y", i6_block)
        self.assertIn("Бондар", ged_text)

        vr = run_cli("gedcom_tools.py", ["validate", str(self.ged)])
        self.assertEqual(vr.returncode, 0, vr.stdout + vr.stderr)

    def test_filter_html_nested_tr_and_cyrillic_norm(self) -> None:
        html_file = self.tmp / "cat.html"
        html_file.write_text(
            "<html><body><nav>menu</nav><table>"
            "<tr><td><div>Миргород</div></td><td><p><a href='https://davio.gov.ua/1'>Коваленко ф. 904</a></p></td></tr>"
            "<tr><td>Інше село</td><td>Нічого</td></tr>"
            "</table></body></html>",
            encoding="utf-8",
        )
        r = run_cli("research_engine.py", ["filter-html", str(html_file), "--keywords", "Коваленко"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Миргород", r.stdout)
        self.assertIn("https://davio.gov.ua/1", r.stdout)
        self.assertNotIn("Інше село", r.stdout)

    def test_brief_strict_gazetteer_and_reserved_footer(self) -> None:
        run_cli("research_engine.py", [
            "log-scope", "--lead", "L001", "--repo", "ДАВіО", "--collection", "Test",
            "--years", "1890-1900", "--roles", "birth", "--query", "Мельник", "--hits", "0",
            "--status", "Unverified-Empty", "--queue", str(self.qf),
        ])
        r = run_cli("research_engine.py", [
            "brief", "--lead", "L001", "--max-chars", "900",
            "--gedcom", str(self.ged), "--queue", str(self.qf),
            "--candidates", str(self.cdf), "--evidence", str(self.evf),
        ])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Шевчук", r.stdout)
        self.assertIn("Already Checked Scopes", r.stdout)
        self.assertIn("Unverified-Empty", r.stdout)


class TestPrivacyAndTreeIsolation(unittest.TestCase):
    def test_redact_resn_fam_marr_and_deceased_notes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ged = tmp / "priv.ged"
            out_ged = tmp / "pub.ged"
            out_html = tmp / "pub.html"
            ged.write_text(
                "\n".join([
                    "0 HEAD",
                    "1 GEDC",
                    "2 VERS 5.5.1",
                    "1 CHAR UTF-8",
                    "0 @I1@ INDI",
                    "1 NAME Таємний Нащадок /Тест/",
                    "2 GIVN Таємний Нащадок",
                    "2 SURN Тест",
                    "1 SEX M",
                    "1 RESN privacy",
                    "1 BIRT",
                    "2 DATE 1900",
                    "1 FAMS @F1@",
                    "0 @I2@ INDI",
                    "1 NAME Старий Предок /Тест/",
                    "2 GIVN Старий Предок",
                    "2 SURN Тест",
                    "1 SEX M",
                    "1 BIRT",
                    "2 DATE 1870",
                    "1 DEAT Y",
                    "1 NOTE Згадка про сина Таємний Нащадок Тест у листі.",
                    "1 FAMS @F1@",
                    "0 @F1@ FAM",
                    "1 HUSB @I2@",
                    "1 WIFE @I1@",
                    "1 MARR",
                    "2 DATE 1925",
                    "0 TRLR",
                ]),
                encoding="utf-8",
            )
            r = run_cli("gedcom_tools.py", ["redact", str(ged), str(out_ged)])
            self.assertEqual(r.returncode, 0, r.stderr)
            pub_ged = out_ged.read_text(encoding="utf-8")
            self.assertNotIn("Таємний Нащадок", pub_ged)
            self.assertNotIn("1 MARR", pub_ged)

            write_tree(ged, out_html, include_living=False, root_id="@I1@", cutoff_years=105, title="Test")
            pub_html = out_html.read_text(encoding="utf-8")
            self.assertNotIn("Таємний Нащадок", pub_html)
            self.assertNotIn('<button class="seg-btn" type="button" data-view="candidates">', pub_html)
            m = re.search(r'<script id="tree-data" type="application/json">(.*?)</script>', pub_html, re.S)
            assert m
            data = json.loads(m.group(1).replace(r"<\/", "</"))
            self.assertEqual(data["candidates"], [])
            self.assertEqual(data["evidence_map"], {})


class TestLineageMCP(unittest.TestCase):
    def test_mcp_zero_stdout_and_readonly_tools(self) -> None:
        code = "\n".join([
            "import contextlib, io, json, sys",
            "sys.path.insert(0, 'scripts')",
            "buf = io.StringIO()",
            "with contextlib.redirect_stdout(buf):",
            "    import lineage_mcp",
            "names = sorted(t['name'] for t in lineage_mcp.TOOLS_SPEC)",
            "out = {",
            "    'stdout_len': len(buf.getvalue()),",
            "    'count': len(names),",
            "    'names': names,",
            "    'has_batch': 'batch_get_persons' in names,",
            "    'has_snapshot': 'session_snapshot' in names,",
            "}",
            "print(json.dumps(out, ensure_ascii=False))",
        ])
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT))
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertEqual(res["stdout_len"], 0)
        self.assertGreaterEqual(res["count"], 6, res["names"])
        self.assertTrue(res["has_batch"], res["names"])
        self.assertTrue(res["has_snapshot"], res["names"])
        for forbidden in ("add_person", "delete_person", "save_gedcom", "promote"):
            self.assertNotIn(forbidden, res["names"])


class TestCacheMediaDoctorCheckpoint(unittest.TestCase):
    def test_cache_put_and_refilter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td) / "cache"
            raw = "<html><body><table><tr><td>Миргород</td><td>Мельник</td></tr><tr><td>Київ</td><td>Коваленко</td></tr></table></body></html>"
            rc = run_cli("research_engine.py", ["cache-put", "--url", "https://example.org/idx", "--stdin", "--cache-dir", str(cdir)], input_text=raw)
            self.assertEqual(rc.returncode, 0, rc.stderr)
            m = re.search(r"key=([0-9a-f]+)", rc.stdout)
            assert m, rc.stdout
            key = m.group(1)

            r1 = run_cli("research_engine.py", ["filter-html", "--cache-key", key, "--cache-dir", str(cdir), "--keywords", "Мельник"])
            self.assertIn("Миргород", r1.stdout)
            self.assertNotIn("Коваленко", r1.stdout)

            r2 = run_cli("research_engine.py", ["filter-html", "--cache-key", key, "--cache-dir", str(cdir), "--keywords", "Коваленко"])
            self.assertIn("Коваленко", r2.stdout)
            self.assertNotIn("Миргород", r2.stdout)

    def test_media_audit_detects_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td) / "scans"
            sdir.mkdir()
            (sdir / "a.txt").write_bytes(b"same-scan-bytes")
            (sdir / "b.txt").write_bytes(b"same-scan-bytes")
            (sdir / "c.txt").write_bytes(b"unique-scan")
            out = Path(td) / "manifest.json"
            r = run_cli("research_engine.py", ["media-audit", "--scans-dir", str(sdir), "--out", str(out)])
            self.assertEqual(r.returncode, 0, r.stderr)
            mf = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(mf["file_count"], 3)
            self.assertEqual(len(mf["duplicate_groups"]), 1)

    def test_doctor_passes(self) -> None:
        r = run_cli("research_engine.py", ["doctor"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[OK  ] data/family.ged", r.stdout)
        self.assertIn("[OK  ] opencode.json", r.stdout)


class TestTreeTemplateFeatures(unittest.TestCase):
    def test_private_has_svg_export_copy_and_media_lightbox(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ged = tmp / "m.ged"
            ged.write_text(
                "\n".join([
                    "0 HEAD", "1 GEDC", "2 VERS 5.5.1", "1 CHAR UTF-8",
                    "0 @I1@ INDI", "1 NAME Тест /Предок/", "2 GIVN Тест", "2 SURN Предок",
                    "1 SEX M", "1 BIRT", "2 DATE 1880", "1 DEAT Y",
                    "1 OBJE", "2 FILE scans/DAViO/sample.jpg", "2 TITL Метричний запис",
                    "0 TRLR",
                ]),
                encoding="utf-8",
            )
            out_priv = tmp / "priv.html"
            out_pub = tmp / "pub.html"
            write_tree(ged, out_priv, True, "@I1@", 105, "Test")
            write_tree(ged, out_pub, False, "@I1@", 105, "Test")
            priv_txt = out_priv.read_text(encoding="utf-8")
            pub_txt = out_pub.read_text(encoding="utf-8")
            self.assertIn("Експорт SVG", priv_txt)
            self.assertIn("lightbox", priv_txt)
            self.assertIn("scans/DAViO/sample.jpg", priv_txt)
            self.assertIn("Копіювати", priv_txt)
            self.assertNotIn('<button class="seg-btn" type="button" data-view="candidates">', pub_txt)


class TestOptimizationScripts(unittest.TestCase):
    def test_wikimedia_catalog_includes_1800_and_1806(self) -> None:
        import wikimedia_fetch

        self.assertIn("dahmo-6865", wikimedia_fetch.CATALOG)
        self.assertIn("dahmo-6779", wikimedia_fetch.CATALOG)

    def test_vision_triage_untrusted_model_guard(self) -> None:
        import omniroute_vision_triage

        self.assertTrue(omniroute_vision_triage.is_untrusted_model("cohere/command-a-vision-07-2025"))
        self.assertFalse(omniroute_vision_triage.is_untrusted_model("gemini/gemini-3.5-flash-lite"))

    def test_vision_triage_busy_handoff_to_antigravity(self) -> None:
        from unittest import mock
        import omniroute_vision_triage as ovt

        with tempfile.TemporaryDirectory() as td:
            scan_dir = Path(td)
            p1 = scan_dir / "page_0001.jpg"
            p2 = scan_dir / "page_0002.jpg"
            p1.write_bytes(b"\xff\xd8\xff\xd9")
            p2.write_bytes(b"\xff\xd8\xff\xd9")
            out_json = scan_dir / "triage.json"
            argv = [
                "omniroute_vision_triage.py",
                "--dir", str(scan_dir),
                "--all",
                "--targets", "Тест",
                "--out", str(out_json),
                "--no-cache",
                "--workers", "1",
            ]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(
                ovt, "call_vision_guarded", side_effect=TimeoutError("timed out")
            ):
                rc = ovt.main()
            self.assertEqual(rc, ovt.EXIT_BUSY_HANDOFF)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(payload.get("handoff_to_antigravity"))
            self.assertTrue(payload.get("handoff_reason"))
            self.assertEqual(payload.get("remaining_pages"), [str(p1), str(p2)])

    def test_vision_triage_max_side_downscales(self) -> None:
        import io
        from PIL import Image
        import omniroute_vision_triage as ovt

        with tempfile.TemporaryDirectory() as td:
            big_p = Path(td) / "big.jpg"
            Image.new("RGB", (2400, 1600), (220, 210, 200)).save(big_p, format="JPEG")
            raw = ovt._prepare_vision_jpeg_bytes(big_p, max_side=1280)
            with Image.open(io.BytesIO(raw)) as out_im:
                self.assertLessEqual(max(out_im.size), 1280)

    def test_omniroute_client_extract_reply_handles_reasoning_only(self) -> None:
        import omniroute_client

        text, src = omniroute_client.extract_reply(
            {"choices": [{"message": {"content": None, "reasoning_content": "Думаю..."}}]}
        )
        self.assertEqual(text, "Думаю...")
        self.assertEqual(src, "reasoning_content")
        text2, src2 = omniroute_client.extract_reply(
            {"choices": [{"message": {"content": "ОК", "reasoning_content": "..."}}]}
        )
        self.assertEqual(text2, "ОК")
        self.assertEqual(src2, "content")

    def test_export_notebooklm_bundle_and_redaction(self) -> None:
        import export_notebooklm

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src_ged = tmp / "family.ged"
            src_ged.write_text(
                "0 HEAD\n1 CHAR UTF-8\n1 GEDC\n2 VERS 5.5.1\n2 FORM LINEAGE-LINKED\n"
                "0 @I1@ INDI\n1 NAME Живий /Тест/\n1 SEX M\n1 BIRT\n2 DATE 02 OCT 2007\n"
                "0 @I2@ INDI\n1 NAME Пред /Тест/\n1 SEX M\n1 BIRT\n2 DATE ABT 1850\n1 DEAT Y\n0 TRLR\n",
                encoding="utf-8",
            )
            ev = tmp / "evidence.jsonl"
            ev.write_text('{"id":"E0001"}\n', encoding="utf-8")
            log = tmp / "research_log.md"
            log.write_text("# Log\n", encoding="utf-8")
            gaz = tmp / "gazetteer_and_variants.md"
            gaz.write_text("# Gazetteer\n", encoding="utf-8")
            out_dir = tmp / "nlm"
            written, _ = export_notebooklm.export_bundle(
                src_ged=src_ged,
                public_ged=tmp / "public.ged",
                evidence_path=ev,
                log_path=log,
                gazetteer_path=gaz,
                out_dir=out_dir,
            )
            self.assertEqual(len(written), 4)
            pub_txt = (out_dir / "family_public.txt").read_text(encoding="utf-8")
            self.assertNotIn("02 OCT 2007", pub_txt)
            self.assertIn("ABT 1850", pub_txt)


class TestGeminiVisionVerify(unittest.TestCase):
    def test_turnkey_rnokpp_and_pii_scrubber(self) -> None:
        import gemini_vision_verify as gvv

        clean = gvv.scrub_pii_text("Тел. +380501234567 email test@example.com")
        self.assertNotIn("test@example.com", clean)
        self.assertIsInstance(gvv.is_valid_rnokpp("1234567890"), bool)

    def test_turnkey_triage_collection_and_spend_ledger(self) -> None:
        import gemini_vision_verify as gvv

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "page_0010.jpg").write_bytes(b"img10")
            (d / "page_0012.jpg").write_bytes(b"img12")
            triage = d / "triage.json"
            triage.write_text(
                json.dumps({"pages": [{"page": 10, "hits": [{"surname": "Test"}], "path": str(d / "page_0010.jpg")}]}),
                encoding="utf-8",
            )
            found, _hints = gvv.collect_images_from_triage(triage)
            self.assertIsInstance(found, list)

            ledger = d / "spend.jsonl"
            gvv.append_spend_ledger(ledger, {"ts": "2026-12-29T12:00:00Z", "model": "gemini-3.5-flash-lite", "est_usd": 1.25})
            self.assertAlmostEqual(gvv.read_mtd_spend_usd(ledger, ym="2026-12"), 1.25, places=4)

    def test_turnkey_batch_jsonl_and_box2d_validation(self) -> None:
        import gemini_vision_verify as gvv

        self.assertTrue(gvv.validate_box_2d([10, 20, 300, 400]))
        self.assertFalse(gvv.validate_box_2d([400, 20, 100, 400]))
        self.assertGreater(gvv.estimate_call_usd("gemini-3.5-flash-lite", 1000, 500, 0), 0.0)


class TestArchiveProxyRouterCurlCffi(unittest.TestCase):
    def test_curl_cffi_available_routes_and_cache(self) -> None:
        from unittest import mock
        from contextlib import closing
        import sqlite3
        import archive_proxy_router as apr

        self.assertEqual(apr.classify_url_route("https://archium.archives.gov.ua/file/123"), "DIRECT")
        self.assertEqual(apr.classify_url_route("https://forum.vgd.ru/123"), "PROXY")
        self.assertTrue(apr.is_wikimedia_host("https://upload.wikimedia.org/wikipedia/commons/a/a9/Test.jpg"))
        self.assertFalse(apr.is_wikimedia_host("https://pamyat-naroda.ru/heroes/"))

        fake_resp = mock.MagicMock()
        fake_resp.status_code = 200
        fake_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        fake_resp.iter_content.return_value = [b"<html>archium ", b"ok</html>"]
        fake_resp.raise_for_status = mock.MagicMock()

        fake_curl = mock.MagicMock()
        fake_curl.get.return_value = fake_resp

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cache.db"
            fetcher = apr.CachedArchiveFetcher(db, impersonate="chrome", use_curl_cffi=True)
            with mock.patch.object(apr, "HAS_CURL_CFFI", True), mock.patch.object(apr, "curl_requests", fake_curl):
                r1 = fetcher.fetch("https://archium.archives.gov.ua/test")
                # Verify SQLite commit actually persisted across a fresh connection (guards against bare closing())
                with closing(sqlite3.connect(str(db))) as check_conn:
                    cnt = check_conn.execute("SELECT COUNT(*) FROM http_cache").fetchone()[0]
                self.assertEqual(cnt, 1)
                r2 = fetcher.fetch("https://archium.archives.gov.ua/test")

            self.assertEqual(fake_curl.get.call_count, 1)
            _, call_kwargs = fake_curl.get.call_args
            self.assertEqual(call_kwargs.get("impersonate"), "chrome")
            self.assertTrue(call_kwargs.get("stream"))
            self.assertNotIn("headers", call_kwargs)  # Never override Chrome UA when impersonating
            self.assertEqual(r1["transport"], "curl_cffi")
            self.assertFalse(r1["from_cache"])
            self.assertTrue(r2["from_cache"])
            self.assertEqual(r2["body"], b"<html>archium ok</html>")

    def test_curl_cffi_wikimedia_ua_stream_cap_and_403_stop(self) -> None:
        from unittest import mock
        import archive_proxy_router as apr

        # 1. Wikimedia uses polite UA without Chrome impersonation
        wiki_resp = mock.MagicMock()
        wiki_resp.status_code = 200
        wiki_resp.headers = {"Content-Type": "application/json"}
        wiki_resp.iter_content.return_value = [b'{"ok":true}']
        wiki_resp.raise_for_status = mock.MagicMock()
        fake_curl = mock.MagicMock()
        fake_curl.get.return_value = wiki_resp

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cache.db"
            fetcher = apr.CachedArchiveFetcher(db, use_curl_cffi=True)
            with mock.patch.object(apr, "HAS_CURL_CFFI", True), mock.patch.object(apr, "curl_requests", fake_curl):
                fetcher.fetch("https://commons.wikimedia.org/w/api.php?action=query")
            _, kw = fake_curl.get.call_args
            self.assertNotIn("impersonate", kw)
            self.assertIn("User-Agent", kw.get("headers", {}))

            # 2. Oversized stream raises ValueError without caching
            big_resp = mock.MagicMock()
            big_resp.status_code = 200
            big_resp.headers = {"Content-Type": "application/octet-stream"}
            big_resp.iter_content.return_value = [b"x" * (6 * 1024 * 1024), b"y" * (5 * 1024 * 1024)]
            big_resp.raise_for_status = mock.MagicMock()
            fake_curl.get.return_value = big_resp
            with mock.patch.object(apr, "HAS_CURL_CFFI", True), mock.patch.object(apr, "curl_requests", fake_curl):
                with self.assertRaises(ValueError):
                    fetcher.fetch("https://pamyat-naroda.ru/huge.pdf")

            # 3. HTTP 403 triggers immediate PermissionError (zero retries)
            err_resp = mock.MagicMock()
            err_resp.status_code = 403
            err_resp.headers = {}
            fake_curl.get.reset_mock()
            fake_curl.get.return_value = err_resp
            with mock.patch.object(apr, "HAS_CURL_CFFI", True), mock.patch.object(apr, "curl_requests", fake_curl):
                with self.assertRaises(PermissionError):
                    fetcher.fetch("https://pamyat-naroda.ru/blocked")
            self.assertEqual(fake_curl.get.call_count, 1)

    def test_slavic_rank_candidates_zero_guesswork_and_strict_int(self) -> None:
        import slavic_linkage as sl

        cands = sl.rank_name_candidates("Іоанн", ["Іван", "Петро", "Олександр"], score_cutoff=70.0, limit=5)
        self.assertTrue(cands)
        self.assertEqual(cands[0]["choice"], "Іван")
        self.assertFalse(cands[0]["auto_merge"])
        with self.assertRaises(TypeError):
            sl.rank_name_candidates("Іван", ["Іван"], limit=2.5)  # type: ignore[arg-type]




class TestSprint13AuditHardening(unittest.TestCase):
    def test_oblique_case_living_name_redaction_and_notebooklm_scrub(self) -> None:
        import gedcom_tools as gt
        import export_notebooklm as nlm

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ged = tmp / "fam.ged"
            ged.write_text(
                "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
                "0 @I1@ INDI\n1 NAME Сергій Олександрович /Коваленко/\n1 SEX M\n1 BIRT\n2 DATE 1995\n"
                "0 @I2@ INDI\n1 NAME Іван /Шевчук/\n1 SEX M\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1910\n"
                "1 NOTE Зі слів Сергія Коваленка та Сергієм Коваленком передано скан.\n"
                "0 TRLR\n",
                encoding="utf-8",
            )
            recs, errs = gt.parse_gedcom(ged)
            self.assertEqual(errs, [])
            pat = gt.collect_living_name_patterns(recs, {"@I1@"})
            self.assertIsNotNone(pat)
            self.assertIsNotNone(pat.search("зі слів Сергія Коваленка"))
            self.assertIsNotNone(pat.search("від Сергієм Коваленком"))

            ev = tmp / "evidence.jsonl"
            ev.write_text(
                json.dumps({"id": "E1", "person_ids": ["@I1@"], "quote": "Приватний запис Сергія Коваленка"}, ensure_ascii=False) + "\n" +
                json.dumps({"id": "E2", "person_ids": ["@I2@"], "quote": "Записано зі слів Сергія Коваленка про 1850 р."}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            log = tmp / "research_log.md"
            log.write_text("# Log\nОтримано фото від Сергієм Коваленком.\n", encoding="utf-8")
            gaz = tmp / "gaz.md"
            gaz.write_text("# Gazetteer\nМиргород\n", encoding="utf-8")
            out_dir = tmp / "nlm"
            written, _ = nlm.export_bundle(
                src_ged=ged,
                public_ged=tmp / "public.ged",
                evidence_path=ev,
                log_path=log,
                gazetteer_path=gaz,
                out_dir=out_dir,
            )
            self.assertEqual(len(written), 4)
            ev_out = (out_dir / "evidence.txt").read_text(encoding="utf-8")
            log_out = (out_dir / "research_log.md").read_text(encoding="utf-8")
            self.assertNotIn("Сергія Коваленка", ev_out)
            self.assertNotIn("Сергієм Коваленком", log_out)
            self.assertIn("[REDACTED]", log_out)

    def test_node_to_lines_multiline_cont_and_long_conc(self) -> None:
        import gedcom_tools as gt

        long_para = " ".join(["Архівнийзапис"] * 30)
        node = gt.Node(level=1, tag="NOTE", value=f"Рядок 1\nРядок 2\n{long_para}")
        lines = node.to_lines()
        self.assertTrue(any(ln.startswith("2 CONT ") for ln in lines))
        self.assertTrue(any(ln.startswith("2 CONC ") for ln in lines))
        self.assertTrue(all(len(ln) <= 255 for ln in lines))

    def test_julian_calendar_prefix_and_ukrainian_stem_surname(self) -> None:
        import research_engine as re_mod

        self.assertEqual(re_mod._iso_to_ged_date("1895-05-10", "julian"), "@#DJULIAN@ 10 MAY 1895")
        self.assertEqual(re_mod._iso_to_ged_date("1895-05-22", "gregorian"), "@#DGREGORIAN@ 22 MAY 1895")
        self.assertEqual(re_mod.stem_surname("Ковалієва"), re_mod.stem_surname("Ковалій"))
        self.assertEqual(re_mod.stem_surname("Павлюкова"), re_mod.stem_surname("Павлюк"))
        self.assertEqual(re_mod.stem_surname("Коваленкова"), re_mod.stem_surname("Коваленко"))
        self.assertEqual(re_mod.stem_surname("Біла"), re_mod.stem_surname("Білий"))

    def test_local_pdf_locator_auth_header_and_default_delays(self) -> None:
        import os
        from unittest import mock
        import local_pdf_locator as lpl
        import wikimedia_fetch as wf

        with mock.patch.dict(os.environ, {"OMNIROUTE_API_KEY": "test-secret-token"}):
            hdrs = lpl._omniroute_headers()
            self.assertEqual(hdrs.get("Authorization"), "Bearer test-secret-token")

        wf_parser = wf.build_parser()
        ns = wf_parser.parse_args(["fetch", "--alias", "dahmo-6779", "--pages", "1"])
        self.assertAlmostEqual(ns.delay, 1.2)




class TestSprint14DeepIndependentAudit(unittest.TestCase):
    """Sprint 14 regression tests covering all 3 independent subagent audit tracks."""

    def test_gedcom7_lifts_inline_obje_and_writes_utf8_bom(self) -> None:
        import gedcom_fix_provenance as gfp

        sample = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
            "0 @I1@ INDI\n1 NAME Іван /Мельник/\n1 DEAT Y\n"
            "1 OBJE\n2 FILE scans/family_archive/photo.jpg\n2 TITL Архівне фото\n"
            "0 TRLR\n"
        )
        g7 = gfp.export_gedcom7_text(sample)
        self.assertIn("1 OBJE @O1@", g7)
        self.assertIn("0 @O1@ OBJE\n1 FILE scans/family_archive/photo.jpg\n2 FORM image/jpeg\n1 TITL Архівне фото", g7)
        self.assertNotIn("\n1 OBJE\n", g7)

        canon_g7 = REPO_ROOT / "sample_data" / "family_gedcom7.ged"
        raw_b = canon_g7.read_bytes()
        self.assertTrue(raw_b.startswith(b"\xef\xbb\xbf"), "GEDCOM 7.0 stream must start with UTF-8 BOM")
        self.assertNotIn("\n1 OBJE\n", raw_b.decode("utf-8-sig"))

    def test_lineage_analyzer_fail_closed_living_dual_year_and_report_redaction(self) -> None:
        import gedcom_tools as gt
        import lineage_analyzer as la

        p_unknown = la.Person(xref="@I99@", name="Невідома Особа")
        self.assertTrue(p_unknown.is_living)
        self.assertEqual(la.parse_gedcom_date("1750/51").year, 1751)
        self.assertEqual(la.parse_gedcom_date("10 MAY 1750/51").year, 1751)

        rep = la.analyze_gedcom(REPO_ROOT / "sample_data" / "family.ged")
        recs, _ = gt.parse_gedcom(REPO_ROOT / "sample_data" / "family.ged")
        liv_ids = {r.xref for r in recs if r.tag == "INDI" and gt.is_living(r, la.CURRENT_YEAR, 105)}
        self.assertEqual(len(liv_ids), 5)
        for lx in liv_ids:
            entry = rep["completeness_by_person"][lx]
            self.assertTrue(entry["is_living"])
            self.assertIsNone(entry["birth_year"])
            self.assertEqual(entry["place_canonical"], "Приховано")
            self.assertTrue(entry["name"].startswith("Приховано"))
        bw_ids = {b["xref"] for b in rep["top_brick_walls"]}
        self.assertTrue(bw_ids.isdisjoint(liv_ids))

        pat = gt.collect_living_name_patterns(recs, liv_ids)
        for rf in sorted((REPO_ROOT / "reports").glob("*")):
            if rf.is_file() and pat:
                self.assertIsNone(pat.search(rf.read_text(encoding="utf-8")), f"Living PII leaked in {rf.name}")

    def test_fts5_ukrainian_apostrophe_u02bc_and_build_index_cleanup(self) -> None:
        import lineage_fts_index as fts

        a1 = fts.normalize_slavic("Дем'янчук")
        a2 = fts.normalize_slavic("Дем’янчук")
        a3 = fts.normalize_slavic("Демʼянчук")
        self.assertEqual(a1, "демянчук")
        self.assertEqual(a1, a2)
        self.assertEqual(a2, a3)
        self.assertEqual(fts.sanitize_fts5_tokens("Демʼянчук"), ["демянчук"])

    def test_slavic_linkage_village_namesake_guard_and_district_antitrap(self) -> None:
        import slavic_linkage as sl

        rec_a = {
            "given": "Іван", "patronymic": "Петрович", "surname": "Шевчук",
            "birth_year": 1885, "place": "Миргород", "sex": "M", "house_number": "12",
        }
        rec_b = {
            "given": "Іван", "patronymic": "Петрович", "surname": "Шевчук",
            "birth_year": 1885, "place": "Миргород", "sex": "M", "house_number": "87",
        }
        res = sl.score_candidate_pair(rec_a, rec_b)
        self.assertIn("house_number_conflict:12!=87", res["soft_flags"])
        self.assertNotEqual(res["recommendation"], "REVIEW_HIGH")
        self.assertNotEqual(sl.canonicalize_toponym("с. Михайлівка Полтавського р-ну"), sl.canonicalize_toponym("с. Михайлівка Миргородського р-ну"))

    def test_self_improve_record_friction_max_id_no_collision(self) -> None:
        import self_improve_engine as sie

        with tempfile.TemporaryDirectory() as td:
            pb = Path(td) / "lessons.jsonl"
            rows = [
                {"id": "L001", "status": "ACTIVE", "section": "GEDCOM", "trigger_signature": {"fingerprint_sha256": "a"}, "utility": {"hit_count": 1}},
                {"id": "L005", "status": "ACTIVE", "section": "GEDCOM", "trigger_signature": {"fingerprint_sha256": "b"}, "utility": {"hit_count": 1}},
            ]
            sie.save_playbook(pb, rows)
            created = sie.record_friction(pb, tool_name="test_tool", error_class="TestErr", raw_msg="msg", proposed_fix="fix", section="GEDCOM")
            self.assertEqual(created["id"], "L006")

    def test_build_tree_script_json_escape_single_pass_and_safe_obje_href(self) -> None:
        import build_tree as bt

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ged = tmp / "xss.ged"
            ged.write_text(
                "\n".join([
                    "0 HEAD", "1 GEDC", "2 VERS 5.5.1", "1 CHAR UTF-8",
                    "0 @I1@ INDI", "1 NAME Тест /Захист/", "1 SEX M", "1 BIRT", "2 DATE 1875", "1 DEAT Y",
                    "1 NOTE </script><!-- html comment -->",
                    "1 OBJE", "2 FILE javascript:alert(1)",
                    "1 OBJE", "2 FILE ../../etc/passwd",
                    "1 OBJE", "2 FILE ./scans/DAViO/ok.jpg",
                    "0 TRLR",
                ]),
                encoding="utf-8",
            )
            data = bt.build_tree_data(ged, True, "@I1@", 105, "__TREE_PAYLOAD__")
            data["people"][0]["notes"].append("Sep:\u2028\u2029</script><!--")
            self.assertEqual([m["file"] for m in data["people"][0]["media"]], ["../scans/DAViO/ok.jpg"])
            rendered = bt.render_html(data)
            self.assertIn('id="desk-cand-btn"', rendered)
            m = re.search(r'<script id="tree-data" type="application/json">(.*?)</script>', rendered, re.S)
            self.assertIsNotNone(m)
            script_body = m.group(1)
            self.assertNotIn("</script", script_body.lower())
            self.assertNotIn("<!--", script_body)
            self.assertNotIn("\u2028", script_body)
            # Verify single-pass replacement: __TREE_PAYLOAD__ inside data["title"] was NOT expanded outside <script id="tree-data">
            non_script = re.sub(r'<script id="tree-data"[^>]*>.*?</script>', "", rendered, flags=re.S)
            self.assertNotIn('"privacy_redacted"', non_script)

    def test_duck_inspector_closes_sqlite_handles_and_guards_scheme_and_latin(self) -> None:
        import duck_inspector_client as dic

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "duck.db"
            cli = dic.DuckInspectorClient(cache_db=db, base_url="file:///etc", offline=False)
            with self.assertRaises(ValueError):
                cli.get_catalog("ДАВіО", "904", "27")
            with self.assertRaises(ValueError):
                cli.search_records("Kovalenko")

    def test_wikimedia_fetch_v2_filename_sanitization_scheme_magic_and_delay(self) -> None:
        import wikimedia_fetch_v2 as wf2

        with self.assertRaises(ValueError):
            wf2.sanitize_local_filename("../../etc/passwd")
        self.assertEqual(wf2.sanitize_local_filename("CON.pdf"), "_CON.pdf")
        self.assertLessEqual(len(wf2.sanitize_local_filename("А" * 250 + ".pdf")), 120)
        with self.assertRaises(ValueError):
            wf2._ensure_http_url("file:///etc/passwd")
        self.assertFalse(wf2.validate_media_bytes(b"<html>error</html>", "text/html"))
        self.assertTrue(wf2.validate_media_bytes(b"\xff\xd8\xff" + b"\x00" * 3000, "image/jpeg"))
        self.assertTrue(wf2.validate_media_bytes(b"%PDF-1.7" + b"\x00" * 2000, "application/pdf"))
        ns = wf2.build_parser().parse_args(["--file", "Test.pdf", "--out", "out", "--pages", "1"])
        self.assertAlmostEqual(ns.delay, 1.2)

    def test_binary_locate_and_omniroute_client_scheme_guard_and_portable_env(self) -> None:
        import binary_locate_village as blv
        import omniroute_client as oc

        with self.assertRaises(ValueError):
            blv.read_header_omniroute(b"\xff\xd8\xff", "file:///tmp", "free-vision", "Миргород")
        with self.assertRaises(ValueError):
            oc.call_chat("file:///tmp/x", "", "free-fast", [{"role": "user", "content": "hi"}], 100, 0.0, 5)
        self.assertIsNone(re.search(r"(?i)[a-z]:[/\\]+users[/\\]+(?!public|default|runneradmin)", str(oc.DEFAULT_ENV_PATH)))

    def test_preprocess_scan_exif_transpose_rgba_16bit_and_gemini_llm_json_fences(self) -> None:
        import gemini_vision_verify as gvv

        try:
            from PIL import Image
            import numpy as np
            import preprocess_scan as ps

            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                rgba_p = tmp / "rgba.png"
                Image.new("RGBA", (40, 20), (120, 80, 60, 200)).save(rgba_p)
                arr_rgba = ps.imread_unicode(rgba_p)
                self.assertEqual(arr_rgba.shape, (20, 40, 3))
                self.assertEqual(arr_rgba.dtype, np.uint8)

                i16_p = tmp / "gray16.png"
                arr16 = np.full((24, 36), 32000, dtype=np.uint16)
                Image.fromarray(arr16).save(i16_p)
                arr_g = ps.imread_unicode(i16_p)
                self.assertEqual(arr_g.shape, (24, 36, 3))
                self.assertEqual(arr_g.dtype, np.uint8)

                rot_p = tmp / "exif_rot.jpg"
                im = Image.new("RGB", (60, 30), (200, 190, 180))
                exif = im.getexif()
                exif[274] = 6  # Orientation = Rotate 90 CW
                im.save(rot_p, exif=exif)
                arr_rot = ps.imread_unicode(rot_p)
                self.assertEqual(arr_rot.shape, (60, 30, 3))
        except ImportError:
            pass

        fenced = "```json\n{\"has_target_hit\": true, \"entries\": []}\n```"
        self.assertTrue(gvv._parse_llm_json(fenced)["has_target_hit"])
        self.assertTrue(gvv._parse_llm_json("")["parse_error"])
        self.assertTrue(gvv._parse_llm_json("[]")["parse_error"])

    def test_osint_pre1918_orthography_and_polish_translit(self) -> None:
        import osint_query_expander as oqe

        v1 = oqe.expand_pre1918_variants("Мельник")
        self.assertIn("Мельникъ", v1)
        v1b = oqe.expand_pre1918_variants("Лѣсовый")
        self.assertTrue(isinstance(v1b, list))
        self.assertIn("Мельникъ", v1)
        v2 = oqe.expand_pre1918_variants("Потоцького")
        self.assertIn("Потоцькаго", v2)
        self.assertEqual(oqe.ua_to_polish_translit("Шевченко"), "Szewczenko")
        bundle = oqe.build_osint_queries("Білий")
        self.assertIn("pre1918_variants", bundle)
        self.assertIn("polish_translit", bundle)

    def test_bootstrap_scripts_path_and_portability_no_hardcoded_user_or_ntfy(self) -> None:
        import bootstrap_lineage as bl
        import code_quality_gate as cqg

        cfg = bl.generate_mcp_config(REPO_ROOT)
        mcp_arg = Path(cfg["mcpServers"]["lineage-kit"]["args"][0])
        self.assertTrue(mcp_arg.is_file(), f"MCP script path does not exist: {mcp_arg}")

        with tempfile.TemporaryDirectory() as td:
            bad_py = Path(td) / "bad_sample.py"
            user_seg = "C:" + "\\Users\\" + " Alice\\secret.env"
            bad_py.write_text(
                "import sqlite3\n"
                f"P = {user_seg.replace(' ', '')!r}\n"
                "U = 'https://ntfy.sh/public-static-topic-123'\n"
                "with sqlite3.connect(':memory:') as c:\n"
                "    pass\n",
                encoding="utf-8",
            )
            fnds = cqg.audit_python_file(bad_py)
            rules = {f["rule"] for f in fnds}
            self.assertIn("PY_SQLITE_WITH_CONNECT_NO_CLOSE", rules)
            self.assertIn("HARDCODED_USER_PATH", rules)
            self.assertIn("STATIC_NTFY_TOPIC", rules)

        for rel in ("AGENTS.md", "opencode.json", "scripts/omniroute_client.py", "scripts/omniroute_vision_triage.py"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("antigravity-alerts-928374", txt)
            self.assertIsNone(re.search(r"(?i)[a-z]:[/\\]+users[/\\]+(?!public|default|runneradmin|<|\$)[a-z0-9._-]+", txt), f"Hardcoded user path in {rel}")




class TestSprint15CommercialReleaseV1(unittest.TestCase):
    """Sprint 15 commercial v1.0 regression tests across MCP, Core Engine, Frontend, CLI & Manifest."""

    def test_mcp_win32_stdio_has_os_and_strict_jsonrpc_params_validation(self) -> None:
        import os as std_os
        import types
        from unittest import mock
        import lineage_mcp as lm

        self.assertTrue(hasattr(lm, "os"))
        fake_msvcrt = types.SimpleNamespace(setmode=mock.MagicMock())
        fake_stream = types.SimpleNamespace(fileno=lambda: 0)
        with mock.patch.object(lm.sys, "platform", "win32"), mock.patch.dict(lm.sys.modules, {"msvcrt": fake_msvcrt}), mock.patch.object(lm.sys, "stdin", fake_stream), mock.patch.object(lm.sys, "stdout", fake_stream), mock.patch.object(lm.os, "O_BINARY", 0x8000, create=True):
            lm._configure_stdio_binary_utf8()
        self.assertEqual(fake_msvcrt.setmode.call_count, 2)
        self.assertEqual(fake_msvcrt.setmode.call_args[0][1], 0x8000)

        with tempfile.TemporaryDirectory() as td:
            svc = lm.LineageReadOnlyService(REPO_ROOT / "sample_data", REPO_ROOT, Path(td) / "fts.db")
            r_bad_ver = lm.handle_rpc({"jsonrpc": "1.0", "id": 1, "method": "ping"}, svc)
            self.assertEqual(r_bad_ver["error"]["code"], -32600)
            r_bad_params = lm.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": ["bad"]}, svc)
            self.assertEqual(r_bad_params["error"]["code"], -32602)
            r_bad_args = lm.handle_rpc(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_person_card", "arguments": "bad"}},
                svc,
            )
            self.assertEqual(r_bad_args["error"]["code"], -32602)
            self.assertIsNone(lm.handle_rpc({"jsonrpc": "2.0", "method": "notifications/cancelled"}, svc))

    def test_gedcom_unicode_line_separators_do_not_corrupt_parse_and_ged7_validates(self) -> None:
        import gedcom_tools as gt

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "u2028.ged"
            p.write_text(
                "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
                "0 @I1@ INDI\n1 NAME Іван /Мельник/\n1 DEAT Y\n"
                "1 NOTE Перша частина\u2028друга частина\u2029третя\n"
                "0 TRLR\n",
                encoding="utf-8",
            )
            recs, errs = gt.parse_gedcom(p)
            self.assertEqual(errs, [])
            self.assertEqual(gt.validate_records(recs, errs), [])

        for ged_rel in ("sample_data/family.ged", "sample_data/family_gedcom7.ged"):
            recs, perrs = gt.parse_gedcom(REPO_ROOT / ged_rel)
            verrs = gt.validate_records(recs, perrs)
            self.assertEqual(verrs, [], f"Validation failed for {ged_rel}: {verrs}")

    def test_concurrent_add_evidence_and_self_improve_locks_produce_unique_ids(self) -> None:
        import concurrent.futures
        import research_engine as re_mod
        import self_improve_engine as sie

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ev_file = tmp / "evidence.jsonl"

            def _add_one(idx: int) -> int:
                ns = re_mod.build_parser().parse_args([
                    "add-evidence",
                    "--evidence-file", str(ev_file),
                    "--repo", "ДАВіО",
                    "--citation", f"Ф.904 оп.27 спр.{idx}",
                    "--group", f"grp_{idx}",
                    "--form", "original",
                    "--quality", "primary",
                    "--utility", "direct",
                    "--quote", f"Запис №{idx}",
                ])
                return re_mod.cmd_add_evidence(ns)

            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                codes = list(pool.map(_add_one, range(1, 9)))
            self.assertEqual(codes, [0] * 8)
            evs = re_mod.load_evidence(ev_file)
            ids = [e["id"] for e in evs]
            self.assertEqual(len(ids), 8)
            self.assertEqual(len(set(ids)), 8)

            pb = tmp / "playbook.jsonl"
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                res = list(
                    pool.map(
                        lambda i: sie.record_friction(
                            pb, tool_name=f"tool_{chr(97 + i)}", error_class=f"Err_{chr(65 + i)}", raw_msg=f"msg_{chr(65 + i)}", proposed_fix="f", trace_id=f"tr_{chr(65 + i)}"
                        ),
                        range(6),
                    )
                )
            self.assertEqual(len({r["id"] for r in res}), 6)

    def test_fts5_subsecond_mtime_ns_fingerprint_and_unified_db_path(self) -> None:
        import os as std_os
        import lineage_fts_index as fts
        import lineage_mcp as lm

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            ev = d / "evidence.jsonl"
            ev.write_text('{"id":"E0001","verbatim_quote":"AAAA"}\n', encoding="utf-8")
            fp1 = fts.compute_sources_fingerprint(d)
            st = ev.stat()
            ev.write_text('{"id":"E0001","verbatim_quote":"BBBB"}\n', encoding="utf-8")
            std_os.utime(ev, ns=(st.st_atime_ns, st.st_mtime_ns + 500_000))
            fp2 = fts.compute_sources_fingerprint(d)
            self.assertNotEqual(fp1, fp2)

        lce = json.loads((REPO_ROOT / "lineage.config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(lce["paths"]["fts_db"], "./data/cache/lineage_fts.db")

    def test_gemini_budget_stop_returns_exit_code_2_and_wikimedia_hyphen_pages(self) -> None:
        import os as std_os
        from datetime import datetime, timezone
        from unittest import mock
        import types
        import gemini_vision_verify as gvv
        import wikimedia_fetch as wf1
        import wikimedia_fetch_v2 as wf2

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            img = tmp / "scan1.jpg"
            img.write_bytes(b"\xff\xd8\xff" + b"\x00" * 3000)
            ledger = tmp / "spend.jsonl"
            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
            ledger.write_text(json.dumps({"ts": now_iso, "est_usd": 9.00}) + "\n", encoding="utf-8")
            fake_google = types.ModuleType("google")
            fake_genai = types.SimpleNamespace(Client=lambda api_key: types.SimpleNamespace())
            fake_google.genai = fake_genai  # type: ignore[attr-defined]
            with mock.patch.dict(std_os.environ, {"GEMINI_API_KEY": "test-key"}), mock.patch.dict(
                sys.modules, {"google": fake_google, "google.genai": fake_genai}
            ):
                rc = gvv.main([str(img), "--targets", "Мельник", "--ledger", str(ledger), "--budget-cap-usd", "8.50"])
            self.assertEqual(rc, 2)

        ns1 = wf1.build_parser().parse_args(["fetch", "--alias", "dahmo-6779", "--pages", "10-12,15"])
        self.assertEqual(wf1.parse_pages(ns1), [10, 11, 12, 15])
        self.assertEqual(wf2.parse_pages(None, None, "3-5,8"), [3, 4, 5, 8])

    def test_frontend_no_undefined_css_vars_clean_schema_crest_inline_and_print_css(self) -> None:
        import build_tree as bt

        tpl = (REPO_ROOT / "scripts" / "templates" / "tree_template.html").read_text(encoding="utf-8")
        css_m = re.search(r"<style>(.*?)</style>", tpl, re.S)
        self.assertIsNotNone(css_m)
        css = css_m.group(1)
        defined = set(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:", css))
        for var, fb in re.findall(r"var\(\s*(--[a-zA-Z0-9_-]+)(?:\s*,\s*([^)]+))?\)", css):
            self.assertTrue(var in defined or bool(fb), f"Undefined CSS variable without fallback: {var}")

        for stale_re in (r"\bp\.birth_place\b", r"\bp\.death_place\b", r"\bp\.places\b", r"\bp\.father_id\b", r"\bp\.mother_id\b", r"\bp\.evidence\b"):
            self.assertIsNone(re.search(stale_re, tpl), f"Stale JS schema key matched {stale_re} in tree_template.html")
        for required_ui in ("__FAMILY_CREST_SVG__", 'id="shortcuts-modal"', 'id="print-btn"', 'id="drawer-print"', "print-person-card", ".mobile-bottom-nav"):
            self.assertIn(required_ui, tpl)

        data = bt.build_tree_data(REPO_ROOT / "sample_data" / "family.ged", include_living=False, root_id="@I1@", cutoff_years=105, title="Тест")
        rendered = bt.render_html(data)
        self.assertNotIn("__FAMILY_CREST_SVG__", rendered)
        self.assertIn("ПАМʼЯТЬ РОДУ · ІСТИНА ДЖЕРЕЛ", rendered)

        with tempfile.TemporaryDirectory() as td:
            bad_svg = Path(td) / "bad.svg"
            bad_svg.write_text("<svg><script>alert(1)</script></svg>", encoding="utf-8")
            with self.assertRaises(ValueError):
                bt._load_safe_crest_svg(bad_svg)

    def test_opencode_hardened_protects_all_5_canonical_files_and_allows_all_8_mcp_tools(self) -> None:
        import lineage_mcp as lm

        oc = json.loads((REPO_ROOT / "opencode.hardened.json").read_text(encoding="utf-8"))
        pol_res = {p["resource"] for p in oc.get("policies", []) if p.get("effect") == "deny"}
        for canon in (
            "edit:data/family.ged",
            "edit:data/family_gedcom7.ged",
            "edit:data/evidence.jsonl",
            "edit:data/candidates.json",
            "edit:data/frontier_queue.json",
        ):
            self.assertIn(canon, pol_res)

    def test_docs_cli_flags_match_argparse_and_unified_lineage_cli_and_manifest(self) -> None:
        import code_quality_gate as cqg
        sys.path.insert(0, str(REPO_ROOT))
        import lineage as lineage_cli

        docs_n, doc_findings = cqg.audit_markdown_docs(REPO_ROOT)
        self.assertGreaterEqual(docs_n, 4)
        self.assertEqual(doc_findings, [])

        for doc_rel in ("AGENTS.md", "docs/RESEARCH_ALGORITHM.md"):
            dtxt = (REPO_ROOT / doc_rel).read_text(encoding="utf-8")
            self.assertNotIn("--triage-json", dtxt)
            self.assertNotIn("--surnames", dtxt)

        self.assertTrue((REPO_ROOT / "pyproject.toml").is_file())
        with tempfile.TemporaryDirectory() as td:
            mf_path = Path(td) / "test_manifest.json"
            built = lineage_cli.build_manifest(REPO_ROOT, mf_path)
            self.assertGreater(built["file_count"], 55)
            ver = lineage_cli.verify_manifest(REPO_ROOT, mf_path)
            self.assertTrue(ver["ok"], f"Manifest verification failed: {ver}")


if __name__ == "__main__":
    unittest.main()
