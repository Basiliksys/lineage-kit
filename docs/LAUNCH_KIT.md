# Lineage Kit v1.0.0 — Launch & Promotion Playbook

Готовий пакет матеріалів для запуску, індексації в каталогах MCP/OSINT та просування [Basiliksys/lineage-kit](https://github.com/Basiliksys/lineage-kit).

## 1. Налаштування вітрини GitHub (перші 3 хвилини після `git push`)

1. **Увімкніть GitHub Pages (Live Demo):**
   * Відкрийте `Settings → Pages → Build and deployment → Source` і оберіть **GitHub Actions**.
   * Workflow `.github/workflows/pages.yml` автоматично опублікує інтерактивне демо-дерево за адресою `https://basiliksys.github.io/lineage-kit/` та дашборд здоровʼя родоводу за адресою `https://basiliksys.github.io/lineage-kit/health.html`.
2. **Оновіть блок `About` (шестерня праворуч угорі на головній сторінці репо):**
   * **Description:**
     `Privacy-first Ukrainian & Eastern European archival genealogy engine: GEDCOM 5.5.1/7.0, GPS Verification Gate, offline HTML/SVG tree, local MCP server & 5-layer leak guard.`
   * **Website:** `https://basiliksys.github.io/lineage-kit/`
   * **Topics (вставте всі 14 тегів):**
     `genealogy`, `gedcom`, `gedcom7`, `mcp`, `mcp-server`, `ukraine`, `archival-research`, `family-tree`, `privacy-first`, `local-first`, `sqlite-fts5`, `osint`, `python`, `digital-humanities`
3. **Створіть офіційний GitHub Release `v1.0.0`:**
   * Відкрийте `Releases → Draft a new release`, оберіть тег `v1.0.0`, заголовок `Lineage Kit v1.0.0 — Commercial Engine & 5-Layer Privacy Guard` і прикріпіть `lineage-kit-v1.0.0.zip`.

## 2. Публікація на PyPI та в Official MCP Registry (`registry.modelcontextprotocol.io`)

Файл `server.json` (за офіційною схемою `2025-12-11`) та маркер підтвердження власності `<!-- mcp-name: io.github.Basiliksys/lineage-kit -->` у `README.md` вже вбудовані в репозиторій.

```bash
python -m pip install --upgrade build twine
python -m build
python -m twine upload dist/*

# Після появи пакета lineage-kit на PyPI:
mcp-publisher validate
mcp-publisher login github
mcp-publisher publish
```

Після реєстрації в `registry.modelcontextprotocol.io` сервер автоматично підтягується дочірніми маркетплейсами для Claude, Cursor, Windsurf та VS Code.

## 3. Готові рядки для Pull Request у профільні Awesome-каталоги

* **Для `punkpeye/awesome-mcp-servers` (секція *Knowledge & Memory* або *Research & Data*):**
  ```markdown
  - [Basiliksys/lineage-kit](https://github.com/Basiliksys/lineage-kit) 🐍 🏠 🍎 🪟 🐧 - Privacy-first genealogy & archival research MCP server with GEDCOM 5.5.1/7.0 validation, Slavic pre-1918 FTS5 + Daitch-Mokotoff phonetic search, Julian/Gregorian calendar math, and 105-year living-relative redaction.
  ```
* **Для `TensorBlock/awesome-mcp-servers`:**
  ```markdown
  - [Lineage Kit](https://github.com/Basiliksys/lineage-kit) - Local-first stdio MCP server (`uvx --from lineage-kit lineage-mcp`) for GEDCOM 5.5.1/7.0 genealogy graphs, Cyrillic archival search, Brick-Wall ROI scoring, and fail-closed PII redaction.
  ```
* **Для `Panda-Lewandowski/awesome-genealogy` (секція *Specialized Tools and Resources*):**
  ```markdown
  - [Lineage Kit](https://github.com/Basiliksys/lineage-kit) — Open-source (MIT) local-first Ukrainian & Eastern European archival genealogy toolkit: GEDCOM 5.5.1/7.0 engine, Julian/Gregorian date converter, Cyrillic Daitch-Mokotoff phonetic search, offline interactive HTML/SVG family tree, and AI MCP server.
  ```
* **Для `Vaporjawn/awesome-genealogy-dev`:**
  ```markdown
  - [lineage-kit](https://github.com/Basiliksys/lineage-kit) - Zero-dependency Python 3.11+ GEDCOM 5.5.1 & 7.0.18 parser/validator, Fellegi-Sunter Slavic record linkage, JDN leap-century calendar converter, zero-CDN HTML/SVG tree generator, and local MCP server.
  ```

## 4. Готові тексти анонсів для DOU.ua

### Варіант А — Короткий пост у «Топік для pet-проєктів» на DOU

**Заголовок / початок коментаря:**
> **Lineage Kit v1.0.0 — open-source (MIT) локальна платформа та MCP-сервер для української архівної генеалогії без хмар і витоку даних**
>
> Привіт! Виклав у відкритий доступ інструмент, який виріс із реальних пошуків у метричних книгах та сповідних розписах українських архівів (ЦДІАК, ДАВіО, ДАПО, ДАХмО, ЦДІАЛ):
> 🔗 **GitHub:** https://github.com/Basiliksys/lineage-kit
> 🌐 **Живе демо дерева в браузері:** https://basiliksys.github.io/lineage-kit/
>
> **Чому зробив своє:** комерційні хмари вимагають підписки й завантаження всього родоводу на сторонні сервери, а звичайні LLM при прямому редагуванні GEDCOM-файлів легко ламають посилання або плутають сільських тезок.
>
> **Що всередині (ядро — чистий Python 3.11+ stdlib, 0 обовʼязкових залежностей):**
> - **Zero-Direct-Mutation конвеєр за стандартом GPS:** первинні цитати (`evidence.jsonl`) → гіпотези (`candidates.json`) → детермінований Verification Gate (вік батьків, слоти, анти-регресія відхилених тезок, перевірка незалежності джерел) → атомарний `promote --confirm` із авто-відкатом.
> - **Точна календарна та словʼянська математика:** перерахунок старого/нового стилю через Julian Day Number (коректно бере 29 лютого 1700, 1800 і 1900 рр., на яких падає стандартний `datetime`), GEDCOM 5.5.1 + експорт у GEDCOM 7.0.18, пошук SQLite FTS5 + кириличний Daitch-Mokotoff по дореформеній орфографії (`ѣ`, `ѳ`, `і`).
> - **100% офлайн HTML/SVG атлас роду (`connect-src 'none'`):** класичне дерево, віялова діаграма 210° з експортом у SVG/PNG, таймлайн історичних епох, калькулятор українських ступенів спорідненості (LCA), оцінка «глухих кутів» (Brick-Wall ROI), друк карток досьє A4 та автогенерація офіційної заяви до обласного архіву.
> - **5-рівневий захист приватності:** автоматичне вичищення живих родичів (поріг ≥ 105 років) у всіх **7 відмінках української мови** з дерева, нотаток і пакета для Google NotebookLM + Git-хуки, які фізично не дадуть випадково запушити своє дерево чи скани в GitHub.
>
> Буду радий фідбеку, зіркам і PR від тих, хто досліджує власний родовід або будує локальні MCP-інструменти!

### Варіант Б — Структура технічної статті для Стрічки / Блогів DOU

* **Робоча назва:** *«Zero-Direct-Mutation AI для української генеалогії: як ми навчили агентів працювати з метричними книгами, GEDCOM 7.0 і не зливати живих родичів»*
* **План розділів (4 блоки, ~1800 слів):**
  1. *Чому LLM галюцинують на метричних книгах:* пастка сільських тезок, старий/новий стиль до лютого 1918 року (перехід УНР) та проблема двох копій одного джерела.
  2. *Архітектура Zero-Direct-Mutation та мінімалістичний MCP:* чому 8 read-only інструментів з лімітом 8.8 КБ кращі за 50-інструментні сервери й економлять ~90% контексту.
  3. *Інженерні деталі під капотом:* JDN-алгоритм Флігеля — Ван Фландерна для 1700/1800/1900 років, кириличний Daitch-Mokotoff для `ѣ`/`ѳ` та Fellegi-Sunter лінкування з анти-пасткою одноіменних сіл різних повітів.
  4. *Приватність за замовчуванням:* морфологічна редакція живих осіб у 7 відмінках для публічних дерев і NotebookLM, `Content-Security-Policy: connect-src 'none'` та Git pre-commit leak-guard.

## 5. Готовий пост для українських генеалогічних спільнот (UaRoots, «Рідні», Facebook / Telegram)

> **Безкоштовний офлайн-інструмент для ведення українського родоводу та архівного пошуку — Lineage Kit v1.0**
>
> Вітаю спільноту! Поділюся відкритим (безкоштовним) інструментом **Lineage Kit**, який створив спеціально під реалії українського архівного пошуку (метричні книги, сповідні розписи, ревізькі казки ЦДІАК та обласних архівів):
>
> 🌐 **Подивитися приклад інтерактивного дерева прямо в браузері:** https://basiliksys.github.io/lineage-kit/
> 💻 **Завантажити програму (Windows / macOS / Linux):** https://github.com/Basiliksys/lineage-kit
>
> **Чим корисно практику-родовіднику:**
> 1. **Повна приватність на Вашому ПК:** Ваше дерево (`GEDCOM 5.5.1` та сучасний `GEDCOM 7.0`) і скани зберігаються тільки локально — без платних підписок і без передачі сімейних даних на сторонні сайти. На Windows 11 запускається одним кліком через `setup.ps1 -OpenTree`.
> 2. **Не змішує факти з припущеннями:** знахідки й гіпотези тримаються в окремому списку кандидатів, сама програма перевіряє хронологію (вік матері/батька, дати життя, раніше відхилених односельців-тезок) і додає особу в дерево лише після підтвердження.
> 3. **Старий і новий стиль дат без помилок:** точний перерахунок дат Юліанського календаря до 1918 року (навіть для високосних у старому стилі 1700, 1800, 1900 років) і пошук прізвищ з урахуванням дореформеного правопису (`ѣ`, `ѳ`, `-овъ/-ева`) у таблицях CSV/Excel.
> 4. **Інтерактивний HTML-атлас одним файлом:** дерево, віялова діаграма на 210° для друку, шкала історичних епох, визначення «хто кому ким доводиться» українською мовою, картка персони для друку на A4 та автоматична чернетка офіційного запиту до державного архіву за Вашими «глухими кутами».
> 5. **Безпечне поширення для родичів і Google NotebookLM:** програма автоматично формує публічну версію дерева без живих родичів (вирізає імена живих навіть зі згадок у примітках у непрямих відмінках — *«зі слів Івана Петровича...»*).
>
> Користуйтеся на здоровʼя — буду вдячний за відгуки й побажання від колег-дослідників!

## 6. Готові англомовні пости для Hacker News та Reddit

### Hacker News (`Show HN`)

* **Title:** `Show HN: Lineage Kit – Local-first genealogy engine, GEDCOM 5.5.1/7.0 & MCP server (Python stdlib)`
* **URL:** `https://github.com/Basiliksys/lineage-kit`
* **First Comment:**
  > Author here. While researching Eastern European parish books and confessional rosters, I kept running into two problems: cloud genealogy platforms lock away raw data behind subscriptions, while letting LLM agents edit a canonical `.ged` file directly inevitably corrupts cross-references or merges same-village namesakes.
  >
  > Lineage Kit (`v1.0.0`, MIT, Python 3.11+ standard library core with zero required third-party dependencies) enforces a strict **Zero-Direct-Mutation** pipeline:
  > - Raw quotes with `independence_group` tags go into `evidence.jsonl`, hypotheses go into `candidates.json`, and a deterministic Verification Gate checks biological bounds, slot conflicts, rejected namesakes, and Fliegel–Van Flandern JDN Julian-to-Gregorian calendar shifts (including 1700/1800/1900 Julian leap days where Python's `datetime` fails) before atomic promotion with rollback.
  > - Generates a single-file zero-CDN offline HTML/SVG family atlas (`Content-Security-Policy: default-src 'none'; connect-src 'none'`) with Tree, 210° Fan Chart, Era Timeline, LCA kinship calculator, and Brick-Wall archival ROI scoring (live synthetic demo: https://basiliksys.github.io/lineage-kit/).
  > - Includes a compact 8-tool read-only stdio MCP server (`8.8 KB` inline payload cap, dual SQLite FTS5 + Cyrillic Daitch-Mokotoff phonetic index, and `--redact-living` scrubbing living relatives across all 7 Ukrainian grammatical cases before responses reach cloud LLMs), plus `.githooks` leak-guards so users who clone the repo can never accidentally `git push` their real family tree.
  >
  > Happy to answer questions on GEDCOM 7.0 migration, Slavic record linkage, or keeping local MCP schemas token-lean.

### Reddit — `r/mcp` & `r/LocalLLaMA`

* **Title:** `Built a zero-dependency Python MCP server + local-first genealogy engine with a 5-layer PII leak guard (GEDCOM 5.5.1/7.0, SQLite FTS5 + Cyrillic Soundex, 8.8 KB inline cap)`
* **Body:**
  > Repo: https://github.com/Basiliksys/lineage-kit | Live static output demo: https://basiliksys.github.io/lineage-kit/
  >
  > I wanted AI agents (Claude, Cursor, OpenCode, local Ollama VLMs) to help analyze 18th–20th century archival registers without hallucinating links, blowing up token budgets, or leaking living relatives' PII to the cloud.
  >
  > Key architectural choices that worked well:
  > 1. **8 compact read-only MCP tools instead of 50+ CRUD tools** (`MAX_INLINE_BYTES = 8800` with opaque cursor pagination + Windows 11 binary LF stdio framing) cut schema + response token overhead by ~10x.
  > 2. **Zero-Direct-Mutation staging (`evidence.jsonl` -> `candidates.json` -> deterministic Verification Gate -> atomic `promote --confirm` with rollback):** LLMs can propose candidates backed by verbatim quotes, never mutate `family.ged` directly.
  > 3. **Local `--redact-living` mode (105-year fail-closed cutoff):** scrubs living individuals and their inflected Slavic oblique-case mentions from notes/evidence *before* JSON-RPC payloads leave the MCP server, paired with pre-commit/pre-push Git leak-guards.

### Reddit — `r/Genealogy`

* **Title:** `Free & Open-Source (MIT) Offline Genealogy Toolkit: GEDCOM 5.5.1/7.0 validator, interactive HTML/SVG tree & fan chart, Old/New Style Julian converter, and Slavic archival search`
* **Body:**
  > Hi r/Genealogy! I just released **Lineage Kit v1.0.0**, a free, privacy-first offline genealogy toolkit built especially for Eastern European / Ukrainian / ex-USSR archival research (though it works with any standard UTF-8 GEDCOM 5.5.1 or 7.0 file):
  >
  > - **Interactive Live Demo (100% synthetic fictional family):** https://basiliksys.github.io/lineage-kit/
  > - **Source & 1-click Windows/macOS/Linux setup:** https://github.com/Basiliksys/lineage-kit
  >
  > Highlights:
  > - **100% Offline Single-File HTML Atlas:** Generates both a private interactive edition and a public living-redacted edition (Tree, 210° Fan Chart with SVG export, Historical Era Timeline, lowest-common-ancestor kinship finder, A4 printable person dossier cards, and Brick-Wall ROI prioritization) with strict browser CSP blocking all network connections.
  > - **Evidence-First Staging (GPS):** Keeps single-source leads and hypotheses in a separate review queue instead of polluting your main GEDCOM file, checking biological age bounds and Julian-to-Gregorian calendar shifts (including 1700/1800/1900 Old Style leap days).
  > - **Offline CSV/XLSX Parish Index Search & NotebookLM Export:** Searches local spreadsheets with pre-1918 Cyrillic spelling variants and exports a living-redacted bundle ready for Google NotebookLM.
