"""Тесты срезов данных измерения — каждые measurement_interval_s.

Каналы читаются из txt_dir (последний отсчёт, среднее последних 100,
всего), статус окна ПО — подменяемым поставщиком; строка пишется в
таблицу vch325_measurement_snapshots резерва всегда, в MySQL — через
подменяемую db.store_measurement_snapshot (без сервера в тестах).
"""
import time
from pathlib import Path

import local_db
import measure_snap


def _settings(tmp_path: Path, interval: str = "300") -> dict:
    return {"measurement_interval_s": interval,
            "txt_dir": str(tmp_path / "txt"),
            "data_dir": str(tmp_path / "data")}


def _channel_file(tmp_path: Path, name: str, values) -> Path:
    txt_dir = tmp_path / "txt"
    txt_dir.mkdir(exist_ok=True)
    path = txt_dir / name
    path.write_text("\n".join(str(v) for v in values) + "\n")
    return path


# --- Один срез: каналы, статус, строка таблицы -------------------------------

def test_channel_stats_last_mean_count(tmp_path):
    """Канал: последний отсчёт, среднее последних 100, всего отсчётов."""
    path = _channel_file(tmp_path, "251226ch0.txt", list(range(1, 251)))
    stats = measure_snap.channel_stats(path)
    assert stats["last"] == 250.0
    assert stats["count"] == 250
    assert stats["mean"] == sum(range(151, 251)) / 100


def test_channel_stats_none_for_missing_or_broken(tmp_path):
    """Нет файла или пустой — None: канал в срезе остаётся NULL."""
    assert measure_snap.channel_stats(None) is None
    empty = _channel_file(tmp_path, "empty.txt", [])
    empty.write_text("")
    assert measure_snap.channel_stats(empty) is None


def test_latest_channel_file_by_mtime(tmp_path):
    """Из двух файлов канала берётся изменённый последним."""
    _channel_file(tmp_path, "251226ch0.txt", [1, 2])
    second = _channel_file(tmp_path, "271227ch0.txt", [3, 4])
    from datetime import datetime, timedelta
    stamp = time.mktime((datetime.now() + timedelta(seconds=10)).timetuple())
    import os
    os.utime(second, (stamp, stamp))
    assert measure_snap.latest_channel_file(
        tmp_path / "txt", "ch0.txt") == second


def test_snapshot_once_writes_row_with_channels_and_status(tmp_path,
                                                           monkeypatch):
    """Срез: каналы + статус окна + активная сессия — строка таблицы."""
    _channel_file(tmp_path, "251226ch0.txt", [10.0, 11.0, 12.0])
    _channel_file(tmp_path, "251226ch1.txt", [5.0, 6.0])
    local = local_db.open_local_db(
        {"sqlite_enabled": "1", "sqlite_path": str(tmp_path / "local.db")})
    stored = {}

    def fake_store(settings, row, sqlite_rowid):
        stored["row"] = tuple(row)
        stored["sqlite_rowid"] = sqlite_rowid
        return True

    import db
    monkeypatch.setattr(db, "store_measurement_snapshot", fake_store)
    snap = measure_snap.MeasureSnapshot(
        _settings(tmp_path), local=local,
        session_provider=lambda: 7,
        status_provider=lambda: {"running": True, "elapsed_s": 42})
    info = snap.snapshot_once()
    assert info["ch0_last"] == 12.0 and info["ch0_count"] == 3
    assert info["ch1_last"] == 6.0 and info["ch1_count"] == 2
    assert info["vch_running"] == 1 and info["vch_elapsed_s"] == 42
    assert info["in_db"] is True and snap.in_db == 1
    row = local.last_measurement_snapshot()
    assert row["session_id"] == 7
    assert row["ch0_last"] == 12.0 and row["ch0_mean"] == 11.0
    assert row["ch1_count"] == 2 and row["vch_running"] == 1
    # прямая запись в MySQL передаёт строку с ключом резерва (без дублей
    # при последующей перезаписи db_sync)
    assert stored["row"][2:4] == (12.0, 11.0)
    assert stored["sqlite_rowid"] is not None
    local.close()


def test_snapshot_without_channels_and_status_writes_nulls(tmp_path,
                                                           monkeypatch):
    """Файлов нет, окно не читается — срез пишется с NULL (история таймера)."""
    (tmp_path / "txt").mkdir()
    local = local_db.open_local_db(
        {"sqlite_enabled": "1", "sqlite_path": str(tmp_path / "local.db")})
    import db
    monkeypatch.setattr(db, "store_measurement_snapshot",
                        lambda s, row, rid: False)
    snap = measure_snap.MeasureSnapshot(
        _settings(tmp_path), local=local, session_provider=lambda: None,
        status_provider=lambda: None)
    info = snap.snapshot_once()
    assert info["ch0_last"] is None and info["ch1_count"] is None
    assert info["vch_running"] is None
    row = local.last_measurement_snapshot()
    assert row["ch0_last"] is None and row["vch_running"] is None
    local.close()


def test_snapshot_local_error_wrapped(tmp_path, monkeypatch):
    """Отказ резерва — MeasureSnapshotError (таймер продолжит)."""
    class Broken:
        def insert_many(self, *a, **k):
            raise local_db.LocalDBError("резерв недоступен")

        def max_rowid(self, *a, **k):
            return 1

    snap = measure_snap.MeasureSnapshot(
        _settings(tmp_path), local=Broken(),
        session_provider=lambda: None)
    try:
        snap.snapshot_once()
        raise AssertionError("ожидалась MeasureSnapshotError")
    except measure_snap.MeasureSnapshotError as exc:
        assert "резерв" in str(exc)


# --- Таймер -------------------------------------------------------------------

def test_timer_disabled_by_zero_interval(tmp_path):
    """interval=0 — срезы выключены, нить не запускается."""
    snap = measure_snap.MeasureSnapshot(_settings(tmp_path, interval="0"),
                                        local=None)
    snap.start()
    assert not snap.running
    assert snap.written == 0


def test_timer_takes_snapshots_periodically(tmp_path, monkeypatch):
    """Нить пишет срезы с интервалом; stop() останавливает."""
    local = local_db.open_local_db(
        {"sqlite_enabled": "1", "sqlite_path": str(tmp_path / "local.db")})
    import db
    monkeypatch.setattr(db, "store_measurement_snapshot",
                        lambda s, row, rid: False)
    snap = measure_snap.MeasureSnapshot(
        _settings(tmp_path, interval="1"), local=local)
    snap.interval_s = 0.05                   # ускоряем тест
    snap.start()
    assert snap.running
    deadline = time.time() + 2.0
    while snap.written < 2 and time.time() < deadline:
        time.sleep(0.02)
    snap.stop()
    assert not snap.running
    assert snap.written >= 2
    count = local.count("vch325_measurement_snapshots")
    assert count == snap.written
    local.close()


def test_effective_txt_dir_falls_back_to_data_dir(tmp_path):
    """txt_dir пуст — файлы каналов ищутся в data_dir (совместимость)."""
    snap = measure_snap.MeasureSnapshot(
        {"measurement_interval_s": "300", "data_dir": str(tmp_path)},
        local=None)
    assert str(snap.txt_dir) == str(tmp_path)
