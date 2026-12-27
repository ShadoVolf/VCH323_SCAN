"""Тесты db.check_connection — этап 1, задача 4 (раздел 9.2 плана).

Без MySQL-сервера: не настроенная БД и недоступная БД проверяются
по реакции (сообщение, а не исключение).
"""
import socket

import config_loader
import db


def _closed_port() -> int:
    """Порт, на котором гарантированно никто не слушает."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_not_configured_reported_not_raised():
    s = dict(config_loader.DEFAULTS)
    ok, message = db.check_connection(s, use_cache=False)
    assert ok is False
    assert "не настроена" in message


def test_unreachable_reported_not_raised():
    s = dict(config_loader.DEFAULTS)
    s.update({"host": "127.0.0.1", "port": str(_closed_port()),
              "user": "u", "password": "p"})
    ok, message = db.check_connection(s, timeout_s=1.0, use_cache=False)
    assert ok is False
    assert "недоступна" in message


def test_cache_prevents_repeat_probe(monkeypatch):
    """Второй вызов в пределах TTL берёт результат из кэша.

    Кэш подменяется на чистый — тест не загрязняет общее состояние
    (модульный кэш живёт всё время процесса pytest).
    """
    calls = {"n": 0}

    def fake_probe(settings, timeout_s):
        calls["n"] += 1
        return True, "подключение установлено"

    monkeypatch.setattr(db, "_probe", fake_probe)
    monkeypatch.setattr(db, "_cache", {"ts": 0.0, "ok": False, "message": ""})
    s = dict(config_loader.DEFAULTS)
    assert db.check_connection(s) == (True, "подключение установлено")
    assert db.check_connection(s) == (True, "подключение установлено")
    assert calls["n"] == 1


# --- План v1.1: класс MySQL и команда перезаписи (задачи 7.6–7.7) ---------

import pytest

import local_db


class FakeMySQL:
    """Учёт вызовов вместо реального сервера MySQL."""

    def __init__(self):
        self.inserted = []
        self.replaced = []

    def insert_many(self, table, columns, rows):
        self.inserted.append((table, list(columns), list(rows)))
        return len(rows)

    def replace_many(self, table, columns, rows):
        self.replaced.append((table, list(columns), list(rows)))
        return len(rows)

    def close(self):
        pass


@pytest.fixture()
def local(tmp_path):
    base = local_db.LocalDB(str(tmp_path / "reserve.db"))
    base.init_schema()
    yield base
    base.close()


def test_schema_statements_from_tools_file():
    """Схема из tools/create_tables.sql разбирается на корректные операторы."""
    with open(db.SCHEMA_FILE, encoding="utf-8") as fh:
        stmts = db.statements_from_sql(fh.read())
    assert len(stmts) >= 12
    assert "CREATE DATABASE" in stmts[0].upper()
    assert any(s.upper().startswith("USE") for s in stmts)
    assert sum("sqlite_rowid" in s for s in stmts) == 12  # 12 таблиц данных (v1.2 + план настройки: + skdo_results, fsh_results, measurements, measurement_snapshots)
    assert any("пользователи" in s for s in stmts)


def test_connect_unavailable_message():
    """Недоступный сервер: понятное сообщение, данные в резерве не теряются."""
    s = dict(config_loader.DEFAULTS)
    s.update({"host": "127.0.0.1", "port": str(_closed_port()),
              "user": "u", "password": "p"})
    my = db.MySQL(s)
    with pytest.raises(db.MySQLUnavailableError) as excinfo:
        my.connect(retries=2, timeout_s=1.0)
    text = str(excinfo.value)
    assert "settings.cfg" in text
    assert "db_sync.py" in text
    assert "резерве" in text


def test_sync_incremental_pushes_and_advances(local):
    """Задача 7.7: инкрементальная перезапись — только новые строки, батчами."""
    fake = FakeMySQL()
    for i in range(5):
        local.add_event("INFO", "t", f"m{i}")
    report = db.sync_from_sqlite(local, fake, batch=2)
    assert report["mode"] == "incremental"
    assert report["total_pushed"] == 5
    assert sum(len(call[2]) for call in fake.inserted) == 5
    assert local.sync_cursor("vch325_events") == 5
    # повторная перезапись: новых строк нет
    report2 = db.sync_from_sqlite(local, fake, batch=2)
    assert report2["total_pushed"] == 0


def test_sync_full_replaces_everything(local):
    """Задача 7.7: --full переносит все строки через REPLACE INTO."""
    fake = FakeMySQL()
    for i in range(3):
        local.add_event("INFO", "t", f"m{i}")
    local.add_session("single", 60, 0)
    report = db.sync_from_sqlite(local, fake, batch=10, full=True)
    assert report["mode"] == "full"
    assert report["total_pushed"] == 4
    assert sum(len(call[2]) for call in fake.replaced) == 4
    assert fake.inserted == []
    assert local.sync_cursor("vch325_events") == 3
    # полная перезапись повторяема: REPLACE снова переносит все строки
    report2 = db.sync_from_sqlite(local, fake, batch=10, full=True)
    assert report2["total_pushed"] == 4


def test_sync_columns_start_with_sqlite_rowid(local):
    """Уникальный ключ sqlite_rowid — первый столбец переноса (защита от дублей)."""
    fake = FakeMySQL()
    local.add_event("INFO", "t", "x")
    db.sync_from_sqlite(local, fake, batch=10)
    table, columns, rows = fake.inserted[0]
    assert table == "vch325_events"
    assert columns[0] == "sqlite_rowid"
    assert rows[0][0] == 1


# --- Скрины-блобы и срезы данных измерения (запись при доступности) ----------

class FakeBlobMySQL:
    """Фейковое подключение: insert/latest по учётным записям."""

    def __init__(self):
        self.blobs = []
        self.snapshots = []
        self.ensured = 0
        self.closed = False

    def connect(self, retries=3, timeout_s=5.0):
        pass

    def ensure_extra_tables(self):
        self.ensured += 1

    def insert_screenshot_blob(self, session_id, ts, kind, path, png):
        self.blobs.append((session_id, ts, kind, path, png))

    def latest_screenshot_blob(self):
        if not self.blobs:
            return None
        session_id, ts, kind, _path, png = self.blobs[-1]
        return {"ts": ts, "session_id": session_id, "png": png}

    def insert_measurement_snapshot(self, row, sqlite_rowid):
        self.snapshots.append((tuple(row), sqlite_rowid))

    def close(self):
        self.closed = True


def _ok_probe(settings, timeout_s):
    return True, "подключение установлено"


def test_store_screenshot_blob_writes_and_creates_tables(monkeypatch):
    """Блоб скрина: таблица создаётся (ensure_extra_tables) и строка пишется."""
    fake = FakeBlobMySQL()
    monkeypatch.setattr(db, "MySQL", lambda settings: fake)
    monkeypatch.setattr(db, "check_connection", lambda s, **k: (True, "ok"))
    ok = db.store_screenshot_blob({}, 3, "2026-12-27 10:00:00",
                                 "window", "2026-12-27/x.png", b"png-bytes")
    assert ok is True
    assert fake.ensured == 1
    assert fake.blobs == [(3, "2026-12-27 10:00:00", "window",
                          "2026-12-27/x.png", b"png-bytes")]
    assert fake.closed


def test_store_screenshot_blob_skips_when_mysql_down(monkeypatch):
    """MySQL недоступна — False, локальный PNG остаётся источником."""
    monkeypatch.setattr(db, "check_connection", lambda s, **k: (False, "недоступна"))
    assert db.store_screenshot_blob({}, None, "ts", "window", "p", b"png") is False


def test_store_measurement_snapshot_passes_row_and_rowid(monkeypatch):
    """Срез данных измерения: строка и ключ резерва передаются в MySQL."""
    fake = FakeBlobMySQL()
    monkeypatch.setattr(db, "MySQL", lambda settings: fake)
    monkeypatch.setattr(db, "check_connection", lambda s, **k: (True, "ok"))
    row = (7, "2026-12-27 10:05:00", 1.5, 1.4, 100,
           None, None, None, 1, 42)
    assert db.store_measurement_snapshot({}, row, 15) is True
    assert fake.snapshots == [(row, 15)]
    assert fake.ensured == 1


def test_fetch_latest_screenshot_blob_serves_latest(monkeypatch):
    """fetch_latest: последний блоб из MySQL; недоступна — None."""
    fake = FakeBlobMySQL()
    monkeypatch.setattr(db, "MySQL", lambda settings: fake)
    monkeypatch.setattr(db, "check_connection", lambda s, **k: (True, "ok"))
    assert db.fetch_latest_screenshot_blob({}) is None      # пусто — None
    db.store_screenshot_blob({}, 1, "2026-12-27 10:00:00",
                             "window", "a.png", b"png1")
    db.store_screenshot_blob({}, 2, "2026-12-27 10:01:00",
                             "window", "b.png", b"png2")
    blob = db.fetch_latest_screenshot_blob({})
    assert blob["png"] == b"png2" and blob["session_id"] == 2


def test_reset_cache_drops_cached_probe(monkeypatch):
    """reset_cache: следующая проверка идёт мимо кэша (после смены настроек)."""
    calls = {"n": 0}

    def fake_probe(settings, timeout_s):
        calls["n"] += 1
        return True, "ok"

    monkeypatch.setattr(db, "_probe", fake_probe)
    monkeypatch.setattr(db, "_cache", {"ts": 0.0, "ok": False, "message": ""})
    db.check_connection({})                  # первый вызов — зонд + кэш
    db.check_connection({})                  # второй — из кэша
    assert calls["n"] == 1
    db.reset_cache()
    db.check_connection({})                  # снова зонд
    assert calls["n"] == 2


def test_extra_tables_ddl_two_statements():
    """DDL дополнительных таблиц: два оператора CREATE TABLE IF NOT EXISTS."""
    stmts = db.statements_from_sql(db.EXTRA_TABLES_DDL)
    assert len(stmts) == 2
    assert all(s.upper().startswith("CREATE TABLE IF NOT EXISTS")
               for s in stmts)
    assert any("vch325_screenshot_blobs" in s for s in stmts)
    assert any("vch325_measurement_snapshots" in s for s in stmts)
    assert "MEDIUMBLOB" in db.EXTRA_TABLES_DDL
