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


def test_api_db_status(client):
    """Задача 7.8: /api/db/status показывает состояние обеих баз."""
    data = client.get("/api/db/status").json()
    assert data["mysql"]["ok"] is False          # заглушки настроек
    assert "не настроена" in data["mysql"]["message"]
    assert data["sqlite"]["enabled"] is True
    assert data["sqlite"]["ok"] is True
    assert data["sync"]["running"] is False


def test_api_db_sync_flow(client, monkeypatch):
    """Задача 7.7: POST /api/db/sync запускает перенос; отчёт в статусе."""
    import time
    import db
    import webapp

    class FakeMy:
        def __init__(self, settings):
            self.inserted = []
        def connect(self, **kw):
            pass
        def ensure_schema(self):
            pass
        def close(self):
            pass
        def insert_many(self, table, columns, rows):
            self.inserted.append((table, list(columns), list(rows)))
            return len(rows)
        def replace_many(self, table, columns, rows):
            return len(rows)

    holder = {}

    def make_mysql(settings):
        holder["my"] = FakeMy(settings)
        return holder["my"]

    monkeypatch.setattr(db, "MySQL", make_mysql)
    resp = client.post("/api/db/sync", json={"full": False})
    assert resp.status_code == 200
    assert resp.json()["started"] is True
    assert resp.json()["mode"] == "incremental"

    for _ in range(200):  # ждём фоновый поток (обычно мгновенно)
        status = client.get("/api/db/sync/status").json()
        if not status["running"]:
            break
        time.sleep(0.02)
    report = client.get("/api/db/sync/status").json()["last_report"]
    assert report is not None
    assert report["error"] is None
    assert report["total_pushed"] >= 1          # событие запуска из резерва
    assert holder["my"].inserted                # перенос реально выполнялся

    # событие о перезаписи зафиксировано в резерве
    local = webapp.get_local_db()
    assert any("Перезапись SQLite → MySQL" in str(e["message"])
               for e in local.recent_events())


def test_api_db_sync_conflict(client, monkeypatch):
    """Повторная команда во время переноса возвращает 409."""
    import webapp
    monkeypatch.setattr(webapp, "_sync_running", True)
    resp = client.post("/api/db/sync", json={"full": False})
    assert resp.status_code == 409
    assert "уже выполняется" in resp.json()["detail"]


def test_api_vch_status_graceful_without_windows(client):
    """Задача 3 (этап 3): без pywinauto / окна — available=False с причиной."""
    data = client.get("/api/vch/status").json()
    assert data["available"] is False
    assert data["error"]


def test_api_vch_status_with_fake_control(client, monkeypatch):
    """Задача 3 (этап 3): с контроллером — состояние измерения в вебе."""
    import vch_control
    import webapp

    class FakeControl:
        def read_state(self):
            return vch_control.MeasurementState(True, 42, "Измерение: запущено 42 с")

    monkeypatch.setattr(webapp, "get_vch_control", lambda: FakeControl())
    data = client.get("/api/vch/status").json()
    assert data["available"] is True
    assert data["running"] is True
    assert data["elapsed_s"] == 42
    assert "запущено" in data["raw_text"]


def test_panel_has_vch_card(client):
    """Карточка прибора присутствует на панели (задача 3, этап 3)."""
    response = client.get("/")
    assert "Прибор / ПО VCH325" in response.text
    assert "Автоматизация окна" in response.text


# --- Захват скринов (этап 4, таблица 18) -------------------------------------

def test_api_screenshots_state_without_grab(client, monkeypatch):
    """GET /api/screenshots без захвата: состояние disabled + пустой список."""
    import webapp
    monkeypatch.setattr(webapp, "get_screen_grab", lambda: None)
    data = client.get("/api/screenshots").json()
    assert data["state"]["enabled"] is False
    assert data["shots"] == []


def test_api_screenshot_now_with_fake_grab(client, monkeypatch, tmp_path):
    """Задача 4: кнопка «Снять скрин сейчас» — снимок вне таймера."""
    import webapp

    class FakeGrab:
        def __init__(self):
            self.captured = 0

        def capture_once(self):
            self.captured += 1
            return {"path": "2026-12-26/vch325_test.png",
                    "url": "/screens/2026-12-26/vch325_test.png",
                    "session_id": None, "ts": "2026-12-26 12:00:00",
                    "size": 100, "captured": self.captured}

    fake = FakeGrab()
    monkeypatch.setattr(webapp, "get_screen_grab", lambda: fake)
    resp = client.post("/api/screenshots/now")
    assert resp.status_code == 200
    body = resp.json()
    assert body["path"] == "2026-12-26/vch325_test.png"
    assert fake.captured == 1


def test_api_screenshot_now_grab_error_is_502(client, monkeypatch):
    """Ошибка захвата (окно недоступно) — 502 с текстом, не падение."""
    import screen_grab
    import webapp

    class BrokenGrab:
        def capture_once(self):
            raise screen_grab.ScreenGrabError("окно ПО VCH325 не найдено")

    monkeypatch.setattr(webapp, "get_screen_grab",
                        lambda: BrokenGrab())
    resp = client.post("/api/screenshots/now")
    assert resp.status_code == 502
    assert "окно" in resp.json()["detail"]


def test_live_page_renders_placeholder(client):
    """Критерий этапа 4: /live отвечает 200 и объясняет, если скринов нет."""
    resp = client.get("/live")
    assert resp.status_code == 200
    assert "Скринов ещё нет" in resp.text


