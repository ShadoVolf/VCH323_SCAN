"""Каркас pytest: путь к модулям приложения и общие фикстуры.

Приложение — плоский набор модулей без пакета (раздел 5.2 плана),
поэтому корень репозитория добавляется в sys.path.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402


@pytest.fixture()
def client(monkeypatch, tmp_path):
    """TestClient веб-приложения с настройками-заглушками из умолчаний.

    Параметры подключения к MySQL — заглушки («указать_хост»), поэтому
    панель показывает «не настроена», никаких подключений и файлов
    settings.cfg в репозитории тесты не создают. Кэш проверки БД
    сбрасывается, локальный резерв SQLite переносится во временный
    каталог — тесты не зависят друг от друга и не трогают репозиторий.
    """
    import config_loader
    import db
    import webapp
    s = dict(config_loader.DEFAULTS)
    s["sqlite_path"] = str(tmp_path / "vch325_local.db")
    monkeypatch.setattr(webapp, "settings", s)
    monkeypatch.setattr(webapp, "settings_path", tmp_path / "settings.cfg")
    monkeypatch.setattr(webapp, "_local_db", None)
    monkeypatch.setattr(webapp, "_local_db_error", False)
    monkeypatch.setattr(webapp, "_sync_running", False)
    monkeypatch.setattr(webapp, "_last_sync_report", None)
    monkeypatch.setattr(db, "_cache", {"ts": 0.0, "ok": False, "message": ""})
    from fastapi.testclient import TestClient
    yield TestClient(webapp.app)
    if webapp._local_db is not None:
        webapp._local_db.close()
