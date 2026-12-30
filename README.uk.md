<p align="center">
  <img src="assets/banner.svg" alt="Lineage Kit v1.0.0" width="900">
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>Українська</strong> · <a href="https://basiliksys.github.io/lineage-kit/"><strong>Інтерактивне Live-демо дерева</strong></a> · <a href="https://basiliksys.github.io/lineage-kit/health.html"><strong>Демо звіту здоровʼя та ROI</strong></a>
</p>

# Lineage Kit v1.0.0 — Локальна платформа української генеалогії та архівного пошуку

**Lineage Kit** — автономна дослідницька система рівня комерційного продукту для ведення родоводу за стандартом **Genealogical Proof Standard (GPS)** та принципом **Zero-Direct-Mutation** (жоден ШІ-агент не змінює канонічний `family.ged` напряму).

Ядро працює на чистій стандартній бібліотеці **Python 3.11+** без платних API та обовʼязкових сторонніх пакетів.

## 5 рівнів технічного захисту від витоку персональних даних

Система спроєктована так, щоб будь-який користувач міг безпечно клонувати репозиторій без ризику випадково опублікувати власне дерево, живих родичів, скани документів або ключі API:

1. **Повна ізоляція робочих папок у Git та IDE:** каталоги `/data/`, `/exports/`, `/reports/`, `/scans/`, `/backups/`, `.env` та `lineage.config.json` жорстко виключені у `.gitignore`, `.cursorignore`, `.claudeignore` та `.aiexclude`. У Git зберігається лише 100% вигаданий демо-набір у `sample_data/` (`SYNTHETIC_DEMO_DATASET`).
2. **Автоматичні перехоплювачі Git (`.githooks/pre-commit` і `.githooks/pre-push`):** активуються автоматично під час `python lineage.py init` (`setup.ps1` / `setup.sh`) і блокують коміт або пуш навіть після `git add -f`, якщо виявляють приватні папки, GEDCOM-записи, архівні PDF/зображення, токени API, статичні топіки `ntfy.sh`, локальні шляхи користувача чи особисті e-mail адреси.
3. **Fail-Closed редакція живих осіб (поріг ≥ 105 років + усі 7 відмінків української мови):** під час побудови публічного дерева (`exports/family_tree_public.html`), публічного GEDCOM (`exports/family_public.ged`), бандла NotebookLM (`exports/notebooklm/`) та звітів (`reports/lineage_health_report.*`) усі особи без тегу `DEAT` і без підтвердженої дати народження старшої за 105 років приховуються разом із формами непрямих відмінків, по батькові та зменшувальними іменами в текстах `NOTE` і логах.
4. **Блокування мережевої ексфільтрації в браузері (CSP Lock):** згенеровані HTML-дерева містять суворий заголовок `Content-Security-Policy: default-src 'none'; connect-src 'none'; form-action 'none'`, який фізично забороняє браузеру виконувати будь-які зовнішні мережеві запити.
5. **Read-Only MCP-сервер із режимом `--redact-living` (`scripts/lineage_mcp.py`):** захист від виходу за межі каталогу (`safe_resolve_under`), блокування читання `.env` / `lineage.config.json` та прапорець `--redact-living` (`LINEAGE_MCP_REDACT_LIVING=1`), який вирізає дані живих родичів перед передачею відповідей у хмарні LLM.

## Швидкий старт

### Варіант А — Робота в локальній папці `data/` (захищеній `.gitignore` та `.githooks`)

- **Windows 11 (PowerShell):**
  ```powershell
  git clone https://github.com/Basiliksys/lineage-kit.git
  cd lineage-kit
  .\setup.ps1 -OpenTree
  ```
- **macOS / Linux:**
  ```bash
  git clone https://github.com/Basiliksys/lineage-kit.git
  cd lineage-kit
  ./setup.sh
  ```

### Варіант Б — Окрема приватна папка поза репозиторієм

```bash
python scripts/init_workspace.py --target-dir ../my-family --root-name "Іван Петрович Коваленко" --place "м. Полтава"
```

## Основні команди (`python lineage.py`)

- `python lineage.py init` — Ініціалізація `data/` із `sample_data/`, встановлення `.githooks` та індексу SQLite FTS5
- `python lineage.py doctor` — Перевірка цілісності GEDCOM 5.5.1/7.0, JSON/JSONL, конфігурації MCP та приватності експортів
- `python lineage.py leak-scan --mode all` — Повний аудит робочого дерева, історії Git та публічних експортів на відсутність витоків
- `python lineage.py tree` — Генерація інтерактивних офлайн-дерев (`exports/family_tree_private.html` та публічного `exports/family_tree_public.html`)
- `python lineage.py analyze` — Аналіз здоровʼя графа, спорідненості (LCA) та пріоритетів архівного пошуку (Brick-Wall ROI)
- `python lineage.py dossier` — Формування архівного плану дій та чернетки офіційного запиту до державного архіву
- `python lineage.py export-nlm` — Експорт очищеного від живих осіб пакета для Google NotebookLM (`exports/notebooklm/`)
- `python lineage.py gate --all` — Детермінований Verification Gate (хронологія, біологія, тезки, незалежність джерел)
- `python lineage.py checkpoint` — Повний цикл валідації, експорту GEDCOM 7.0.18, редакції та оновлення HTML-дерев
- `python lineage.py quality` — Статичний AST/безпековий аудит коду, скілів і CLI-прапорців у документації
- `python lineage.py test` — Запуск повного набору автоматичних тестів

## Ліцензія та атрибуція

Поширюється за ліцензією [MIT](LICENSE). Відомості про сторонні MIT-компоненти наведено у [NOTICE.md](NOTICE.md). Демонстраційний набір у `sample_data/` є повністю вигаданим і не містить жодних реальних персональних даних.
