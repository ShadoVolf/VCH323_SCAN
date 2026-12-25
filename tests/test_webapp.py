# -*- coding: utf-8 -*-
"""Тесты webapp.py (Этап 1, задачи 3–5): страница, /healthz, режим без MySQL."""

from pathlib import Path

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")

from fastapi.testclient import TestClient  # noqa: E402

from webapp import APP_VERSION, app, init_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    """Тест-клиент с конфигом и журналом во временном каталоге."""
    import logging
    from applog import setup_logging

    setup_logging(log_file=tmp_path / "logs" / "test.log")

    # конфиг во временном каталоге: не трогаем settings.cfg репозитория
    import config_loader
    cfg_path = tmp_path / "settings.cfg"
    monkeypatch.setattr(config_loader, "CONFIG_PATH", cfg_path)
    import webapp
    monkeypatch.setattr(webapp, "load_config", lambda *a, **k: config_loader.load_config(cfg_path))

    init_app(no_background=True)  # без фоновых потоков
    with TestClient(app) as tc:
        yield tc


def test_healthz(client):
    """GET /healthz отвечает 200 со статусом ok."""
    response = client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "vch325-web"
    assert body["version"] == APP_VERSION
    assert "uptime_s" in body


def test_dashboard_page(client):
    """Панель управления отдаёт HTML с состоянием MySQL и планировщика."""
    response = client.get("/")
    assert response.status_code == 200
    html = response.text
    assert "панель управления" in html.lower()
    assert "MySQL" in html
    assert "Планировщик" in html


def test_api_state(client):
    """GET /api/state отдаёт состояние приложения."""
    response = client.get("/api/state")
    assert response.status_code == 200
    body = response.json()
    assert body["scheduler_status"] == "остановлен"
    assert "db_status" in body


def test_no_background_skips_threads(client):
    """В режиме --no-background фоновые потоки не запускаются."""
    from webapp import STATE
    assert STATE["background_threads"] == []


def test_webapp_runs_without_mysql(client):
    """Запуск без MySQL не падает: состояние БД выводится на панель, ошибки — в журнал."""
    response = client.get("/")
    assert response.status_code == 200
    from webapp import STATE
    assert "db_status" in STATE
    assert STATE["db_status"] == "не проверялся"  # MySQL не подключался и не упал процесс
