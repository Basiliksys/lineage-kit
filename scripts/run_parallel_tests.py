#!/usr/bin/env python3
"""Zero-dependency parallel test, quality-gate, and leak-guard runner for Lineage Kit.

Executes all test suites and static security gates concurrently in separate subprocesses
and prints a compact 1-screen summary (~120 tokens) to minimize Antigravity context usage.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_job(name: str, cmd: list[str], cwd: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
    dt = round(time.perf_counter() - t0, 2)
    combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
    ran_m = re.search(r"Ran\s+(\d+)\s+test", combined)
    skip_m = re.search(r"skipped=(\d+)", combined)
    fail_m = re.search(r"failures=(\d+)", combined)
    err_m = re.search(r"errors=(\d+)", combined)
    entry: dict[str, Any] = {
        "suite": name,
        "ok": proc.returncode == 0,
        "rc": proc.returncode,
        "sec": dt,
    }
    if ran_m:
        entry["tests"] = int(ran_m.group(1))
    if skip_m:
        entry["skipped"] = int(skip_m.group(1))
    if fail_m:
        entry["failures"] = int(fail_m.group(1))
    if err_m:
        entry["errors"] = int(err_m.group(1))
    if proc.returncode != 0:
        tail = [ln for ln in combined.strip().splitlines() if ln.strip()][-12:]
        entry["tail"] = "\n".join(tail)
    return entry


def build_jobs(repo_root: Path, include_gates: bool = True) -> list[tuple[str, list[str]]]:
    py = sys.executable
    jobs: list[tuple[str, list[str]]] = []
    for folder in ("scripts", "tests"):
        d = repo_root / folder
        if not d.is_dir():
            continue
        for tf in sorted(d.glob("test_*.py")):
            rel = tf.relative_to(repo_root).as_posix()
            jobs.append((rel, [py, "-X", "utf8", "-m", "unittest", str(tf)]))
    if include_gates:
        qg = repo_root / "scripts" / "code_quality_gate.py"
        if qg.is_file():
            jobs.append(("code_quality_gate", [py, "-X", "utf8", str(qg)]))
        lg = repo_root / "scripts" / "leak_guard.py"
        if lg.is_file():
            jobs.append(
                (
                    "leak_guard(working-tree)",
                    [py, "-X", "utf8", str(lg), "--repo-root", str(repo_root), "--mode", "working-tree"],
                )
            )
    return jobs


def run_parallel(repo_root: Path = REPO_ROOT, workers: int = 4, include_gates: bool = True) -> dict[str, Any]:
    t0 = time.perf_counter()
    jobs = build_jobs(repo_root, include_gates=include_gates)
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs) or 1))) as ex:
        futs = [ex.submit(_run_job, name, cmd, repo_root) for name, cmd in jobs]
        for fut in futs:
            results.append(fut.result())
    wall = round(time.perf_counter() - t0, 2)
    total_tests = sum(r.get("tests", 0) for r in results)
    total_skipped = sum(r.get("skipped", 0) for r in results)
    all_ok = all(r["ok"] for r in results)
    return {
        "ok": all_ok,
        "wall_sec": wall,
        "total_tests": total_tests,
        "skipped": total_skipped,
        "suites": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parallel test & QA runner (Antigravity compact output)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker processes (default 4)")
    parser.add_argument("--no-gates", action="store_true", help="Skip code_quality_gate and leak_guard")
    parser.add_argument("--json", action="store_true", help="Output compact single-line JSON")
    args = parser.parse_args(argv)

    summary = run_parallel(REPO_ROOT, workers=args.workers, include_gates=not args.no_gates)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    else:
        status = "PASS" if summary["ok"] else "FAIL"
        print(
            f"[{status}] {summary['total_tests']} tests ({summary['skipped']} skipped) "
            f"in {summary['wall_sec']}s (parallel workers={args.workers})"
        )
        for s in summary["suites"]:
            tag = "OK  " if s["ok"] else "FAIL"
            extra = f" tests={s['tests']}" if "tests" in s else ""
            print(f"  [{tag}] {s['suite']:36s} {s['sec']:4.2f}s{extra}")
            if not s["ok"] and s.get("tail"):
                print(s["tail"])
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
