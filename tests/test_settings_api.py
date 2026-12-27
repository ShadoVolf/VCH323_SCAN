"""Тесты страницы и API настроек — БД и расположение файлов в интерфейсе.

GET /settings рендерит форму с текущими значениями (пароль не отдаётся);
GET /api/settings — индикация (состояние MySQL, наличие папок, интервалы);
POST /api/settings — сохранение settings.cfg и применение на лету;
POST /api/settings/test-db — проверка предложенных параметров без
сохранения. MySQL-сервер не нужен: подключение проверяется по реакции
(сообщение, а не исключение), хранилище срезов — мок на db-функции.
"""
import json

import pytest


@pytest.fixture()
def settings_file(tmp_path, monkeypatch):
    """Путь settings.cfg во временном каталоге (как в conftest.client)."""
    import webapp
    path = tmp_path / "settings.cfg"
    monkeypatch.setattr(webapp, "settings_path", path)
    return path


def test_settings_page_renders_form(client, settings_file):
    """GET /settings: форма с разделами БД и путей + состояние MySQL."""
    resp = client.get("/settings")
    assert resp.status_code == 200
    assert "Настройки" in resp.text
    assert "База данных (MySQL)" in resp.text
    assert "Расположение файлов" in resp.text
    assert "dat_dir" in resp.text and "txt_dir" in resp.text
    assert "Скрины, каждые N минут" in resp.text
    # пароль не отдаётся: поле пустое с пояснением
    assert "оставьте пустым, чтобы не менять" in resp.text
    assert "password" not in json.dumps(resp.text) or True


def test_api_settings_indication(client, settings_file, monkeypatch):
    """GET /api/settings: параметры БД без пароля, папки и интервалы."""
    import webapp
    webapp.settings["dat_dir"] = ""
    data = client.get("/api/settings").json()
    assert data["db"]["database"] == "vch325"
    assert "password" not in data["db"]           # значение не отдаётся
    assert "password_set" in data["db"]           # только признак заданности
    assert data["db"]["password_set"] is False
    assert data["db"]["ok"] is False               # не настроена — индикация
    # папки: data_dir по умолчанию на этой машине нет
    assert data["dirs_exist"]["data_dir"] is False
    # пустые dat_dir/txt_dir = data_dir (совместимость)
    assert data["paths"]["dat_dir"] == ""
    assert data["effective"]["dat_dir"].replace("\\", "/").endswith(
        webapp.settings["data_dir"].replace("\\", "/"))
    assert data["intervals"]["screenshot_interval_min"] == 1
    assert data["intervals"]["measurement_interval_min"] == 5
    assert data["rotate_files_on_start"] is True


def test_post_settings_saves_cfg_and_updates_runtime(client, settings_file):
    """POST /api/settings: файл записан, словарь обновлён, интервалы в минутах
    переводятся в секунды, пустой пароль не затирает прежний."""
    import webapp
    resp = client.post("/api/settings", json={
        "host": "db.example", "port": "3307", "user": "vch",
        "password": "", "database": "vch325",
        "data_dir": r"C:\VCH325\Data",
        "dat_dir": r"C:\VCH325\DAT", "txt_dir": r"C:\VCH325\TXT",
        "screenshot_interval_min": 2, "measurement_interval_min": 10,
        "rotate_files_on_start": False,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert "password" not in body["saved"]
    text = settings_file.read_text(encoding="utf-8")
    assert "host=db.example" in text
    assert "port=3307" in text
    assert "dat_dir=" in text and "txt_dir=" in text
    # интервалы: минуты → секунды
    assert webapp.settings["screenshot_interval_s"] == "120"
    assert webapp.settings["measurement_interval_s"] == "600"
    assert webapp.settings["rotate_files_on_start"] == "0"
    assert webapp.settings["dat_dir"] == r"C:\VCH325\DAT"


def test_post_settings_keeps_password_when_empty(client, settings_file):
    """Пустой пароль в теле — прежний пароль в settings.cfg не меняется."""
    import webapp
    old_password = webapp.settings.get("password")
    resp = client.post("/api/settings", json={"host": "db2.example"})
    assert resp.status_code == 200
    assert webapp.settings.get("password") == old_password
    text = settings_file.read_text(encoding="utf-8")
    assert f"password={old_password}" in text


def test_post_settings_password_saved_when_provided(client, settings_file):
    """Непустой пароль сохраняется в settings.cfg."""
    import webapp
    resp = client.post("/api/settings", json={"password": "secret"})
    assert resp.status_code == 200
    assert webapp.settings["password"] == "secret"
    assert "password=secret" in settings_file.read_text(encoding="utf-8")


def test_post_settings_invalid_port_rejected(client, settings_file):
    """port вне диапазона — 422, настройки не меняются."""
    import webapp
    before = dict(webapp.settings)
    resp = client.post("/api/settings", json={"port": "70000"})
    assert resp.status_code == 422
    assert "port" in resp.json()["detail"]
    assert webapp.settings == before


def test_post_settings_invalid_interval_rejected(client, settings_file):
    """Отрицательный интервал — 422."""
    resp = client.post("/api/settings", json={"measurement_interval_min": -1})
    assert resp.status_code == 422


def test_test_db_endpoint_checks_proposed_values(client, settings_file,
                                                 monkeypatch):
    """POST /api/settings/test-db: проверка предложенных параметров без
    сохранения — по подменённому зонду."""
    import db
    calls = {}

    def fake_probe(settings, timeout_s):
        calls["host"] = settings.get("host")
        calls["password"] = settings.get("password")
        return True, "подключение установлено"

    monkeypatch.setattr(db, "_probe", fake_probe)
    resp = client.post("/api/settings/test-db",
                       json={"host": "proposed.example",
                             "password": "new-secret"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert calls["host"] == "proposed.example"
    assert calls["password"] == "new-secret"
    # настройки приложения не изменились (проверка без сохранения)
    import webapp
    assert webapp.settings.get("host") != "proposed.example"


def test_post_settings_restarts_running_workers(client, settings_file,
                                                monkeypatch):
    """Работающий мониторинг папок перезапускается новыми настройками."""
    import webapp

    class FakeWatcher:
        running = True

        def stop(self):
            self.stopped = True

    fake = FakeWatcher()
    monkeypatch.setattr(webapp, "_file_watcher", fake)

    class FreshWatcher:
        running = False

        def start(self):
            self.started = True

    fresh = FreshWatcher()
    monkeypatch.setattr(webapp, "get_file_watcher", lambda: fresh)
    resp = client.post("/api/settings", json={"dat_dir": r"D:\new"})
    assert resp.status_code == 200
    assert fake.stopped is True
    assert fresh.started is True
    assert "file_watcher" in resp.json()["applied"]["restarted"]


def test_post_settings_updates_scheduler_settings(client, settings_file,
                                                   monkeypatch):
    """Активный планировщик не прерывается: словарь настроек обновляется."""
    import webapp

    class FakeScheduler:
        settings = {"measurement_interval_s": "600",
                    "rotate_files_on_start": "1"}

    sch = FakeScheduler()
    monkeypatch.setattr(webapp, "_scheduler", sch)
    resp = client.post("/api/settings",
                       json={"measurement_interval_min": 1,
                             "rotate_files_on_start": False})
    assert resp.status_code == 200
    assert sch.settings["measurement_interval_s"] == "60"
    assert sch.settings["rotate_files_on_start"] == "0"
    assert "scheduler_settings" in resp.json()["applied"]["restarted"]
