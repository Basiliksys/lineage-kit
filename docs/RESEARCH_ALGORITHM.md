# Research Algorithm & Token Hygiene (`docs/RESEARCH_ALGORITHM.md`)

Єдиний стандарт дослідження родоводу для **Antigravity (OmniRoute)** та **OpenCode (GedcomMCP)**.
Мета: **економія 70–85% токенів без lossy-компресії** та **нуль помилкових злиттів у `data/family.ged`**.

## 1. Двоконтурна схема зберігання (Lossless Staging)

Жодна знахідка з веб-пошуку, індексів чи OCR не пишеться напряму в `data/family.ged`:

1. **`data/evidence.jsonl`** (append-only) — повні первинні цитати, архівні шифри (`ф., оп., спр., арк.`), `independence_group`, GPS-класифікація (`source_form`, `info_quality`, `utility`) та пари дат `ст. ст.` / `н. ст.`.
2. **`data/candidates.json`** — staging-кандидати (`new_person`, `update_person`, `link_family`) із детермінованим статусом (`hypothesis` / `single-source` / `corroborated` / `contradicted` / `promoted`) і реєстром відкинутих омонімів `rejected_matches`.
3. **`data/family.ged`** — канонічне дерево; оновлення лише через `scripts/research_engine.py promote <C####> --confirm` (після проходження `Verification Gate` та підтвердження користувача).

> **Компресія промптів у OmniRoute:** тримати вимкненою (`strategy: off`), щоб дореволюційна орфографія (`ѣ`, `і`, `ъ`), прізвища й архівні шифри ніколи не спотворювались.

## 2. 3-рівневий каскад моделей (OmniRoute)

| Рівень | Інструмент / комбо | Призначення |
|---|---|---|
| **Tier 0 (0 токенів)** | `scripts/research_engine.py`, `scripts/gedcom_tools.py`, `scripts/build_tree.py` | Збірка `Sprint Brief`, фільтрація HTML (`filter-html`), конвертація дат `ст. ст./н. ст.`, `Verification Gate`, підрахунок `independence_group`, перебудова HTML-дерева. |
| **Tier 1 (швидко/безкоштовно)** | OmniRoute `free-fast` або `free-local` (Ollama) | Перетворення відфільтрованих фрагментів каталогів у структурований JSON, генерація правописних варіантів запитів. |
| **Tier 2 (сильний reasoning)** | OmniRoute `free-reasoning` або головна модель | Розмежування омонімів, аналіз конфліктів між джерелами, GPS proof argument, фінальна перевірка перед `promote`. |
| **Tier Vision (Triage)** | OmniRoute `free-vision` (`scripts/omniroute_vision_triage.py`) | Масовий первинний пошук прізвищ по сканах у `scans/`. |
| **Tier Vision (Verify)** | Gemini Developer API (`scripts/gemini_vision_verify.py`, default `gemini-4-neon --thinking-level low`) | Stateless high-res верифікація хітів і `[UNTRUSTED]` сторінок (`1 скан = 1 запит`, `~$0.03/скан`, бюджет **`$10.00/міс ± $0.30`**, авто-стоп на `$10.30`). |

## 3. Обмежений цикл спринту (Bounded Sprint Loop)

1. **Старт (без читання всього дерева):**
   ```powershell
   .\.venv\Scripts\python.exe scripts/research_engine.py brief --lead L001
   ```
   Видає ≤ 4 500 символів (~1 000 токенів): локальний підграф ±2 кроки, релевантні рядки з `gazetteer_and_variants.md`, відкриті кандидати, вже перевірені `checked_scopes` і `rejected_matches`.
2. **Збір і поза-LLM фільтрація:**
   Сирий HTML каталогів пропускати через `filter-html` (або `context-mode`) **перед** передачею в модель:
   ```powershell
   .\.venv\Scripts\python.exe scripts/research_engine.py filter-html page.html --keywords "Коваленко,Миргород,Данило"
   ```
