#!/usr/bin/env python3
"""Smoke, integration, privacy & 5-layer anti-leak test suite for Lineage Kit v1.0.0."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SAMPLE = ROOT / "sample_data"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import export_notebooklm as enlm  # noqa: E402
import init_workspace as iw  # noqa: E402
import leak_guard as lg  # noqa: E402
import lineage_mcp as lm  # noqa: E402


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
        r = run_script("gedcom_tools.py", ["validate", str(SAMPLE / "family.ged")])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("12 INDI, 6 FAM", r.stdout)

    def test_julian_to_gregorian_date(self) -> None:
        r = run_script("gedcom_tools.py", ["date", "1898-04-05", "--to-gregorian"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1898-04-17", r.stdout)

    def test_redact_hides_living_person_and_oblique_mentions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "public.ged"
            r = run_script("gedcom_tools.py", ["redact", str(SAMPLE / "family.ged"), str(out)])
            self.assertEqual(r.returncode, 0, r.stderr)
            txt = out.read_text(encoding="utf-8")
            self.assertIn("5 living individual(s) redacted", r.stdout)
            self.assertNotIn("12 MAY 1996", txt)
            self.assertNotIn("Івана Петровича", txt)

    def test_build_tree_private_and_public(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            priv = Path(td) / "private.html"
            pub = Path(td) / "public.html"
            r1 = run_script("build_tree.py", ["--gedcom", str(SAMPLE / "family.ged"), "--out", str(priv), "--include-living"])
            r2 = run_script("build_tree.py", ["--gedcom", str(SAMPLE / "family.ged"), "--out", str(pub)])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            priv_html = priv.read_text(encoding="utf-8")
            pub_html = pub.read_text(encoding="utf-8")
            self.assertIn("connect-src 'none'", priv_html)
            self.assertIn("connect-src 'none'", pub_html)
            self.assertIn('id="desk-cand-btn"', priv_html)
            self.assertNotIn('id="desk-cand-btn"', pub_html)

    def test_hash_artifact_json(self) -> None:
        r = run_script("hash_artifact.py", [str(SAMPLE / "family.ged"), "--json"])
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
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertTrue((target / "data" / "family.ged").is_file())
            self.assertTrue((target / ".gitignore").is_file())
            self.assertTrue((target / "exports" / "family_tree_private.html").is_file())
            self.assertTrue((target / "exports" / "family_tree_public.html").is_file())


class TestLineageKitPrivacyAndAntiLeak(unittest.TestCase):
    def test_data_dir_is_not_tracked_in_git(self) -> None:
        proc = subprocess.run(["git", "ls-files", "data/"], cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(proc.stdout.strip(), "", "data/ must NEVER be tracked in Git!")

    def test_leak_guard_blocks_forbidden_paths_gedcom_secrets_paths_and_emails(self) -> None:
        self.assertEqual(lg.is_forbidden_repo_path("data/family.ged"), "FORBIDDEN_PRIVATE_DIRECTORY")
        self.assertEqual(lg.is_forbidden_repo_path("exports/family_tree_private.html"), "FORBIDDEN_PRIVATE_DIRECTORY")
        self.assertEqual(lg.is_forbidden_repo_path("reports/lineage_health_report.json"), "FORBIDDEN_PRIVATE_DIRECTORY")
        self.assertEqual(lg.is_forbidden_repo_path("scans/DAViO/page_01.jpg"), "FORBIDDEN_PRIVATE_DIRECTORY")
        self.assertEqual(lg.is_forbidden_repo_path(".env"), "FORBIDDEN_CONFIG_OR_SECRET_FILE")
        self.assertEqual(lg.is_forbidden_repo_path("lineage.config.json"), "FORBIDDEN_CONFIG_OR_SECRET_FILE")
        self.assertIsNone(lg.is_forbidden_repo_path(".env.example"))
        self.assertIsNone(lg.is_forbidden_repo_path("sample_data/family.ged"))

        raw_ged = b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n1 NAME Private /Person/\n0 @F1@ FAM\n1 HUSB @I1@\n0 TRLR\n"
        f_ged = lg.scan_blob_bytes("notes/my_tree.txt", raw_ged)
        self.assertTrue(any(f["rule"] == "RAW_GEDCOM_OUTSIDE_SAMPLE_DATA" for f in f_ged))

        fake_google_key = "AIzaSy" + ("A" * 33)
        fake_pat = "ghp_" + ("B" * 36)
        fake_win_path = "C:" + "\\Users\\" + "RealOwner\\Documents\\family.ged"
        fake_email = "real.owner" + "@" + "gmail.com"
        payload = f"KEY={fake_google_key}\nPAT={fake_pat}\nNTFY=https://ntfy.sh/my-secret-alerts-99\nPATH={fake_win_path}\nMAIL={fake_email}\n".encode("utf-8")
        f_sec = lg.scan_blob_bytes("scripts/custom_helper.py", payload)
        rules = {f["rule"] for f in f_sec}
        self.assertIn("SECRET_GOOGLE_API_KEY", rules)
        self.assertIn("SECRET_GITHUB_PAT", rules)
        self.assertIn("SECRET_STATIC_NTFY_TOPIC", rules)
        self.assertIn("PII_WINDOWS_USER_PATH", rules)
        self.assertIn("PII_PERSONAL_EMAIL", rules)

    def test_git_pre_commit_hook_blocks_forced_add_of_private_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "scripts").mkdir()
            (repo / ".githooks").mkdir()
            (repo / "data").mkdir()
            (repo / "scripts" / "leak_guard.py").write_bytes((SCRIPTS / "leak_guard.py").read_bytes())
            (repo / ".githooks" / "pre-commit").write_bytes((ROOT / ".githooks" / "pre-commit").read_bytes())
            if os.name != "nt":
                (repo / ".githooks" / "pre-commit").chmod(0o755)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.email", "test@users.noreply.github.com"], cwd=str(repo), check=True)
            lg.install_hooks(repo)

            (repo / ".gitignore").write_text("/data/\n", encoding="utf-8")
            (repo / "data" / "family.ged").write_text("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n0 TRLR\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore", "scripts/leak_guard.py", ".githooks/pre-commit"], cwd=str(repo), check=True)
            subprocess.run(["git", "add", "-f", "data/family.ged"], cwd=str(repo), check=True)
            commit_bad = subprocess.run(["git", "commit", "-m", "accidental leak"], cwd=str(repo), capture_output=True, text=True)
            self.assertNotEqual(commit_bad.returncode, 0)
            self.assertIn("FORBIDDEN_PRIVATE_DIRECTORY", commit_bad.stderr)

    def test_mcp_redact_living_and_sensitive_path_block(self) -> None:
        for blocked in (".env", ".env.local", "lineage.config.json", ".git/config", "backups/snap.ged", "secret.key"):
            with self.assertRaises(ValueError):
                lm.safe_resolve_under(ROOT, blocked)
        with tempfile.TemporaryDirectory() as td:
            svc = lm.LineageReadOnlyService(SAMPLE, ROOT, Path(td) / "mcp_priv.db", redact_living=True)
            c1 = svc.dispatch("get_person_card", {"indi_id": "@I1@"})
            self.assertTrue(c1.get("redacted"))
            c11 = svc.dispatch("get_person_card", {"indi_id": "@I11@"})
            self.assertTrue(c11.get("redacted"))
            c4 = svc.dispatch("get_person_card", {"indi_id": "@I4@"})
            self.assertNotIn("Івана Петровича", " ".join(c4.get("notes", [])))

    def test_notebooklm_rejects_unsafe_cutoff_under_105_years(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                enlm.export_bundle(out_dir=Path(td) / "nlm", redact_cutoff=80)

    def test_repository_working_tree_has_zero_leaks(self) -> None:
        findings = lg.scan_working_tree(ROOT)
        self.assertEqual(findings, [], f"Leak guard detected violations in repo working tree: {findings}")


    def test_mcp_registry_server_json_and_github_pages_workflow(self) -> None:
        srv = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
        self.assertEqual(srv["name"], "io.github.Basiliksys/lineage-kit")
        self.assertLessEqual(len(srv["description"]), 100)
        self.assertEqual(srv["packages"][0]["registryType"], "pypi")
        self.assertEqual(srv["packages"][0]["identifier"], "lineage-kit")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"mcp-name: {srv['name']}", readme)
        pages_wf = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        self.assertIn("actions/deploy-pages@v4", pages_wf)
        self.assertIn("leak-scan --mode exports --cutoff-years 105", pages_wf)
        self.assertTrue((ROOT / "docs" / "LAUNCH_KIT.md").is_file())

if __name__ == "__main__":
    unittest.main()
