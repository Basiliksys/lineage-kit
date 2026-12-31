<p align="center">
  <img src="assets/banner.svg" alt="Lineage Kit v1.0.0" width="900">
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>Українська</strong> · <a href="https://basiliksys.github.io/lineage-kit/"><strong>Інтерактивне Live-демо дерева</strong></a> · <a href="https://basiliksys.github.io/lineage-kit/health.html"><strong>Демо звіту здоровʼя та ROI</strong></a>
</p>

<p align="center">
  <a href="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml"><img src="https://github.com/Basiliksys/lineage-kit/actions/workflows/tests.yml/badge.svg" alt="Tests & Privacy Leak Guard"></a>
  <a href="https://github.com/Basiliksys/lineage-kit/actions/workflows/pages.yml"><img src="https://github.com/Basiliksys/lineage-kit/actions/workflows/pages.yml/badge.svg" alt="Deploy Live Demo"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/core-zero%20dependencies%20(stdlib)-2ea44f" alt="Zero Dependencies">
  <img src="https://img.shields.io/badge/license-MIT-d4b26a" alt="MIT License">
</p>

# Lineage Kit v1.0.0 — Локальна платформа української генеалогії та архівного пошуку

**Lineage Kit** — автономна дослідницька система для ведення родоводу за стандартом **Genealogical Proof Standard (GPS)** та принципом **Zero-Direct-Mutation** (жоден ШІ-агент не змінює канонічний `family.ged` напряму).

Ядро працює на чистій стандартній бібліотеці **Python 3.11+** без платних API та обовʼязкових сторонніх пакетів.

---

## Швидкий старт за 60 секунд

### 1. Клонування та запуск в один клік

**Windows 11 (PowerShell):**
```powershell
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
.\setup.ps1 -OpenTree
```

**macOS / Linux:**
```bash
git clone https://github.com/Basiliksys/lineage-kit.git
cd lineage-kit
./setup.sh
```

Скрипт автоматично:
- створює локальне середовище `.venv` та ставить опціональні пакети (в офлайні без проблем працює на чистій stdlib);
- ініціалізує захищену `.gitignore` папку `data/` із синтетичного демо-набору `sample_data/`;
- активує перехоплювачі Git (`.githooks/pre-commit` і `.githooks/pre-push`);
- будує пошуковий індекс SQLite FTS5 та інтерактивні офлайн HTML-дерева;
- виконує `doctor` та `leak-scan` для перевірки готовності.

### 2. Перегляд згенерованих офлайн-дерев

- `exports/family_tree_private.html` — повний локальний атлас (працює 100% офлайн із `connect-src 'none'`).
- `exports/family_tree_public.html` — публічна версія з автоматичним приховуванням живих осіб в усіх 7 відмінках української мови.

### 3. Початок роботи зі власним родоводом

- **Варіант А — Локальна папка `data/` (захищена `.gitignore` та `.githooks`):** працюйте одразу у створеній `data/`. Вона виключена у `.gitignore`, `.cursorignore`, `.claudeignore` та `.aiexclude`.
- **Варіант Б — Окрема приватна папка поза репозиторієм (рекомендовано):**
  ```bash
  python scripts/init_workspace.py --target-dir ../my-family --root-name "Іван Петрович Коваленко" --place "м. Полтава"
  ```

---

## Як правильно користуватись (робочий процес)

Lineage Kit використовує **двоетапний буфер без втрат**, щоб неперевірені OCR-витяги, знахідки з мережі або припущення ШІ ніколи не зіпсували основне дерево:

```mermaid
flowchart LR
  A["Архівне джерело / скан"] --> B["Фіксація цитати (evidence.jsonl)"]
  B --> C["Кандидат (candidates.json)"]
  C --> D["Verification Gate (gate --all)"]
  D --> E["Підтвердження та перенос (family.ged)"]
  E --> F["Checkpoint та офлайн HTML-дерево"]
```

### Корисні правила

| Робити | Не робити |
| --- | --- |
| Завжди запускати `python lineage.py checkpoint` після змін у `data/family.ged` | Редагувати `data/family.ged` вручну без `validate` або `checkpoint` |
| Використовувати `--redact-living` при підключенні хмарних LLM через MCP | Передавати дані живих родичів у хмарні API без редакції |
| Зберігати скани у `scans/`, а робоче дерево — у `data/` | Робити `git add -f` для приватних папок, `.env` чи сирих GEDCOM-файлів |
| Вказувати архів, фонд, опис, справу та аркуш (`ф., оп., спр., арк.`) | Переносити неперевірені підказки ШІ напряму в `family.ged` |
| Запускати `python lineage.py leak-scan --mode all` перед публікацією | Публікувати `exports/family_tree_private.html` (для публікації є `family_tree_public.html`) |

