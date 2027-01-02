#!/usr/bin/env python3
"""Regression tests for P0 security fixes and P1 token/speed optimizations."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gemini_vision_verify as gvv
import generate_architecture_snapshot as gas
import leak_guard
import lineage_mcp
import omniroute_vision_triage as ovt


class TestTokenAndSecurityOptimizations(unittest.TestCase):
    def test_gemini_md_has_no_windows_user_path_leak(self) -> None:
        violations = leak_guard.scan_working_tree(REPO_ROOT)
        gemini_hits = [v for v in violations if v.get("file") == "GEMINI.md"]
        self.assertEqual(gemini_hits, [], f"GEMINI.md still leaks paths: {gemini_hits}")

    def test_agents_md_compact_token_budget(self) -> None:
        txt = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(txt.encode("utf-8")), 4000, "AGENTS.md should stay compact (<=4KB)")
        self.assertIn("docs/RESEARCH_ALGORITHM.md", txt)
        self.assertIn("gemini_vision_verify.py", txt)
        self.assertIn("omniroute_vision_triage.py", txt)

    def test_mcp_tools_list_compact_and_valid(self) -> None:
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        with tempfile.TemporaryDirectory() as td:
            svc = lineage_mcp.LineageReadOnlyService(
                data_dir=REPO_ROOT / "sample_data",
                repo_root=REPO_ROOT,
                db_path=Path(td) / "idx.db",
            )
            resp = lineage_mcp.handle_rpc(req, svc)
        assert resp is not None
        tools = resp["result"]["tools"]
        self.assertEqual(len(tools), 8)
        payload = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(len(payload), 3600, f"tools/list too verbose: {len(payload)} chars")

    def test_mcp_mtime_cache_hits_and_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            ged = tdp / "family.ged"
            ged.write_text("0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Ivan /Test/\n0 TRLR\n", encoding="utf-8")
            svc = lineage_mcp.LineageReadOnlyService(data_dir=tdp, repo_root=REPO_ROOT, db_path=tdp / "idx.db")
            c1 = svc.get_person_card("@I1@")
            self.assertEqual(c1["names"], ["Ivan /Test/"])
            self.assertIn(ged, svc._text_cache)
            # Modify file size/mtime -> cache must invalidate automatically
            time.sleep(0.02)
            ged.write_text("0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Petro /Updated/\n0 TRLR\n", encoding="utf-8")
            c2 = svc.get_person_card("@I1@")
            self.assertEqual(c2["names"], ["Petro /Updated/"])

    def test_compact_architecture_snapshot_saves_tokens(self) -> None:
        full_md = gas.build_snapshot(REPO_ROOT, compact=False)
        compact_md = gas.build_snapshot(REPO_ROOT, compact=True)
        self.assertLess(len(compact_md), len(full_md) * 0.5, "Compact snapshot should save >50% size")
        self.assertNotIn("## Scripts Inventory", compact_md)

    def test_gemini_vision_response_schema_and_pil_resize(self) -> None:
        schema = gvv.build_response_schema(with_bboxes=True)
        self.assertEqual(schema["type"], "OBJECT")
        self.assertIn("box_2d", schema["properties"]["entries"]["items"]["properties"])
        schema_no_bb = gvv.build_response_schema(with_bboxes=False)
        self.assertNotIn("box_2d", schema_no_bb["properties"]["entries"]["items"]["properties"])
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as td:
            big = Path(td) / "big.png"
            Image.new("RGB", (2400, 1800), (220, 210, 190)).save(big, format="PNG")
            raw_size = big.stat().st_size
            out_bytes, mime = gvv._prepare_image_bytes(big, max_side=1200)
            self.assertEqual(mime, "image/jpeg")
            self.assertLess(len(out_bytes), raw_size)

    def test_omniroute_montage_grid_2x2(self) -> None:
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as td:
            imgs = []
            for i in range(4):
                p = Path(td) / f"page_{i+1:03d}.jpg"
                Image.new("RGB", (800, 1000), (200 + i * 10, 200, 190)).save(p, format="JPEG")
                imgs.append(p)
            jpg_bytes, tile_map = ovt.build_montage_grid(imgs, cols=2, tile_size=400, header_crop=True)
            self.assertTrue(jpg_bytes.startswith(b"\xff\xd8\xff"))
            self.assertEqual(len(tile_map), 4)
            self.assertEqual(tile_map[0]["tile"], 1)
            self.assertEqual(tile_map[3]["file"], "page_004.jpg")

    def test_mcp_prune_empty_reduces_payload(self) -> None:
        raw = {"xref": "@I1@", "names": ["Ivan"], "sex": "", "extra": None, "empty_list": [], "events": [{"tag": "BIRT", "date": "1850", "place": ""}]}
        pruned = lineage_mcp._prune_empty(raw)
        self.assertNotIn("sex", pruned)
        self.assertNotIn("extra", pruned)
        self.assertNotIn("empty_list", pruned)
        self.assertNotIn("place", pruned["events"][0])
        self.assertEqual(pruned["events"][0]["date"], "1850")

    def test_antigravity_skills_have_no_stale_ollama_references(self) -> None:
        for skill_md in (REPO_ROOT / ".agents" / "skills").rglob("SKILL.md"):
            txt = skill_md.read_text(encoding="utf-8")
            self.assertNotIn("qwen3.5", txt, f"Stale Ollama ref in {skill_md}")
            self.assertLessEqual(len(txt.encode("utf-8")), 1500, f"Skill too verbose: {skill_md}")

    def test_gemini_vision_antigravity_digest_collapses_negatives(self) -> None:
        results = [
            {"file": "p001.jpg", "result": {"has_target_hit": False, "entries": []}},
            {"file": "p002.jpg", "result": {"has_target_hit": True, "matched_surnames": ["Testov"], "village_or_parish": "Vulyha", "year_or_date_old_style": "1895", "entries": [{"confidence": "high", "verbatim_quote": "Ivan Testov"}]}},
            {"file": "p003.jpg", "result": {"has_target_hit": False, "entries": []}},
        ]
        digest = gvv.render_antigravity_digest(results)
        self.assertIn("hits=1, clean_neg=2", digest)
        self.assertIn("HIT `p002.jpg`", digest)
        self.assertIn("**Clean negatives (2):** p001.jpg, p003.jpg", digest)

    def test_parallel_runner_discovers_all_suites_and_gates(self) -> None:
        import run_parallel_tests as rpt
        jobs = rpt.build_jobs(REPO_ROOT, include_gates=True)
        names = [j[0] for j in jobs]
        self.assertIn("code_quality_gate", names)
        self.assertIn("leak_guard(working-tree)", names)
        self.assertIn("tests/test_token_optimizations.py", names)


if __name__ == "__main__":
    unittest.main()
