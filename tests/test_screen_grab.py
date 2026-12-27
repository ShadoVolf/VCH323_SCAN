"""Тесты захвата скринов — этап 4 (раздел 9.5, таблица 18).

Захват подменяется функцией capture_fn (как бэкенд этапа 3): таймер,
имена файлов, подпапки по датам, учёт в vch325_screenshots и кнопка
«снять сейчас» проверяются без Windows и без окна ПО VCH325.
"""
import logging
import time
from pathlib import Path

import local_db
import screen_grab


def _settings(tmp_path: Path, interval: str = "60", ocr: str = "0") -> dict:
    return {"screenshot_interval_s": interval,
            "screenshot_ocr": ocr,
            "screens_dir": str(tmp_path / "screens")}


def _fake_capture(tmp_path: Path):
    """Функция захвата: пишет маленький PNG-подобный файл и возвращает путь."""
    def capture(out_path: str) -> str:
        Path(out_path).write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return out_path
    return capture


# --- Задачи 1–3: один снимок, имена, учёт -----------------------------------

def test_capture_once_creates_dated_file(tmp_path):
    """Задачи 1–2: файл по времени в подпапке по дате; каталог создаётся."""
    grab = screen_grab.ScreenGrab(_settings(tmp_path),
                                 capture_fn=_fake_capture(tmp_path))
    info = grab.capture_once()
    out = grab.screens_dir / Path(info["path"])          # rel -> абсолютный
    assert out.parent.parent == Path(grab.screens_dir)
    # подпапка по дате + имя по времени
    assert out.parent.name == time.strftime("%Y-%m-%d")
    assert out.name.startswith("vch325_") and out.name.endswith(".png")
    assert out.is_file()
    assert info["url"] == f"/screens/{info['path']}"
    assert info["size"] > 0


def test_capture_once_registers_in_local_db(tmp_path):
    """Задача 3: скрин регистрируется в vch325_screenshots с активной сессией."""
    settings = {"sqlite_enabled": "1",
                "sqlite_path": str(tmp_path / "local.db"),
                "screenshot_interval_s": "60",
                "screens_dir": str(tmp_path / "screens")}
    local = local_db.open_local_db(settings)
    grab = screen_grab.ScreenGrab(settings,
                                  capture_fn=_fake_capture(tmp_path),
                                  local=local,
                                  session_provider=lambda: 42)
    grab.capture_once()
    shots = local.recent_screenshots(10)
    assert len(shots) == 1
    assert shots[0]["session_id"] == 42
    assert shots[0]["kind"] == "window"
    assert shots[0]["path"] == grab.last["path"]
    assert shots[0]["ts"]


def test_capture_without_local_db_still_saves_file(tmp_path):
    """Учёт недоступен — PNG всё равно сохраняется (NFR-03)."""
    class BrokenDB:
        def add_screenshot(self, *a, **k):
            raise local_db.LocalDBError("резерв недоступен")

    grab = screen_grab.ScreenGrab(_settings(tmp_path),
                                  capture_fn=_fake_capture(tmp_path),
                                  local=BrokenDB())
    info = grab.capture_once()
    assert Path(grab.screens_dir, info["path"]).is_file()


def test_capture_error_wrapped(tmp_path):
    """Ошибка захвата — ScreenGrabError с причиной; счётчик ошибок растёт."""
    def broken(out_path: str) -> str:
        raise RuntimeError("окно не найдено")

    grab = screen_grab.ScreenGrab(_settings(tmp_path), capture_fn=broken)
    try:
        grab.capture_once()
        raise AssertionError("ожидалась ScreenGrabError")
    except screen_grab.ScreenGrabError as exc:
        assert "окно не найдено" in str(exc)


# --- Задача 1: таймер -------------------------------------------------------