---

## Налаштування ШІ-агента та MCP (Claude Desktop / Cursor / OpenCode)

Згенеруйте готову конфігурацію з увімкненим захистом живих осіб:

```bash
python scripts/bootstrap_lineage.py mcp-config --redact-living
```

Локальний MCP-сервер (`scripts/lineage_mcp.py`) працює у режимі лише для читання, блокує вихід за межі дозволеної папки й обмежує розмір відповіді до 8.8 KB.

---

## 5 рівнів технічного захисту від витоку персональних даних

| Рівень | Механізм | Від чого захищає |
| --- | --- | --- |
| **1. Ізоляція робочих папок** | `.gitignore`, `.cursorignore`, `.claudeignore`, `.aiexclude` | Виключає `/data/`, `/exports/`, `/reports/`, `/scans/`, `/backups/`, `.env` та `lineage.config.json` з Git та індексації IDE |
| **2. Git Hook Leak Guard** | `.githooks/` + `scripts/leak_guard.py` (вмикається на `init`) | Блокує навіть `git add -f` приватних папок, GEDCOM-записів, сканів, ключів API, статичних топіків `ntfy.sh`, локальних шляхів і e-mail |
| **3. Fail-Closed редакція ≥ 105 років** | Очищення всіх 7 відмінків української мови | Приховує кожну особу без тегу `DEAT` і без підтвердженого року народження старшого за 105 років; зупиняє експорт при будь-якому залишку |
| **4. Блокування ексфільтрації (CSP)** | `default-src 'none'; connect-src 'none'; form-action 'none'` | Фізично забороняє згенерованим HTML-деревам робити зовнішні мережеві запити |
| **5. Безпечний MCP-сервер** | Read-only + `--redact-living` (`LINEAGE_MCP_REDACT_LIVING=1`) | Вирізає дані живих родичів і блокує читання секретних файлів перед передачею у хмарні LLM |

---

## Основні команди (`python lineage.py`)

### Ініціалізація та перевірка здоровʼя
| Команда | Призначення |
| --- | --- |
| `python lineage.py init` | Ініціалізація `data/` із `sample_data/`, встановлення `.githooks` та індексу SQLite FTS5 |
| `python lineage.py doctor` | Перевірка GEDCOM 5.5.1/7.0, JSON/JSONL, `opencode.json`, MCP та приватності експортів |
| `python lineage.py leak-scan --mode all` | Повний аудит робочого дерева, історії Git та публічних експортів на витоки |

### Дослідження та Verification Gate
| Команда | Призначення |
| --- | --- |
| `python lineage.py brief --lead L001` | Компактний Sprint Brief для економної роботи ШІ-агента |
| `python lineage.py search "Миргород"` | Пошук у подвійному індексі SQLite FTS5 + Daitch-Mokotoff |
| `python lineage.py gate --all` | Детермінований Verification Gate (хронологія, біологія, тезки, незалежність джерел) |
| `python lineage.py dossier` | Формування архівного плану дій та чернетки запиту до державного архіву |

### Візуалізація та експорт
| Команда | Призначення |
| --- | --- |
| `python lineage.py tree` | Генерація офлайн HTML-дерев (`exports/family_tree_private.html` та публічного `exports/family_tree_public.html`) |
| `python lineage.py analyze` | Аналіз здоровʼя графа, спорідненості та пріоритетів архівного пошуку (Brick-Wall ROI) |
| `python lineage.py export-nlm` | Експорт очищеного від живих осіб пакета для Google NotebookLM (`exports/notebooklm/`) |
| `python lineage.py checkpoint` | Повний цикл валідації, експорту GEDCOM 7.0.18, редакції та оновлення HTML-дерев |

### Якість та тестування
| Команда | Призначення |
| --- | --- |
| `python lineage.py quality` | Статичний AST/безпековий аудит коду, скілів і CLI-прапорців у документації |
| `python lineage.py test` | Запуск повного набору автоматичних тестів |
| `python lineage.py manifest verify --strict-extra` | Перевірка файлів за канонічним SHA-256 `RELEASE_MANIFEST.json` |

---

## Тестування

```bash
python lineage.py doctor
python lineage.py quality
python lineage.py leak-scan --mode working-tree
python -m unittest discover -s tests -v
python lineage.py test
```

## Ліцензія та атрибуція

Поширюється за ліцензією [MIT](LICENSE). Відомості про сторонні MIT-компоненти наведено у [NOTICE.md](NOTICE.md). Демонстраційний набір у `sample_data/` є повністю вигаданим і не містить жодних реальних персональних даних.
