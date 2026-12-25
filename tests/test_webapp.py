"""Тесты каркаса webapp — этап 1, задачи 3–5 (раздел 9.2 плана).

Запускаются без MySQL и без окна ПО VCH325: панель получает
настройки-заглушки через фикстуру client (conftest.py).
"""
import webapp


def test_healthz(client):
    """/healthz отвечает 200 и подтверждает живость процесса."""
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["app"] == "VCH325-WEB"
    assert data["version"] == webapp.APP_VERSION


def test_panel_renders(client):
    """Панель-заглушка открывается и показывает состояние приложения."""
    response = client.get("/")
    assert response.status_code == 200
    assert "VCH325-WEB" in response.text
    assert "Состояние" in response.text
    assert "Веб-сервер" in response.text
    assert "MySQL" in response.text


def test_panel_db_status_without_mysql(client):
    """Задача 4: без настроенного MySQL панель открывается и объясняет причину.

    Параметры подключения в фикстуре — заглушки «указать_хост», поэтому
    БД «не настроена»: сообщение видно на панели, исключений нет.
    """
    response = client.get("/")
    assert response.status_code == 200
    assert "не настроена" in response.text
    assert "указать_хост" not in response.text  # пароль/хост не светим


def test_cli_arguments_parsed(tmp_path):
    """Задача 5: --no-background, --config, --host и --port разбираются."""
    import webapp
    cfg = tmp_path / "settings.cfg"
    args = webapp._build_parser().parse_args(
        ["--no-background", "--config", str(cfg), "--host", "127.0.0.1",
         "--port", "8123"])
    assert args.no_background is True
    assert args.config == str(cfg)
    assert args.host == "127.0.0.1"
    assert args.port == 8123
    empty = webapp._build_parser().parse_args([])
    assert empty.no_background is False
    assert empty.config is None


def test_panel_shows_no_background_mode(client, monkeypatch):
    """Задача 5: панель отражает режим --no-background."""
    import webapp
    monkeypatch.setattr(webapp, "no_background_mode", True)
    response = client.get("/")
    assert response.status_code == 200
    assert "no-background" in response.text



def test_local_reserve_started_and_events_logged(client):
    """Задача 7.6 (план v1.1): резерв инициализируется, события дублируются."""
    import webapp
    local = webapp.get_local_db()
    assert local is not None
    events = local.recent_events()
    assert any("Запуск VCH325-WEB" in str(e["message"]) for e in events)


def test_local_reserve_disabled_by_key(monkeypatch, tmp_path):
    """sqlite_enabled=0 — резерва нет, приложение продолжает работать."""
    import config_loader
    import webapp
    s = dict(config_loader.DEFAULTS)
    s["sqlite_enabled"] = "0"
    s["sqlite_path"] = str(tmp_path / "off.db")
    monkeypatch.setattr(webapp, "settings", s)
    monkeypatch.setattr(webapp, "settings_path", tmp_path / "settings.cfg")
    monkeypatch.setattr(webapp, "_local_db", None)
    monkeypatch.setattr(webapp, "_local_db_error", False)
    assert webapp.get_local_db() is None
    assert not (tmp_path / "off.db").exists()
