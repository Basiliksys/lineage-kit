# Lineage Kit v1.0.0 — Швидкий старт за 60 секунд

## 1. Автоматичне налаштування в один клік

- **Windows 11 (PowerShell):** `.\setup.ps1 -OpenTree`
- **macOS / Linux:** `./setup.sh`

Або вручну через CLI:

```bash
python lineage.py init
```

Команда створює локальну папку `data/` (повністю виключену з Git через `.gitignore`), копіює туди синтетичний демо-набір із `sample_data/`, активує `.githooks/pre-commit` та `.githooks/pre-push` і будує пошуковий індекс SQLite FTS5.

## 2. Генерація інтерактивного офлайн-дерева (приватна та публічна версії)

```bash
python lineage.py tree
```

Відкрийте `exports/family_tree_private.html` у браузері (працює 100% офлайн із заголовком `connect-src 'none'`). Для публікації використовуйте лише `exports/family_tree_public.html`.

## 3. Окремий робочий простір для власної родини поза репозиторієм (рекомендовано)

```bash
python scripts/init_workspace.py --target-dir ../my-family --root-name "Іван Петрович Коваленко" --place "м. Полтава"
```

## 4. Підключення MCP-сервера (Claude Desktop / Cursor / OpenCode)

```bash
python scripts/bootstrap_lineage.py mcp-config --redact-living
```

## 5. Перевірка відсутності витоків даних та запуск тестів

```bash
python lineage.py doctor
python lineage.py leak-scan --mode all --cutoff-years 105
python lineage.py quality
python -m unittest discover -s tests -v
python lineage.py test
```
