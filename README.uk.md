<p align="center">
  <img src="assets/banner.svg" alt="Lineage Kit Banner" width="100%" />
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.uk.md">Українська</a>
</p>

<p align="center">
  <a href="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml"><img src="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-2D5363" alt="Platform" />
  <img src="https://img.shields.io/badge/Format-GEDCOM%205.5.1-5C4923" alt="GEDCOM 5.5.1" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-193628" alt="MIT License" /></a>
</p>

**Lineage Kit** — готовий відкритий стартовий набір для архівної генеалогії з AI-агентами (Antigravity, OpenCode, Claude Code, Codex). Дозволяє за кілька хвилин розгорнути локальне робоче середовище з доказовою базою, перевіркою фактів і красивим офлайн-деревом — **без платних API**.

## Основні можливості

1. **Канонічний рушій GEDCOM 5.5.1 (`scripts/gedcom_tools.py`)** — валідація UTF-8 файлів, перерахунок дореволюційних дат (`ст. ст. → н. ст.`) та автоматична редакція живих родичів у `exports/family_public.ged`.
2. **Двоетапний захищений staging (`scripts/research_engine.py`)** — жодна неперевірена знахідка не потрапляє одразу в дерево. Спершу цитати фіксуються в `data/evidence.jsonl` (`independence_group`), кандидати проходять `Verification Gate` (`gate --all`) і додаються в `data/family.ged` лише командою `promote <C####> --confirm`.
3. **Інтерактивне офлайн HTML-дерево (`scripts/build_tree.py`)** — генерує автономні приватну та публічну (з прихованими живими) HTML-версії з режимами **Дерево, Віяло, Епохи, Зв'язки, Фокус, Список** та згрупованою за родами вкладкою **Кандидати**.
4. **Локальний MCP-сервер і пошук** — stdio MCP (`lineage_mcp.py`), SQLite FTS5 (`lineage_fts_index.py`), нечіткий слов'янський матчинг (`slavic_linkage.py`) та аналіз графа (`lineage_analyzer.py`).
5. **Інструменти для архівних сканів** — завантаження з Wikimedia Commons (`wikimedia_fetch.py`), GUI для PDF → JPG (`pdf_to_images_gui.py`), передобробка (`preprocess_scan.py`), SHA-256 хешування (`hash_artifact.py`), контакт-стрічки (`scan_montage.py`) та пошук по CSV/XLSX (`table_index.py`).
6. **Архівні довідники (`references/`)** — перевірені MIT-гайди по UaRoots, регіональних архівах, метричних книгах, ПСВ, доказах, приватності та перевірці результатів пошуку.

## Архітектура

```mermaid
flowchart LR
  S["Архівні скани і таблиці"] --> T["Офлайн-утиліти (hash, montage, table_index)"]
  T --> E["Журнал доказів (data/evidence.jsonl)"]
  E --> C["Черга кандидатів (data/candidates.json)"]
  C --> G["Verification Gate (gate --all)"]
  G --> P["Промоут зв'язку (promote --confirm)"]
  P --> F["Канонічне дерево (data/family.ged)"]
  F --> H["Офлайн HTML-дерево (private + public)"]
```

## Швидкий старт

### 1. Клонування і запуск в один клік

**Windows (PowerShell):**
```powershell
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
.\setup.ps1 -OpenTree
```

**macOS / Linux:**
```bash
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
chmod +x setup.sh && ./setup.sh
```

Скрипт створює `.venv`, встановлює опційні бібліотеки з `requirements.txt`, перевіряє синтетичне демо-дерево та генерує `exports/family_tree_private.html` і `exports/family_tree_public.html`.

### 2. Створення власного приватного проєкту

Тримайте особисті дані **поза межами** репозиторію `lineage-kit`:

```powershell
.\.venv\Scripts\python.exe scripts/init_workspace.py --target-dir ..\my-family --root-name "Ім'я По-батькові Прізвище" --place "с. Назва, область"
```

## Основні команди

| Команда | Призначення |
|---|---|
| `python scripts/gedcom_tools.py validate data/family.ged` | Валідація структури GEDCOM 5.5.1 |
| `python scripts/gedcom_tools.py date 1898-04-05 --to-gregorian` | Перерахунок дати `ст. ст. → н. ст.` |
| `python scripts/gedcom_tools.py redact data/family.ged exports/family_public.ged` | Експорт публічної версії без живих осіб |
| `python scripts/research_engine.py brief --lead L001` | Компактний бриф для AI-агента |
| `python scripts/research_engine.py add-evidence ...` | Додати первинну цитату в `data/evidence.jsonl` |
| `python scripts/research_engine.py stage ...` | Додати кандидата в `data/candidates.json` |
| `python scripts/research_engine.py gate --all` | Перевірити хронологію, омоніми та незалежність |
| `python scripts/research_engine.py promote C0001 --confirm` | Перенести підтверджений зв'язок у `data/family.ged` |
| `python scripts/research_engine.py checkpoint` | Валідація, синхронізація журналу і перезбірка HTML |
| `python scripts/hash_artifact.py scans/file.jpg` | Обчислити SHA-256 хеш архівного скану |

## Тестування

```bash
python -m unittest discover -s tests -v
```

## Подяки

Скрипти `hash_artifact.py`, `scan_montage.py`, `table_index.py` та 7 архівних довідників у `references/` запозичено за ліцензією MIT з репозиторію [DenisSergeevitch/ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research) (Copyright (c) 2026 Denis Shiryaev). Повний текст атрибуції — у [NOTICE.md](NOTICE.md).

## Ліцензія

Поширюється за ліцензією [MIT](LICENSE).
