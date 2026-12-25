"""Тесты local_db — план v1.1, задачи 7.6–7.8 (локальный резерв SQLite).

Без MySQL и сети: проверяются схема, WAL, потокобезопасность,
запись событий и курсоры синхронизации — основа команды перезаписи.
"""
import threading

import pytest

import local_db


@pytest.fixture()
def local(tmp_path):
    """Резервная база во временном каталоге."""
    base = local_db.LocalDB(str(tmp_path / "vch325_local.db"))
    base.init_schema()
    yield base
    base.close()


def test_init_creates_file_with_wal(tmp_path, local):
    """Задача 7.6: файл создаётся, режим журнала — WAL."""
    import sqlite3
    assert local.journal_mode().lower() == "wal"
    probe = sqlite3.connect(str(tmp_path / "vch325_local.db"))
    tables = {row[0] for row in probe.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    probe.close()
    expected = set(local_db.SYNC_TABLES) | {"vch325_sync_state"}
    assert expected <= tables
    assert local_db.TABLE_COLUMNS["vch325_events"] == (
        "session_id", "ts", "level", "source", "message")


def test_add_event_and_recent(local):
    """События пишутся и читаются обратно (журнал на панели)."""
    rowid = local.add_event("INFO", "webapp", "запуск приложения")
    assert rowid > 0
    local.add_event("WARN", "db", "MySQL недоступна")
    events = local.recent_events(limit=10)
    assert len(events) == 2
    assert events[0]["message"] == "MySQL недоступна"  # новые — сверху
    assert events[0]["level"] == "WARN"
    assert events[1]["ts"]  # отметка времени заполнена


def test_add_session_and_screenshot(local):
    """Сессии и скрины учитываются (для этапов 4–6)."""
    session_id = local.add_session("cycle", 60, 30, operator="Иванов")
    assert session_id > 0
    scr_id = local.add_screenshot(session_id, "window", r".\screens\a.png")
    assert scr_id > 0
    assert local.stats()["vch325_sessions"] == 1
    assert local.stats()["vch325_screenshots"] == 1


def test_insert_many_batch(local):
    """Батч-запись: одна транзакция на список строк."""
    rows = [(None, "2026-12-26 10:00:00", "INFO", "t", f"событие {i}")
            for i in range(500)]
    n = local.insert_many("vch325_events", rows)
    assert n == 500
    assert local.count("vch325_events") == 500


def test_insert_many_rejects_unknown_table(local):
    with pytest.raises(local_db.LocalDBError):
        local.insert_many("no_such_table", [(1,)])


def test_fetch_from_and_sync_cursor(local):
    """Задача 7.7 (основа): fetch_from возвращает rowid первым столбцом."""
    for i in range(7):
        local.add_event("INFO", "t", f"m{i}")
    rows = local.fetch_from("vch325_events", 0, 3)
    assert [r[0] for r in rows] == [1, 2, 3]
    assert rows[0][1] is None            # session_id
    assert rows[0][3] == "INFO"          # level
    assert rows[0][5] == "m0"             # message
    rest = local.fetch_from("vch325_events", 3, 100)
    assert len(rest) == 4
    # курсор стартует с 0 и двигается только вперёд
    assert local.sync_cursor("vch325_events") == 0
    local.mark_synced("vch325_events", 5)
    assert local.sync_cursor("vch325_events") == 5
    local.mark_synced("vch325_events", 3)   # назад не откатывается
    assert local.sync_cursor("vch325_events") == 5
    assert local.unsynced_count("vch325_events") == 2
    local.mark_synced("vch325_events", local.max_rowid("vch325_events"))
    assert local.unsynced_count("vch325_events") == 0


def test_cursor_zero_for_fresh_table(local):
    """Курсор отсутствующей таблицы — 0 (таблицы создаются по требованию)."""
    assert local.sync_cursor("vch325_samples") == 0
    assert local.max_rowid("vch325_samples") == 0


def test_concurrent_writes_serialized(local):
    """Задача 7.6: запись из нескольких потоков не теряет строки и не падает."""
    errors = []

    def writer(thread_no: int) -> None:
        try:
            for i in range(50):
                local.add_event("INFO", "thread", f"поток {thread_no} событие {i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert local.count("vch325_events") == 200


def test_open_local_db_respects_settings(tmp_path):
    """Задача 7.8: путь и ключ sqlite_enabled из настроек."""
    import config_loader
    s = dict(config_loader.DEFAULTS)
    s["sqlite_path"] = str(tmp_path / "reserve.db")
    base = local_db.open_local_db(s)
    assert base is not None
    assert base.path.endswith("reserve.db")
    base.add_event("INFO", "test", "ok")
    assert base.count("vch325_events") == 1
    base.close()
    # выключенный резерв не открывается
    s["sqlite_enabled"] = "0"
    assert local_db.open_local_db(s) is None


def test_open_local_db_error_message(tmp_path):
    """Ошибка открытия объясняется текстом LocalDBError."""
    import config_loader
    s = dict(config_loader.DEFAULTS)
    s["sqlite_path"] = str(tmp_path)        # каталог вместо файла
    (tmp_path / "dir").mkdir()
    s["sqlite_path"] = str(tmp_path / "dir")
    with pytest.raises(local_db.LocalDBError):
        local_db.open_local_db(s)
