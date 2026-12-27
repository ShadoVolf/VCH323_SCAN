"""Тесты планировщика режимов измерения — этап 6 (таблица 20, задача 6).

Клики и время подменяются: логика режимов, блокировки, восстановление и
валидация проверяются без Windows и без прибора (как бэкенд в этапе 3 и
capture_fn в этапе 4). Время ускорено ключом scheduler_tick_s — фазы
сменяются за миллисекунды, а не за часы.
"""
import time

import pytest

import local_db
import scheduler


class FakeClicks:
    """Счётчик кликов: какие кнопки нажимались и в каком порядке."""

    def __init__(self, fail_start=False):
        self.starts = 0
        self.stops = 0
        self.order = []
        self.fail_start = fail_start

    def click_start(self):
        if self.fail_start and self.starts == 0:
            raise vch_control_error()
        self.starts += 1
        self.order.append("start")

    def click_stop(self):
        self.stops += 1
        self.order.append("stop")


def vch_control_error():
    import vch_control
    return vch_control.VchControlError("окно не найдено")


def make_scheduler(tmp_path, **settings_over):
    """Планировщик с мок-кликами, ускоренным тиком и резервом SQLite."""
    s = {"snapshot_interval_s": "2", "scheduler_tick_s": "0.005"}
    s.update(settings_over)
    local = local_db.LocalDB(str(tmp_path / "reserve.db"))
    local.init_schema()
    clicks = FakeClicks()
    sch = scheduler.Scheduler(s, local=local,
                              click_start=clicks.click_start,
                              click_stop=clicks.click_stop)
    return sch, clicks, local


def wait_for(fn, timeout=5.0):
    """Спин-ожидание условия (поток режима работает асинхронно)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fn():
            return True
        time.sleep(0.005)
    return False


def session_rows(local):
    with local._conn() as conn:
        return conn.execute(
            "SELECT id, stopped_at, mode, measure_s, pause_s, note "
            "FROM vch325_sessions ORDER BY id").fetchall()


def event_rows(local):
    with local._conn() as conn:
        return conn.execute(
            "SELECT level, source, message FROM vch325_events "
            "ORDER BY rowid").fetchall()


# --- Задача 1: три режима ----------------------------------------------------

def test_single_full_cycle(tmp_path):
    """single: клик Старт, выжидание T, клик Стоп, сессия закрыта."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("single", measure_s=1)
    assert wait_for(lambda: not sch.command_status()["active"])
    assert clicks.order[0] == "start" and clicks.order[-1] == "stop"
    rows = session_rows(local)
    assert len(rows) == 1
    assert rows[0][1] is not None            # stopped_at заполнен
    assert rows[0][2] == "single" and rows[0][3] == 1
    local.close()


def test_cycle_two_cycles_with_pause(tmp_path):
    """cycle: 2 цикла «замер T — остановка — пауза P» — 2 сессии."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("cycle", measure_s=1, pause_s=1, cycles=2)
    assert wait_for(lambda: not sch.command_status()["active"])
    assert clicks.starts >= 2 and clicks.stops >= 2
    assert sch.command_status()["cycle_count"] == 2
    assert len(session_rows(local)) == 2      # замер цикла — своя сессия
    local.close()


def test_continuous_snapshots_until_stop(tmp_path):
    """continuous: фиксации каждые snapshot_interval_s до кнопки Стоп."""
    sch, clicks, local = make_scheduler(tmp_path,
                                         snapshot_interval_s=1)
    sch.command_start("continuous", measure_s=3600)
    assert wait_for(lambda: sch.command_status()["cycle_count"] >= 0
                    and clicks.starts >= 2, timeout=5)
    sch.command_stop()
    assert wait_for(lambda: not sch.command_status()["active"])
    assert clicks.starts >= 1                # Старт один раз +
    assert clicks.stops >= 1                # фиксации внутри
    local.close()


def test_cycle_unlimited_until_manual_stop(tmp_path):
    """cycle без числа циклов: идёт до «Стоп» оператора."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("cycle", measure_s=1, pause_s=0)
    assert wait_for(lambda: clicks.starts >= 3)
    sch.command_stop()
    assert wait_for(lambda: not sch.command_status()["active"])
    assert clicks.starts >= 3
    local.close()


# --- Задача 2: команды REST API, валидация -----------------------------------

def test_validate_params_ranges():
    ok = scheduler.validate_params("single", 1, 0)
    assert ok == {"measure_s": 1, "pause_s": 0}
    assert scheduler.validate_params("cycle", 86400, 86400, cycles=5)
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("unknown", 10, 0)
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("single", 0, 0)        # T < 1
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("single", 86401, 0)     # T > 86 400
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("cycle", 10, -1)        # P < 0
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("cycle", 10, 86401)    # P > 86 400
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("cycle", 10, 0, cycles=0)