3. **Stateless high-res верифікація сканів (замість відкриття `.jpg` у чаті Antigravity):**
   Для всіх хітів і `[UNTRUSTED]` сторінок із `scans/HANDOFF.md` або `triage.json` спочатку запускай:
   ```powershell
   .\.venv\Scripts\python.exe scripts/gemini_vision_verify.py --from-triage "<DIR>/triage.json" --targets "<SURNAMES>" --model gemini-4-neon --thinking-level low --out-json "<DIR>/verified.json" --out-md "<DIR>/verified.md"
   ```
   Ліміт бюджету API: **`$10.00/міс`** (допустиме коливання **`±$0.30`**, авто-стоп на **`$10.30`** у `data/gemini_spend_ledger.jsonl`). Після досягнення ліміту (код виходу `2`) подальшу перевірку сканів напряму бере на себе Antigravity до наступного місяця.
   Antigravity читає **лише** `<DIR>/verified.md` (або `<DIR>/verified.json`), проводить GPS/хронологічний аудит і виконує `add-evidence` / `stage` / `gate`. Відкривати оригінальний `.jpg` напряму в чаті Antigravity дозволено для підтверджених хітів, записів із `confidence == "low"` або конфлікту джерел.
   - **OmniRoute Busy Fallback → Antigravity Direct Triage (код виходу `3`):** якщо OmniRoute/Ollama зайнятий або відповідає повільно (`--busy-timeout 45 --busy-max-slow 2`, HTTP `429`/`502`/`503`/`504` чи таймаут), `scripts/omniroute_vision_triage.py` зберігає прогрес у `triage.json`/`headers.json` із `handoff_to_antigravity: true` та списком `remaining_pages` і завершується з кодом `3`. Antigravity одразу перехоплює тріаж `remaining_pages`: до 5 сторінок — через `read_file` (`low`/`medium`, хіти у `high`), понад 5 сторінок (або сесія `>150k` токенів) — пачками по 5–10 сторінок через read-only сабагент із текстовим JSON-виводом і фінальною `high`-перевіркою хітів, записуючи `model_used: "antigravity-direct"`.
4. **Фіксація доказів і staging:**
   ```powershell
   .\.venv\Scripts\python.exe scripts/research_engine.py add-evidence --repo "ДАВіО" --citation "ф. ..., оп. ..., спр. ..., арк. ..." --group "unique-act-id" --form original --quality primary --utility direct --old-date 1895-05-10 --quote "..."
   .\.venv\Scripts\python.exe scripts/research_engine.py stage --kind new_person --branch maternal --target @I4@ --payload-json '{...}' --evidence E0001
   ```
4. **Детермінована перевірка анти-пасток (`Verification Gate`):**
   ```powershell
   .\.venv\Scripts\python.exe scripts/research_engine.py gate --all
   ```
   Перевіряє: біологічні/хронологічні обмеження, потенційні омоніми (±5 років), групи незалежності (дзеркала = 1 джерело), стиль календаря до лютого 1918, анти-регресію (`rejected_matches`).
5. **Огляд користувачем і промоушн:**
   - Візуальний огляд у `exports/family_tree_private.html` → вкладка **«Кандидати»**.
   - Попередній перегляд змін: `research_engine.py promote C0001` (без запису).
   - Підтверджений запис у `family.ged`: `research_engine.py promote C0001 --confirm`.
   - Відхилення омоніма: `research_engine.py reject C0001 --reason "..."`.
6. **Чекпоінт наприкінці спринту:**
   ```powershell
   .\.venv\Scripts\python.exe scripts/research_engine.py log-scope --lead L001 --repo "ДАВіО" --collection "..." --years "1863-1920" --roles "birth,parents" --query "Коваленко" --hits 0 --status Negative
   .\.venv\Scripts\python.exe scripts/research_engine.py sync-log
   .\.venv\Scripts\python.exe scripts/build_tree.py
   ```
   > **Правило позитивного контролю:** статус `Negative` ставиться **лише** після підтвердження, що колекція реально проіндексована/читабельна (позитивний контроль). Якщо сторінка є JS-SPA, повернула `403`, або вимагає CAPTCHA/логін — фіксуйте `Unverified-Empty` або `Blocked` (`--blocked-url`), а не `Negative`.
   >
   > Для нових відкритих лідів використовуйте `research_engine.py add-lead`; для безпечної передачі кириличного JSON у PowerShell 5.1 — `research_engine.py stage --payload-stdin`.

## 4. Активовані оптимізації та відкриті бази
- **Компактні `findings.md` + FTS5-пошук:** не читайте великі `inbox/*/findings.md` (>25 KB) цілком — шукайте через `scripts/lineage_fts_index.py search` (індексує й `findings.md`, і `findings_archive.md`), а старі секції без втрат переносьте через `scripts/compact_findings.py --apply`.
- **Анти-`429` та монтаж сканів:** `scripts/wikimedia_fetch_v2.py` має міжпроцесний throttle (`data/cache/.wikimedia_rate.lock`); для первинного тріажу й заголовків використовуйте `scripts/omniroute_vision_triage.py --montage 2x2` (4 сторінки в 1 запиті).
- **Токен-ефективний браузер (`PinchTab`):** `pinchtab scrape <url>`, `pinchtab nav <url> --snap`, `pinchtab click <ref> --snap-diff`, `pinchtab handoff` (для логіну/CAPTCHA).
- **Відкриті бази даних:** повний каталог (`searcharchives.net.ua`, `inspector.duckarchive.com`, `pra.in.ua`, `roots.in.ua`, `reabit.org.ua`, `geneteka`, `wolyn-metryki.pl`, `ridni.org`, `arolsen-archives.org`, `koreni.org.ua`) — у [references/regional-source-routes.md](../references/regional-source-routes.md).
