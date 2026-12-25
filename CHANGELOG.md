# Changelog

Формат записей по состоянию репозитория ShadoVolf/VCH323_SCAN. Даты — по плану разработки VCH325-WEB.

## [0.2.0] — этап 1 (каркас приложения) — декабрь 2026

### Добавлено
- `config_loader.py` — чтение/создание/автодополнение `settings.cfg` в формате раздела 6 плана; существующие значения пользователя не перезаписываются (4 юнит-теста).
- `applog.py` — журналирование: консоль + `logs/vch325_web.log` (RotatingFileHandler, utf-8, 5 МБ × 3); логгеры модулей `vch325.*` (2 теста).
- `webapp.py` — FastAPI + uvicorn: панель-заглушка Jinja2 (`templates/dashboard.html`) с состоянием MySQL/планировщика/окна, `GET /healthz`, `GET /api/state`, `lifespan`; режим `--no-background`; переопределение `--host/--port` (5 тестов через TestClient).
- Приложение стартует **без MySQL** — состояние БД выводится на панель, ошибки идут в журнал.

### Проверено
- Живой запуск `python webapp.py --no-background`: панель HTTP 200, `/healthz` HTTP 200, `settings.cfg` создан рядом с webapp.py со всеми ключами раздела 6.
- Полный прогон: **13 passed**.

## [0.1.0] — этап 0 (каркас) — декабрь 2026

### Добавлено
- Ветка разработки `dev` от `main`.
- `.gitignore` (venv, `__pycache__`, build/dist, `screens/`, `archive/`, `settings.cfg`).
- `requirements.txt` — стек из таблицы 8 плана (FastAPI, uvicorn, Jinja2, pywinauto, Pillow, watchdog, matplotlib, mysql-connector-python, pytest).
- Каркас модулей по разделу 5.2: `webapp.py`, `scheduler.py`, `vch_control.py`, `screen_grab.py`, `file_watcher.py`, `parsers.py`, `plots.py`, `db.py`, `auth.py`, `config_loader.py`; каталоги `static/`, `templates/`, `tests/`, `tools/`, `docs/`.
- Каркас pytest: `pytest.ini` + `tests/test_skeleton.py` (тест структуры и пример) — **2 passed**.
- Запуск тестов одной командой зафиксирован в README: `python -m pytest`.

### Критерий приёмки этапа 0
pytest выполняется успешно на пустом каркасе; структура каталогов совпадает с разделом 5.2; первые коммиты в репозитории VCH323_SCAN — выполнено.
