"""Каркас pytest: путь к модулям приложения и общие фикстуры.

Приложение — плоский набор модулей без пакета (раздел 5.2 плана),
поэтому корень репозитория добавляется в sys.path.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    """TestClient веб-приложения с настройками-заглушками из умолчаний.

    Параметры подключения к MySQL — заглушки («указать_хост»), поэтому
    панель показывает «не настроена», никаких подключений и файлов
    settings.cfg в репозитории тесты не создают. Кэш проверки БД
    сбрасывается — тесты веб-приложения не зависят от других тестов.
    """
    import config_loader
    import db
    import webapp
    monkeypatch.setattr(webapp, "settings", dict(config_loader.DEFAULTS))
    monkeypatch.setattr(db, "_cache", {"ts": 0.0, "ok": False, "message": ""})
    from fastapi.testclient import TestClient
    return TestClient(webapp.app)
