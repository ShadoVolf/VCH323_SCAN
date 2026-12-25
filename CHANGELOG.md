# История изменений (CHANGELOG)

Заметные изменения VCH325-WEB по этапам плана разработки
([DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md), глава 9 — отметки выполнения).
Документация ведётся одновременно с кодом (раздел 10 плана).

## 26.12.2026 — Этап 0: каркас репозитория и среды разработки

### Добавлено
- Ветка разработки `develop`; `.gitignore`: venv, `__pycache__`,
  `*.spec-build`, `screens/`, `archive/`, `logs/`, сборочные каталоги
  PyInstaller и локальный `settings.cfg` (пароль MySQL не попадает
  в репозиторий — NFR-06).
- `requirements.txt` — технологический стек из таблицы 8 плана:
  FastAPI, uvicorn, Jinja2, pywinauto (только Windows), Pillow,
  watchdog, matplotlib, mysql-connector-python, PyInstaller, pytest
  и httpx (для fastapi.testclient).
- Пустые модули по дереву раздела 5.2: `webapp.py`, `scheduler.py`,
  `vch_control.py`, `screen_grab.py`, `file_watcher.py`, `parsers.py`,
  `plots.py`, `db.py`, `auth.py`, `config_loader.py` и заготовка
  `vch325_web.spec`; каталоги `static/`, `templates/`, `tools/`.
- Каркас pytest: `tests/conftest.py` и пример-тест структуры проекта
  (`tests/test_smoke.py`) — проходит в пустом окружении, без MySQL,
  Windows и настроек.
- Запуск тестов одной командой зафиксирован в README:
  `python -m pytest tests/ -q`.

### Критерий приёмки этапа
- pytest проходит на пустом каркасе (4 теста); структура каталогов
  соответствует разделу 5.2 плана; коммиты в ветке `develop`
  репозитория VCH323_SCAN.
- Задача 4: db.check_connection — состояние MySQL на панели (без исключений, кэш 5 с); приложение работает при не настроенной/недоступной БД; тесты изоляции кэша.
- Задача 5: аргументы запуска --no-background/--config/--host/--port, режим отладки отражается на панели; быстрый старт в README. Приёмка этапа 1 проверена: сервер стартует, settings.cfg создаётся, /healthz = 200. Этап 1 закрыт.

## 26.12.2026 — План v1.1: локальная база SQLite как резерв

### Добавлено
- В план разработки введена локальная база SQLite (FR-15, задачи 7.6–7.8):
  дублирующая запись всех результатов и событий как локальный резерв;
  команда перезаписи в MySQL — db_sync.py (инкрементальная INSERT IGNORE,
  --full через REPLACE INTO) и POST /api/db/sync; курсоры синхронизации
  в таблице vch325_sync_state; столбец sqlite_rowid в таблицах MySQL.
- Ключи sqlite_enabled, sqlite_path, sqlite_sync_batch в settings.cfg
  (раздел 6, план v1.1); config_loader.resolve_path() для путей настроек.
- Задача 7.6: local_db.py — схема MySQL-таблиц в SQLite (8 таблиц + vch325_sync_state), режим WAL, потокобезопасность (соединение на поток, реестр для close), батч-запись, курсоры синхронизации; webapp пишет события в резерв при запуске; тесты.
- Задача 7.7 (ядро): класс MySQL — подключение по settings.cfg с повторами, автосоздание схемы из tools/create_tables.sql, батч-запись INSERT IGNORE / REPLACE INTO; sync_from_sqlite() — перенос резерва в MySQL батчами с продвижением курсора после каждого пакета; схема базы vch325: столбец sqlite_rowid в 8 таблицах данных + таблицы пользователей (стиль TCH2200).
- Задача 7.7: db_sync.py — команда перезаписи (инкрементальная INSERT IGNORE, --full через REPLACE INTO, --dry-run, --tables); POST /api/db/sync (фоновый поток, 409 при повторе) и GET /api/db/sync/status; отчёты фиксируются событием в резерве.
- Задача 7.8: панель — состояние обеих БД, счётчики строк резерва, кнопки перезаписи с живым обновлением; docs/sqlite_local_backup.md; README. Версия 0.2.0.

## 26.12.2026 — Этап 2: парсеры форматов данных

### Добавлено
- Задача 1: парсер ch0/ch1 (parsers.parse_channel_txt): строки «N значение» и строки без индекса (шестая строка файлов, А.5.1), контроль монотонности, мягкий разбор мусорных строк; тесты на эталонных файлах (генераторы tests/fixture_files.py воспроизводят структуры Приложения А и контрольные значения таблицы 29).
