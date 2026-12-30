#!/usr/bin/env python3
"""
archive_dossier_builder.py — Generates actionable Ukrainian archival research
dossiers and ready-to-send official inquiry drafts (ДАВіО / ЦДІАК) strictly
grounded in verified GEDCOM records and lineage_analyzer.py ROI scores.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import lineage_analyzer as la


def generate_pre1918_variants(name: str) -> list[str]:
    """Generate conservative pre-1918 Cyrillic & Russian-imperial orthographic variants."""
    raw = (name or "").strip()
    if not raw:
        return []
    variants = [raw]
    # Basic Ukrainian -> pre-1918 imperial parish spelling shifts
    v_ru = raw.replace("і", "и").replace("І", "И").replace("ї", "и").replace("є", "е").replace("ґ", "г")
    if v_ru != raw:
        variants.append(v_ru)
    # Patronymic / surname common metric-book forms
    v_arch = (
        v_ru.replace("Филип", "Ѳилип")
        .replace("Федор", "Ѳедоръ")
        .replace("Мельник", "Мельникъ")
    )
    if v_arch not in variants:
        variants.append(v_arch)
    return variants[:4]


def build_dossier_payload(ged_path: Path, top_n: int = 10) -> dict[str, Any]:
    report = la.analyze_gedcom(ged_path)
    brick_walls = report["top_brick_walls"][:top_n]
    anomalies = [f for f in report["findings"] if f["severity"] in ("ERROR", "WARN")]

    targets: list[dict[str, Any]] = []
    for idx, bw in enumerate(brick_walls, 1):
        yr = bw.get("birth_year")
        win = f"{yr - 3}–{yr + 3}" if isinstance(yr, int) else "орієнтовно XIX ст. (уточнити за дітьми)"
        targets.append({
            "rank": idx,
            "xref": bw["xref"],
            "name": bw["name"],
            "spelling_variants": generate_pre1918_variants(bw["name"]),
            "birth_year": yr,
            "search_window": win,
            "place": bw["place"],
            "completeness_pct": bw["completeness_pct"],
            "roi": bw["brick_wall_roi"],
            "missing": bw["missing_fields"],
            "archives": bw["suggested_repos"],
        })

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_file": ged_path.name,
        "summary": report["summary"],
        "anomalies": anomalies,
        "targets": targets,
    }


def render_action_plan_md(dossier: dict[str, Any]) -> str:
    s = dossier["summary"]
    lines = [
        f"# Архівний план дій (Brick-Wall Dossier) — `{dossier['source_file']}`",
        "",
        f"- **Згенеровано:** {dossier['generated_at']}",
        f"- **Осіб / Сімей:** {s['persons_total']} INDI / {s['families_total']} FAM | **Цілісність:** {s['health_score']}/100 | **Середня повнота GPS:** {s['avg_completeness_pct']}%",
        "",
    ]

    if dossier["anomalies"]:
        lines.extend(["## 1. Першочергові перевірки хронологічних аномалій", ""])
        for a in dossier["anomalies"]:
            lines.append(f"- **[{a['severity']}] `{a['code']}`** ({a['entity']}): {a['message']}")
            if a["code"] == "MOTHER_AGE_HIGH":
                lines.append("  - *Дія:* перевірити в метричних книгах та сповідних розписах (ДАВіО Ф.904), чи не зміщений орієнтовний рік народження матері, або чи не було другого шлюбу батька з тезкою.")
        lines.append("")

    lines.extend(["## 2. Пріоритетні «Глухі кути» (Топ за архівним ROI)", ""])
    for t in dossier["targets"]:
        v_str = " / ".join(f"`{v}`" for v in t["spelling_variants"])
        repo = t["archives"][0] if t["archives"] else "—"
        miss = ", ".join(t["missing"][:4])
        lines.extend([
            f"### {t['rank']}. {t['name']} (`{t['xref']}`) — ROI **{t['roi']}**",
            f"- **Вікно пошуку:** {t['search_window']} | **Локація:** {t['place']}",
            f"- **Варіанти написання в метриках:** {v_str}",
            f"- **Повнота GPS:** {t['completeness_pct']}% | **Бракує:** {miss}",
            f"- **Куди звертатися:** {repo}",
            "",
        ])
    return "\n".join(lines)


def render_davio_inquiry_md(dossier: dict[str, Any]) -> str:
    """Render a ready-to-fill state archive genealogical inquiry draft adapted to top Brick-Wall targets."""
    selected_targets = dossier["targets"][:5]
    top_repo = (
        selected_targets[0]["archives"][0]
        if (selected_targets and selected_targets[0].get("archives"))
        else "Державного обласного архіву України / ЦДІАК"
    )
    places_summary = ", ".join(
        dict.fromkeys(t["place"] for t in selected_targets if t.get("place") and t["place"] != "—")
    ) or "[вказати населений пункт і повіт/губернію]"

    lines = [
        "# Проєкт офіційного генеалогічного запиту до державного архіву",
        "",
        f"> **Рекомендований адресат:** {top_repo}  ",
        "> **Від кого:** `[Ваше ПІБ]`  ",
        "> **Контакти:** `[Ваш e-mail / телефон / поштова адреса]`",
        "",
        "## ЗАЯВА (генеалогічний запит)",
        "",
        f"Прошу здійснити пошук та надати архівні довідки (або цифрові копії записів) з метричних книг і сповідних розписів щодо моїх предків, які проживали у локаціях: **{places_summary}**:",
        "",
    ]
    for idx, t in enumerate(selected_targets, 1):
        v_str = "; ".join(t["spelling_variants"])
        lines.append(
            f"{idx}. **{t['name']}** (можливі написання: {v_str}) — період пошуку: **{t['search_window']}**, "
            f"локація: **{t['place']}**, мета: встановлення запису про народження / шлюб та імен батьків."
        )
    lines.extend([
        "",
        "Готовий(а) оплатити пошукові роботи та виготовлення копій згідно з чинним прейскурантом платних послуг архіву.",
        "",
        f"*Дата: {datetime.now().strftime('%d.%m.%Y')}*  ",
        "*Підпис: ___________________*",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build archival action plan & ДАВіО inquiry draft from GEDCOM")
    parser.add_argument("gedcom", nargs="?", type=Path, default=Path("data/family.ged") if Path("data/family.ged").is_file() else Path("sample_data/family.ged"), help="Path to .ged file")
    parser.add_argument("--out-dir", type=Path, default=Path("reports"), help="Output directory")
    parser.add_argument("--top", type=int, default=10, help="Max brick-wall targets")
    args = parser.parse_args(argv)

    dossier = build_dossier_payload(args.gedcom, top_n=args.top)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    la._atomic_write_text(
        args.out_dir / "archival_dossier.json",
        json.dumps(dossier, ensure_ascii=False, indent=2) + "\n",
    )
    la._atomic_write_text(
        args.out_dir / "archival_action_plan.md",
        render_action_plan_md(dossier) + "\n",
    )
    la._atomic_write_text(
        args.out_dir / "archive_request_davio.md",
        render_davio_inquiry_md(dossier) + "\n",
    )
    print(
        f"OK | Dossier built for {dossier['source_file']} | targets={len(dossier['targets'])} "
        f"| anomalies={len(dossier['anomalies'])} -> {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
