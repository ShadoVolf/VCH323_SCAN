# Разработка и сопровождение

## Среда

```bash
git clone https://github.com/ShadoVolf/VCH323_SCAN.git
cd VCH323_SCAN
python -m venv venv && venv\Scripts\activate   # Linux: source venv/bin/activate
pip install -r requirements.txt
python -m pytest tests/ -q                     # 233 теста, ~30 с
```

Windows не обязательна: `pywinauto` ставится только на Windows,
автотесты используют моки (backend этапа 3, capture_fn этапа 4,
click-функции этапа 6, таблицы MySQL этапа 7 — словари). MySQL не
нужна: резерв SQLite переносится во временные каталоги тестов.

## Отладка

```bash
python webapp.py --no-background   # без фоновых потоков (этапы 4–7)
python webapp.py --config test.cfg  # своя конфигурация
python webapp.py --port 8001         # второй порт
```

## Ключевые конвенции кода

* Модули-заготовки с docstring по плану — до реализации; логика
  этапа описана в докстринге модуля (как здесь: «Этап N, таблица M»).
* Подменяемые зависимости: бэкенд VchControl, capture_fn ScreenGrab,
  клики Scheduler, connect у Authenticator — все проверяются моками.
* Отказ MySQL/резерва никогда не прерывает измерения (NFR-03):
  ошибка в журнал, работа продолжается.
* Отметки `[ ]`→`[x]` в DEVELOPMENT_PLAN.md ставятся с задачами;
  CHANGELOG.md ведётся одновременно (раздел 10 плана).
* Формат чисел в CSV — `utf-8-sig` для Excel (как в TCH2200).

## Добавление новых срезов результатов

Образец — `results.py` (план v1.2): функция формирования строк
(`*_result_rows`), столбцы в `local_db.TABLE_COLUMNS` + схема SQLite,
MySQL DDL в `tools/create_tables.sql` (с `sqlite_rowid UNIQUE`),
заполнение в `file_watcher._handle`, перенос — автоматически
(`SYNC_TABLES`), тесты в `tests/test_results.py`.

## Релизы

Версия в `webapp.APP_VERSION`; фиксация релиза — запись в CHANGELOG.md
и тег (`v1.0`). Сборка exe — [deployment.md](deployment.md);
результаты испытаний — протокол в `docs/` (как
`docs/protocol_stage3.md`).

## Структура тестов

```text
tests/test_parsers_*    — парсеры (эталонные значения, подлинные файлы)
tests/test_vch_control  — автоматизация окна (мок-бэкенд)
tests/test_screen_grab  — скрины (capture_fn)
tests/test_file_watcher — мониторинг папки
tests/test_scheduler    — планировщик режимов (мок-клики)
tests/test_auth         — авторизация (мок таблиц MySQL)
tests/test_db*          — MySQL/перезапись (FakeMySQL)
tests/test_results      — таблицы результатов v1.2
tests/test_web_ui       — страницы и API (TestClient)
tests/test_plots        — графики (PNG, кэш)
```
