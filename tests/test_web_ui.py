"""Тесты веб-интерфейса — этап 8 (таблица 22) и графики — этап 9.

Страницы /login, /sessions, /sessions/{id}, /log; фильтры и пагинация;
карточка сессии с результатами v1.2; экспорт CSV utf-8-sig; PNG-эндпоинты
графиков (этап 9). Все проверки — на локальном резерве SQLite с
подменёнными настройками (конвенция conftest.client).
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import local_db                                              # noqa: E402
import results                                               # noqa: E402


@pytest.fixture()
def rich_db(tmp_path, monkeypatch):
    """Резерв с одной сессией и результатами всех трёх таблиц v1.2."""
    import webapp
    db = local_db.LocalDB(str(tmp_path / "rich.db"))
    db.init_schema()
    sid = db.add_session("cycle", 600, 60, operator="admin",
                         note="тестовая сессия")
    db.add_event("INFO", "scheduler", "сессия открыта", session_id=sid)
    db.add_event("ERROR", "watcher", "файл не прочитан")
    db.insert_many("vch325_skdo_results", [
        (sid, "2026-12-26 10:00:00", "ch0", 1, 1.0e-11),
        (sid, "2026-12-26 10:00:00", "ch0", 10, 5.0e-12),
        (sid, "2026-12-26 10:00:00", "cross", 100, 2.0e-13)])
    db.insert_many("vch325_fsh_results", [
        (sid, "2026-12-26 10:00:00", "DUT", 1.0, -95.5),
        (sid, "2026-12-26 10:00:00", "DUT", 100000.0, -170.2)])
    db.insert_many("vch325_measurements", [
        (sid, "2026-12-26 10:00:00", "sample", "ch0", 0.0, 1.5e-11),
        (sid, "2026-12-26 10:00:00", "sample", "ch0", 1.0, 1.6e-11),
        (sid, "2026-12-26 10:00:00", "skdo", "ch0", 1.0, 1.0e-11)])
    monkeypatch.setattr(webapp, "_local_db", db)
    yield db
    db.close()


# --- Задача 5: страница входа ---------------------------------------------------

def test_login_page_renders(client):
    """/login: форма логина/пароля с сообщением об ошибке."""
    r = client.get("/login")
    assert r.status_code == 200
    assert 'name="login"' in r.text and 'name="password"' in r.text
    assert "/login-form" in r.text
    r = client.get("/login?error=неверный+логин")
    assert "неверный логин" in r.text


def test_login_form_redirects_on_bad_credentials(client):
    """/login-form без MySQL: редирект с ошибкой (не 500)."""
    r = client.post("/login-form", data={"login": "a", "password": "b",
                                         "next": "/"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


# --- Задача 3: история сессий ----------------------------------------------------

def test_sessions_page_with_filters(client, rich_db):
    """/sessions: строки, фильтр режима, пагинация."""
    r = client.get("/sessions")
    assert r.status_code == 200
    assert "#1" in r.text and "тестовая сессия" in r.text
    assert "цикл" in r.text
    r = client.get("/sessions?mode=continuous")
    assert "Сессий по фильтру нет" in r.text
    r = client.get("/sessions?from=2026-12-26&mode=cycle")
    assert "#1" in r.text


def test_api_sessions_endpoint(client, rich_db):
    """GET /api/sessions: JSON со сессиями и total."""
    r = client.get("/api/sessions")
    data = r.json()
    assert data["total"] == 1
    assert data["sessions"][0]["mode"] == "cycle"


def test_sessions_pagination(client, rich_db):
    """Пагинация: вторая страница пуста (одна сессия)."""
    r = client.get("/sessions?page=2")
    assert r.status_code == 200
    assert "2 / 1" in r.text or "1 / 1" in r.text


# --- Задача 4: карточка сессии ---------------------------------------------------

def test_session_card(client, rich_db):
    """Карточка: параметры, СКДО по фильтрам, ФШ, экспорт-ссылки."""
    r = client.get("/sessions/1")
    assert r.status_code == 200
    assert "сессия открыта" not in r.text           # события не в карточке
    assert "СКДО" in r.text and "ch0" in r.text
    assert "cross" in r.text and "100" in r.text
    assert "DUT" in r.text and "-95.5" in r.text or "-95,5" in r.text
    assert "/sessions/1/export.csv" in r.text
    assert "/sessions/1/plot/skdo" in r.text


def test_session_card_404(client, rich_db):
    assert client.get("/sessions/999").status_code == 404


def test_session_csv_export(client, rich_db):
    """Экспорт CSV: utf-8-sig (BOM), разделитель «;», строки данных."""
    r = client.get("/sessions/1/export.csv")
    assert r.status_code == 200
    body = r.content
    assert body.startswith(b"\xef\xbb\xbf")         # BOM utf-8-sig
    text = body.decode("utf-8-sig")
    assert text.count("\r\n") >= 5
    assert "Категория;Метка;X;Y" in text
    assert "фильтр ch0 tau 1 с" in text
    assert "DUT 100000 Гц" in text or "DUT 100000" in text
    assert "attachment" in r.headers["content-disposition"]


def test_api_session_values(client, rich_db):
    """/api/sessions/{id}/values: СКДО, ФШ и события сессии."""
    data = client.get("/api/sessions/1/values").json()
    assert data["skdo"][0]["filter"] == "ch0"
    assert data["fsh"][0]["curve"] == "DUT"
    assert len(data["measurements"]) == 3


# --- Задача 5: журнал --------------------------------------------------------------

def test_log_page_filters(client, rich_db):
    """/log: фильтр уровня ERROR — только одна строка."""
    r = client.get("/log")
    assert r.status_code == 200
    assert "сессия открыта" in r.text and "файл не прочитан" in r.text
    r = client.get("/log?level=ERROR")
    assert "файл не прочитан" in r.text
    assert "сессия открыта" not in r.text
    r = client.get("/log?source=watcher")
    assert "файл не прочитан" in r.text


# --- Задача 1: кнопки на панели ----------------------------------------------------

def test_panel_has_controls(client):
    """Панель: кнопки Старт/Стоп, режим, поля T/P, счётчик циклов."""
    r = client.get("/")
    assert 'id="btn-start"' in r.text and 'id="btn-stop"' in r.text
    assert 'id="ctrl-mode"' in r.text and 'id="ctrl-t"' in r.text
    assert 'id="ctrl-p"' in r.text and 'id="ctrl-cycles"' in r.text
    assert "startMeasure" in r.text


# --- Этап 9: PNG-эндпоинты графиков ----------------------------------------------

def test_session_plot_skdo_png(client, rich_db):
    """PNG «СКДО» сессии: настоящая PNG-сигнатура, не пустой."""
    r = client.get("/sessions/1/plot/skdo")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n" and len(r.content) > 5000


def test_session_plot_readouts_png(client, rich_db):
    """PNG «Отсчёты» по данным sample-строк полной таблицы."""
    r = client.get("/sessions/1/plot/readouts")
    assert r.status_code == 200
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_session_plot_bad_kind_422(client, rich_db):
    assert client.get("/sessions/1/plot/nope").status_code == 422


def test_session_plot_404_no_session(client):
    assert client.get("/sessions/42/plot/skdo").status_code == 404


def test_plots_endpoints_no_data_dir(client):
    """/plots/* без файлов в data_dir: понятное 404, не падение."""
    for url in ("/plots/spectrum", "/plots/skdo", "/plots/readouts"):
        r = client.get(url)
        assert r.status_code == 404, url


# --- /live: миниатюры и автообновление -------------------------------------------

def test_live_page_links(client, rich_db):
    """/live: страница живого обзора со ссылкой на панель."""
    r = client.get("/live")
    assert r.status_code == 200
    assert "Панель управления" in r.text