def test_validate_params_type():
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("single", 1.5, 0)      # нецелое T
    with pytest.raises(scheduler.SchedulerError):
        scheduler.validate_params("single", True, 0)     # bool — не число


def test_start_invalid_mode_rejected(tmp_path):
    sch, clicks, local = make_scheduler(tmp_path)
    with pytest.raises(scheduler.SchedulerError):
        sch.command_start("once", 10)
    assert not sch.command_status()["active"]
    local.close()


# --- Задача 3: блокировки ----------------------------------------------------

def test_double_start_blocked(tmp_path):
    """Повторный «Старт» при активном замере — SchedulerError."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("continuous", measure_s=3600)
    with pytest.raises(scheduler.SchedulerError) as excinfo:
        sch.command_start("single", measure_s=10)
    assert "заблокирован" in str(excinfo.value)
    sch.command_stop()
    assert wait_for(lambda: not sch.command_status()["active"])
    local.close()


def test_stop_when_idle_rejected(tmp_path):
    """«Стоп» без активного замера — SchedulerError."""
    sch, clicks, local = make_scheduler(tmp_path)
    with pytest.raises(scheduler.SchedulerError):
        sch.command_stop()
    local.close()


def test_stop_during_cycle_pause(tmp_path):
    """«Стоп» во время паузы цикла останавливает всё (раздел 4.4)."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("cycle", measure_s=1, pause_s=5, cycles=3)
    assert wait_for(lambda: sch.command_status()["phase"] == "pause")
    sch.command_stop()
    assert wait_for(lambda: not sch.command_status()["active"])
    # пауза не должна была дойти до конца: циклов меньше трёх
    assert sch.command_status()["cycle_count"] < 3
    local.close()


def test_restart_after_stop_allowed(tmp_path):
    """После «Стоп» новый «Старт» разрешён (замер не активен)."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("single", measure_s=1)
    assert wait_for(lambda: not sch.command_status()["active"])
    sch.command_start("single", measure_s=1)      # второй запуск ок
    assert wait_for(lambda: not sch.command_status()["active"])
    assert len(session_rows(local)) == 2
    local.close()


# --- Задача 4: индикация на панели -------------------------------------------

def test_status_fields_for_panel(tmp_path):
    """command_status: режим, фаза, остаток, счётчик циклов."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("cycle", measure_s=2, pause_s=1, cycles=5)
    assert wait_for(lambda: sch.command_status()["phase"] == "measure")
    st = sch.command_status()
    assert st["active"] and st["mode"] == "cycle"
    assert st["measure_s"] == 2 and st["pause_s"] == 1
    assert st["remain_s"] is not None and st["remain_s"] <= 2
    assert st["cycles"] == 5
    sch.command_stop()
    assert wait_for(lambda: not sch.command_status()["active"])
    assert sch.command_status()["phase"] == "idle"
    local.close()


def test_status_pause_phase_and_remain(tmp_path):
    """Фаза паузы и остаток паузы видны оператору (задача 4).

    Пауза — между замерами цикла (после последнего замера паузы нет:
    «количество циклов задаётся либо до нажатия Стоп», таблица 7)."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("cycle", measure_s=1, pause_s=3, cycles=3)
    assert wait_for(lambda: sch.command_status()["phase"] == "pause")
    st = sch.command_status()
    assert st["phase"] == "pause" and 0 < st["remain_s"] <= 3
    sch.command_stop()
    assert wait_for(lambda: not sch.command_status()["active"])
    local.close()


def test_no_pause_after_last_cycle(tmp_path):
    """Последний замер цикла: паузы после него нет — режим завершён."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("cycle", measure_s=1, pause_s=5, cycles=1)
    assert wait_for(lambda: not sch.command_status()["active"], timeout=8)
    # пауза 5 с не отработана: режим завершился сразу после замера
    st = sch.command_status()
    assert st["cycle_count"] == 1
    local.close()


# --- Задача 5: восстановление после перезапуска -------------------------------

def test_recover_unfinished_sessions(tmp_path):
    """Незакрытые сессии закрываются с пометкой при новом старте."""
    sch, clicks, local = make_scheduler(tmp_path)
    orphan = local.add_session("continuous", 3600, 0)
    closed = sch.recover_unfinished()
    assert closed == [orphan]
    rows = session_rows(local)
    assert rows[0][1] is not None            # stopped_at заполнен
    assert "перезапуск" in (rows[0][5] or "")
    local.close()


