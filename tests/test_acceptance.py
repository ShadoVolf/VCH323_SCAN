"""Сквозной сценарий приёмки этапа 8 — критерий раздела 9.9.

«Войти — задать режим — запустить — посмотреть — остановить —
выгрузить CSV» — целиком через HTTP (TestClient), без консоли:
* вход: POST /api/login → cookie-сессия, /api/me — пользователь;
* режим и запуск: POST /api/scheduler/start (cycle T=1 P=0, 1 цикл)
  с подменёнными кликами планировщика (без Windows);
* данные: файлы данных в data_dir обрабатываются file_watcher'ом —
  таблицы результатов v1.2 (СКДО 1/10/100 с, ФШ, полные данные);
* посмотреть: карточка сессии, графики PNG, /api/db/status;
* остановить: POST /api/scheduler/stop;
* выгрузка: GET /sessions/{id}/export.csv — utf-8-sig.
"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fixture_files                                            # noqa: E402


class FakeAuth:
    """Аутентификатор без MySQL: login всегда успешен (роли и cookie)."""

    def __init__(self):
        self.sessions = {}
        self._n = 0

    def login(self, login_name: str, password: str) -> dict:
        self._n += 1
        sid = f"sess-{self._n}"
        self.sessions[sid] = {"login": login_name,
                              "role": "Оператор"}
        return {"session_id": sid, "expires_s": 3600,
                "role": "Оператор", "login": login_name,
                "full_name": "Оператор стенда"}

    def logout(self, session_id) -> None:
        self.sessions.pop(session_id, None)

    def session_user(self, session_id) -> dict:
        return self.sessions.get(session_id)

    def session(self, session_id):
        """Пользователь cookie-сессии или None (как auth.Authenticator)."""
        user = self.sessions.get(session_id)
        if user is None:
            return None
        return {"login": user["login"], "role": user["role"],
                "full_name": "Оператор стенда"}


@pytest.fixture()
def e2e(monkeypatch, tmp_path, client):
    """Приложение с фейковой авторизацией, планировщиком без Windows
    и папкой данных с файлами ч0/ч1/CSV."""
    import webapp
    import scheduler as scheduler_mod

    # авторизация без MySQL: сброс кэша get_auth(), подмена объекта
    fake_auth = FakeAuth()
    monkeypatch.setattr(webapp, "_auth", fake_auth)
    monkeypatch.setattr(webapp, "_auth_error", "")

    # планировщик с мок-кликами и ускоренным тактом
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    s = dict(webapp.settings)
    s["scheduler_tick_s"] = "0.02"
    s["data_dir"] = str(data_dir)
    s["file_stable_s"] = "0.05"
    monkeypatch.setattr(webapp, "settings", s)

    clicks = {"start": 0, "stop": 0}

    def click_start():
        clicks["start"] += 1

    def click_stop():
        clicks["stop"] += 1

    local = webapp.get_local_db()
    sch = scheduler_mod.Scheduler(s, local=local,
                                  click_start=click_start,
                                  click_stop=click_stop)
    monkeypatch.setattr(webapp, "_scheduler", sch)

    # файлы данных: каналы (по 1000 отсчётов) и спектр
    fixture_files.make_channel_txt(
        data_dir / "251226ch0.txt",
        first=-22.0, sixth=-100.0, last=-150.0, seed=20261)
    fixture_files.make_channel_txt(
        data_dir / "251226ch1.txt",
        first=-15.0, sixth=-90.0, last=-140.0, seed=20262)
    fixture_files.make_spectrum_csv(data_dir / "25_12_26.csv")

    yield {"clicks": clicks, "data_dir": data_dir, "auth": fake_auth,
           "scheduler": sch}
    sch.stop(timeout=5.0)


def test_acceptance_scenario_end_to_end(client, e2e):
    """Полный сценарий приёмки этапа 8 через HTTP (критерий 9.9)."""
    clicks = e2e["clicks"]

    # --- 1. Войти ----------------------------------------------------------
    resp = client.post("/api/login",
                       json={"login": "operator", "password": "x"})
    assert resp.status_code == 200, resp.text
    # session_id — в HttpOnly-cookie (не в JSON)
    assert resp.cookies.get("vch325_session") is not None
    me = client.get("/api/me").json()
    assert me["login"] == "operator"

    # --- 2. Задать режим и запустить ----------------------------------------
    resp = client.post("/api/scheduler/start",
                       json={"mode": "single", "measure_s": 1})
    assert resp.status_code == 200, resp.text
    status = client.get("/api/scheduler/status").json()
    assert status["active"] is True
    assert status["mode"] == "single"

    # --- 3. Данные измерения: watcher разбирает файлы, таблицы v1.2 --------
    watcher = None
    for _ in range(50):                       # дозревание file_stable_s
        import webapp
        watcher = webapp.get_file_watcher()
        if watcher is not None:
            watcher.poll_once() if hasattr(watcher, "poll_once") \
                else watcher._scan()
            ready = watcher._matured()
            for path in ready:
                watcher.process(Path(path))
            local = webapp.get_local_db()
            if (local is not None
                    and local.count("vch325_fsh_results") >= 18):
                break
        time.sleep(0.1)
    local = webapp.get_local_db()
    assert local.count("vch325_fsh_results") == 18        # 3 кривые × 6 отстроек
    assert local.count("vch325_measurements") >= 3 * 7364
    assert local.count("vch325_skdo_results") >= 3      # ch0+ch1+cross ≥ по 1

    # --- 4. Посмотреть: карточка сессии и графики ---------------------------
    session_id = client.get("/api/scheduler/status").json()["session_id"]
    assert session_id is not None
    card = client.get(f"/sessions/{session_id}")
    assert card.status_code == 200
    assert "СКДО" in card.text and "DUT" in card.text
    png = client.get(f"/sessions/{session_id}/plot/spectrum")
    assert png.status_code == 200
    assert png.content[:8] == b"\x89PNG\r\n\x1a\n"

    # --- 5. Остановить -------------------------------------------------------
    # (single T=1 с уже завершился сам; Стоп в любом состоянии — 200/409)
    resp = client.post("/api/scheduler/stop")
    assert resp.status_code in (200, 409)
    status = client.get("/api/scheduler/status").json()
    assert status["active"] is False
    assert clicks["start"] >= 1               # клик по кнопке штатного ПО был

    # --- 6. Выгрузить CSV -----------------------------------------------------
    csv = client.get(f"/sessions/{session_id}/export.csv")
    assert csv.status_code == 200
    assert csv.content.startswith(b"\xef\xbb\xbf")     # utf-8-sig
    text = csv.content.decode("utf-8-sig")
    assert "Категория;Метка;X;Y" in text
    assert "DUT 100000 Гц" in text
    assert "фильтр" in text

    # выход
    out = client.post("/api/logout")
    assert out.status_code == 200


def test_acceptance_scenario_stop_during_cycle(client, e2e):
    """Стоп оператора в цикле: замер прекращается до конца всех циклов."""
    resp = client.post("/api/scheduler/start",
                       json={"mode": "cycle", "measure_s": 30,
                             "pause_s": 5, "cycles": 50})
    assert resp.status_code == 200
    time.sleep(0.3)                            # цикл начался
    resp = client.post("/api/scheduler/stop")
    assert resp.status_code == 200
    status = client.get("/api/scheduler/status").json()
    assert status["active"] is False
    assert e2e["clicks"]["stop"] >= 1