def test_timer_captures_periodically(tmp_path):
    """Задача 1: нить снимает с интервалом; stop() останавливает."""
    grab = screen_grab.ScreenGrab(_settings(tmp_path, interval="1"),
                                  capture_fn=_fake_capture(tmp_path))
    grab.interval_s = 0.05                # ускоряем тест
    grab.start()
    assert grab.running
    deadline = time.time() + 2.0
    while grab.captured < 2 and time.time() < deadline:
        time.sleep(0.02)
    grab.stop()
    assert not grab.running
    assert grab.captured >= 2
    # после stop() новых снимков нет
    count = grab.captured
    time.sleep(0.15)
    assert grab.captured == count


def test_timer_disabled_by_zero_interval(tmp_path):
    """interval=0 — захват выключен, нить не запускается."""
    grab = screen_grab.ScreenGrab(_settings(tmp_path, interval="0"),
                                 capture_fn=_fake_capture(tmp_path))
    grab.start()
    assert not grab.running
    assert grab.captured == 0


def test_timer_survives_capture_errors(tmp_path):
    """Ошибки захвата не прерывают цикл (NFR-03) — снимки после сбоя."""
    calls = {"n": 0}

    def flaky(out_path: str) -> str:
        calls["n"] += 1
        if calls["n"] % 2:
            raise RuntimeError("нет окна")
        Path(out_path).write_bytes(b"png")
        return out_path

    grab = screen_grab.ScreenGrab(_settings(tmp_path), capture_fn=flaky)
    grab.interval_s = 0.05
    grab.start()
    deadline = time.time() + 2.0
    while grab.captured < 2 and time.time() < deadline:
        time.sleep(0.02)
    grab.stop()
    assert grab.captured >= 2 and grab.failed >= 2


# --- Задача 5: опция OCR ------------------------------------------------------

def test_ocr_option_off_by_default_and_warning_when_on(tmp_path, caplog):
    """Задача 5: OCR выключен по умолчанию; при включении — пояснение в журнале."""
    with caplog.at_level(logging.WARNING, logger="vch325.screen_grab"):
        grab_off = screen_grab.ScreenGrab(_settings(tmp_path, ocr="0"))
        assert grab_off.ocr_enabled is False
        grab_on = screen_grab.ScreenGrab(_settings(tmp_path, ocr="1"))
        assert grab_on.ocr_enabled is True
        grab_on.interval_s = 0          # не запускаем нить
        grab_on.start()
    assert any("CSV" in r.message for r in caplog.records)


# --- Блоб скрина в MySQL при доступности ---------------------------------------

def test_capture_once_stores_blob_in_mysql(tmp_path, monkeypatch):
    """PNG-блоб пишется в MySQL (db.store_screenshot_blob) с теми же данными."""
    import db
    stored = {}

    def fake_store(settings, session_id, ts, kind, path, png):
        stored.update(session_id=session_id, ts=ts, kind=kind,
                      path=path, png=png, settings=settings)
        return True

    monkeypatch.setattr(db, "store_screenshot_blob", fake_store)
    settings = {"screenshot_interval_s": "60",
                "screens_dir": str(tmp_path / "screens")}
    grab = screen_grab.ScreenGrab(settings,
                                  capture_fn=_fake_capture(tmp_path),
                                  session_provider=lambda: 5)
    info = grab.capture_once()
    assert info["in_db"] is True
    assert stored["session_id"] == 5
    assert stored["kind"] == "window"
    assert stored["path"] == info["path"]
    assert stored["png"] == b"\x89PNG\r\n\x1a\nfake"
    assert stored["settings"] is settings or stored["settings"] == settings


def test_capture_once_mysql_failure_leaves_local_file(tmp_path, monkeypatch):
    """MySQL недоступна — in_db=False, PNG остаётся локально (NFR-03)."""
    import db
    monkeypatch.setattr(db, "store_screenshot_blob",
                        lambda *a, **k: False)
    grab = screen_grab.ScreenGrab(_settings(tmp_path),
                                 capture_fn=_fake_capture(tmp_path))
    info = grab.capture_once()
    assert info["in_db"] is False
    assert Path(grab.screens_dir, info["path"]).is_file()