def test_recover_no_unfinished_noop(tmp_path):
    """Нечего закрывать — пусто и без ошибок."""
    sch, clicks, local = make_scheduler(tmp_path)
    local.add_session("single", 10, 0)
    local.finish_session(1)
    assert sch.recover_unfinished() == []
    local.close()


def test_finished_session_cannot_close_twice(tmp_path):
    local = local_db.LocalDB(str(tmp_path / "r.db"))
    local.init_schema()
    sid = local.add_session("single", 10, 0)
    local.finish_session(sid)
    with pytest.raises(local_db.LocalDBError):
        local.finish_session(sid)
    local.close()


# --- Отказы и устойчивость (NFR-03) ------------------------------------------

def test_click_failure_logged_not_fatal(tmp_path):
    """Клик «Старт» не выполнен (окно не найдено): событие ERROR, режим идёт."""
    sch, clicks, local = make_scheduler(tmp_path)
    clicks.fail_start = True
    sch.command_start("single", measure_s=1)
    assert wait_for(lambda: not sch.command_status()["active"])
    events = event_rows(local)
    assert any(e[0] == "ERROR" and "клик «Старт»" in e[2] for e in events)
    assert not sch.command_status()["active"]
    local.close()


def test_local_db_failure_does_not_break_scheduler(tmp_path):
    """Отказ резерва: режим выполняется, ошибки — в журнале приложения."""
    class Broken:
        def add_session(self, *a, **k):
            raise local_db.LocalDBError("повреждена")
        add_event = add_session
        finish_session = add_session
        close_unfinished_sessions = add_session
    s = {"scheduler_tick_s": "0.005", "snapshot_interval_s": "2"}
    clicks = FakeClicks()
    sch = scheduler.Scheduler(s, local=Broken(),
                             click_start=clicks.click_start,
                             click_stop=clicks.click_stop)
    sch.command_start("single", measure_s=1)
    assert wait_for(lambda: not sch.command_status()["active"])
    assert clicks.starts >= 1 and clicks.stops >= 1


def test_scheduler_stop_closes_active_session(tmp_path):
    """Остановка приложения закрывает активную сессию с пометкой."""
    sch, clicks, local = make_scheduler(tmp_path)
    sch.command_start("continuous", measure_s=3600)
    assert wait_for(lambda: sch.command_status()["phase"] == "measure")
    sch.stop()
    assert wait_for(lambda: not sch.command_status()["active"], timeout=8)
    rows = session_rows(local)
    assert len(rows) == 1 and rows[0][1] is not None
    assert "остановка приложения" in (rows[0][5] or "")
    local.close()


# --- Интеграция с webapp (REST API этапа 6) ----------------------------------

def test_api_scheduler_endpoints(tmp_path, client):
    """/api/scheduler/status и /api/scheduler/start|stop — задачи 2 и 4."""
    sch, clicks, local = make_scheduler(tmp_path)
    import webapp
    webapp._scheduler = sch
    try:
        st = client.get("/api/scheduler/status").json()
        assert st["active"] is False
        resp = client.post("/api/scheduler/start", json={
            "mode": "single", "measure_s": 1})
        assert resp.status_code == 200
        assert wait_for(lambda: not client.get(
            "/api/scheduler/status").json()["active"])
        resp = client.post("/api/scheduler/start", json={
            "mode": "bad", "measure_s": 1})
        assert resp.status_code == 422
    finally:
        sch.stop()
        local.close()


def test_api_scheduler_start_invalid_params(tmp_path, client):
    """/api/scheduler/start: T вне диапазона — 422 с сообщением."""
    sch, clicks, local = make_scheduler(tmp_path)
    import webapp
    webapp._scheduler = sch
    try:
        resp = client.post("/api/scheduler/start", json={
            "mode": "single", "measure_s": 100000})
        assert resp.status_code == 422
        assert "T вне диапазона" in resp.json()["detail"]
        resp = client.post("/api/scheduler/start", json={
            "mode": "single", "measure_s": "abc"})
        assert resp.status_code == 422
    finally:
        sch.stop()
        local.close()


# --- Автозапуск из settings.cfg (задача 5) ------------------------------------

def test_autostart_disabled_by_default(tmp_path):
    """scheduler_autostart=0 (умолчание): ничего не запускается само."""
    sch, clicks, local = make_scheduler(tmp_path)
    import webapp
    saved = webapp._scheduler
    webapp._scheduler = sch
    try:
        s = dict(sch.settings)
        assert webapp.config_loader.get_bool(
            s, "scheduler_autostart", False) is False
        webapp._scheduler_autostart(sch)      # выключен — ничего не делает
        assert sch.command_status()["active"] is False
    finally:
        webapp._scheduler = saved
        sch.stop()
        local.close()