def test_live_page_shows_last_shot(client, monkeypatch, tmp_path):
    """Критерий этапа 4: последний скрин виден на /live."""
    import local_db
    import webapp

    s = dict(webapp.settings)
    s["sqlite_path"] = str(tmp_path / "local.db")
    local = local_db.open_local_db(s)
    local.add_screenshot(7, "window", "2026-12-26/vch325_live.png")
    monkeypatch.setattr(webapp, "_local_db", local)
    resp = client.get("/live")
    assert resp.status_code == 200
    assert "/screens/2026-12-26/vch325_live.png" in resp.text
    local.close()


def test_serve_screenshot_file(client, monkeypatch, tmp_path):
    """Раздача PNG: файл из screens_dir; вне каталога — 404."""
    import webapp

    shots = tmp_path / "shots"
    shots.mkdir()
    png = shots / "2026-12-26"
    png.mkdir()
    (png / "vch325_x.png").write_bytes(b"\x89PNG fake")
    monkeypatch.setattr(webapp, "settings", {**webapp.settings,
                                             "screens_dir": str(shots)})
    resp = client.get("/screens/2026-12-26/vch325_x.png")
    assert resp.status_code == 200
    assert resp.content == b"\x89PNG fake"
    assert client.get("/screens/../../etc/passwd").status_code == 404
    assert client.get("/screens/nope.png").status_code == 404


def test_panel_has_screenshot_card(client):
    """Карточка скринов и кнопка на панели (задача 4)."""
    resp = client.get("/")
    assert "Скрины окна ПО VCH325" in resp.text
    assert "Снять скрин сейчас" in resp.text
    assert "/live" in resp.text


# --- Мониторинг папки данных (этап 5, таблица 19) -----------------------------

def test_api_files_state_without_watcher(client, monkeypatch):
    """GET /api/files без мониторинга: поток остановлен, журнал пуст."""
    import webapp
    monkeypatch.setattr(webapp, "get_file_watcher", lambda: None)
    data = client.get("/api/files").json()
    assert data["state"]["running"] is False
    assert data["files"] == []


def test_api_files_with_fake_watcher(client, monkeypatch):
    """GET /api/files: состояние потока и журнал из резерва."""
    import webapp

    class FakeWatcher:
        running = True
        data_dir = r"C:\VCH325\Data"
        stable_s = 3
        _tracked = {"a.csv": None}
        processed = [{"name": "a.csv", "status": "ok"}]
        errors = 0

    monkeypatch.setattr(webapp, "get_file_watcher", lambda: FakeWatcher())
    data = client.get("/api/files").json()
    assert data["state"]["running"] is True
    assert data["state"]["stable_s"] == 3
    assert data["state"]["processed"] == 1


def test_panel_has_data_monitoring_card(client):
    """Карточка мониторинга данных на панели (этап 5)."""
    resp = client.get("/")
    assert "Мониторинг папки данных" in resp.text
    assert "Дозревание" in resp.text


def test_session_spectrum_plot_robust_to_truncated_curves(client, tmp_path,
                                                          monkeypatch):
    """График спектра сессии: сетка из x кривой, кривые обрезаны до общей
    длины (выборка LIMIT 20000 может обрывать последнюю кривую)."""
    import local_db
    import webapp

    s = dict(webapp.settings)
    s["sqlite_path"] = str(tmp_path / "local.db")
    local = local_db.open_local_db(s)
    session_id = local.add_session("single", 60, 0)
    rows = []
    for label in ("DUT", "REF1-DUT", "REF2-DUT"):
        for i in range(5 if label != "REF2-DUT" else 3):   # обрезанная кривая
            rows.append((session_id, "2026-12-27 10:00:00", "spectrum",
                         label, float(i + 1), -90.0 - i))
    local.insert_many("vch325_measurements", rows)
    monkeypatch.setattr(webapp, "_local_db", local)
    try:
        resp = client.get(f"/sessions/{session_id}/plot/spectrum")
        assert resp.status_code == 200
        assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        local.close()


# --- Порт веб-интерфейса (18000, миграция 8000) -------------------------------

def test_resolve_web_port_cli_overrides_settings():
    """--port переопределяет settings.cfg (включая старое значение 8000)."""
    import webapp
    s = {"web_port": "8000"}
    assert webapp._resolve_web_port(8123, s) == 8123


def test_resolve_web_port_migrates_legacy_8000(tmp_path, monkeypatch):
    """web_port=8000 (старое умолчание) переписывается на 18000 в файле."""
    import webapp
    cfg = tmp_path / "settings.cfg"
    cfg.write_text("web_port=8000\n", encoding="utf-8")
    monkeypatch.setattr(webapp, "settings_path", cfg)
    s = {"web_port": "8000"}
    assert webapp._resolve_web_port(None, s) == 18000
    assert s["web_port"] == "18000"
    assert "web_port=18000" in cfg.read_text(encoding="utf-8")


def test_resolve_web_port_keeps_explicit_value():
    """Явно заданный порт (не 8000) и пустое значение — без миграции."""
    import webapp
    assert webapp._resolve_web_port(None, {"web_port": "8080"}) == 8080
    assert webapp._resolve_web_port(None, {}) == 18000   # умолчание


def test_port_available_detects_busy_port():
    """Занятый порт недоступен для привязки, освобождённый — доступен."""
    import socket
    import webapp
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        assert webapp._port_available("127.0.0.1", port) is False
    assert webapp._port_available("127.0.0.1", port) is True
