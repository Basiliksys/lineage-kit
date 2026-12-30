"""Smoke & integration test suite for Lineage Kit."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def run_script(name: str, args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / name), *args],
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class TestLineageKit(unittest.TestCase):
    def test_demo_gedcom_validates(self) -> None:
        r = run_script("gedcom_tools.py", ["validate", str(ROOT / "data" / "family.ged")])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5 INDI, 2 FAM", r.stdout)

    def test_julian_to_gregorian_date(self) -> None:
        r = run_script("gedcom_tools.py", ["date", "1898-04-05", "--to-gregorian"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1898-04-17", r.stdout)

    def test_redact_hides_living_person(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "public.ged"
            r = run_script("gedcom_tools.py", ["redact", str(ROOT / "data" / "family.ged"), str(out)])
            self.assertEqual(r.returncode, 0, r.stderr)
            txt = out.read_text(encoding="utf-8")
            self.assertIn("1 living individual(s) redacted", r.stdout)
            self.assertNotIn("14 MAY 1985", txt)

    def test_build_tree_private_and_public(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            priv = Path(td) / "private.html"
            pub = Path(td) / "public.html"
            r1 = run_script("build_tree.py", ["--gedcom", str(ROOT / "data" / "family.ged"), "--out", str(priv), "--include-living"])
            r2 = run_script("build_tree.py", ["--gedcom", str(ROOT / "data" / "family.ged"), "--out", str(pub)])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            priv_html = priv.read_text(encoding="utf-8")
            pub_html = pub.read_text(encoding="utf-8")
            self.assertIn('id="desk-cand-btn"', priv_html)
            self.assertIn("Семен", priv_html)
            self.assertNotIn('id="desk-cand-btn"', pub_html)

    def test_hash_artifact_json(self) -> None:
        r = run_script("hash_artifact.py", [str(ROOT / "data" / "family.ged"), "--json"])
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(len(payload["sha256"]), 64)

    def test_init_workspace_creates_clean_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "my_family"
            r = run_script(
                "init_workspace.py",
                ["--target-dir", str(target), "--root-name", "Тест Особа", "--place", "с. Тест"],
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((target / "data" / "family.ged").is_file())
            self.assertTrue((target / "exports" / "family_tree_private.html").is_file())
            self.assertTrue((target / "exports" / "family_tree_public.html").is_file())


if __name__ == "__main__":
    unittest.main()