def test_autostart_enabled_starts_mode(tmp_path):
    """scheduler_autostart=1: default_mode запускается при старте."""
    s = {"scheduler_tick_s": "0.005", "snapshot_interval_s": "2",
         "scheduler_autostart": "1", "default_mode": "single",
         "default_measure_s": "1", "default_pause_s": "0"}
    local = local_db.LocalDB(str(tmp_path / "auto.db"))
    local.init_schema()
    clicks = FakeClicks()
    sch = scheduler.Scheduler(s, local=local,
                              click_start=clicks.click_start,
                              click_stop=clicks.click_stop)
    import webapp
    saved, saved_s = webapp._scheduler, webapp.settings
    webapp._scheduler = sch
    webapp.settings = dict(s)          # ensure_settings вернёт их
    try:
        webapp._scheduler_autostart(sch)
        assert wait_for(lambda: not sch.command_status()["active"])
        assert clicks.starts >= 1
        assert len(session_rows(local)) == 1
    finally:
        webapp._scheduler = saved
        webapp.settings = saved_s
        sch.stop()
        local.close()


def test_autostart_bad_mode_logged_not_fatal(tmp_path):
    """Неверный default_mode: ошибка в журнале, приложение работает."""
    s = {"scheduler_autostart": "1", "default_mode": "broken",
         "default_measure_s": "1"}
    local = local_db.LocalDB(str(tmp_path / "bad.db"))
    local.init_schema()
    clicks = FakeClicks()
    sch = scheduler.Scheduler(s, local=local,
                              click_start=clicks.click_start,
                              click_stop=clicks.click_stop)
    import webapp
    saved, saved_s = webapp._scheduler, webapp.settings
    webapp._scheduler = sch
    webapp.settings = dict(s)          # неверный default_mode в настройках
    try:
        webapp._scheduler_autostart(sch)      # ошибка — только в журнал
        assert sch.command_status()["active"] is False
    finally:
        webapp._scheduler = saved
        webapp.settings = saved_s
        sch.stop()
        local.close()


# --- Переименование файлов данных перед стартом замера ------------------------

def test_rotation_called_before_start_click(tmp_path, monkeypatch):
    """Перед каждым кликом «Старт» файлы данных переименовываются."""
    import file_watcher
    calls = []

    def fake_rotate(settings):
        calls.append(list(settings))
        return [{"old": "a.dat", "new": "a_20261227_1530.dat",
                  "name": "a_20261227_1530.dat"}]

    monkeypatch.setattr(file_watcher, "rotate_data_files", fake_rotate)
    sch, clicks, local = make_scheduler(tmp_path)
    try:
        sch.command_start("single", measure_s=1)
        assert wait_for(lambda: not sch.command_status()["active"])
        assert calls                       # ротация выполнена до клика
        assert clicks.starts >= 1
        events = event_rows(local)
        assert any("переименовано файлов: 1" in r[2] for r in events)
    finally:
        local.close()


def test_rotation_disabled_by_key(tmp_path, monkeypatch):
    """rotate_files_on_start=0 — файлы не переименовываются."""
    import file_watcher
    calls = []
    monkeypatch.setattr(file_watcher, "rotate_data_files",
                        lambda settings: calls.append(1) or [])
    sch, clicks, local = make_scheduler(tmp_path, rotate_files_on_start="0")
    try:
        sch.command_start("single", measure_s=1)
        assert wait_for(lambda: not sch.command_status()["active"])
        assert calls == []                  # ротация выключена
        assert clicks.starts >= 1           # замер при этом идёт
    finally:
        local.close()


def test_rotation_failure_does_not_block_start(tmp_path, monkeypatch):
    """Сбой ротации — событие ERROR, замер всё равно стартует (NFR-03)."""
    import file_watcher

    def broken_rotate(settings):
        raise RuntimeError("файл занят")

    monkeypatch.setattr(file_watcher, "rotate_data_files", broken_rotate)
    sch, clicks, local = make_scheduler(tmp_path)
    try:
        sch.command_start("single", measure_s=1)
        assert wait_for(lambda: not sch.command_status()["active"])
        assert clicks.starts >= 1
        events = event_rows(local)
        assert any("переименование файлов перед стартом не выполнено" in r[2]
                   for r in events)
    finally:
        local.close()
