"""Каркас pytest: путь к модулям приложения и общие фикстуры.

Приложение — плоский набор модулей без пакета (раздел 5.2 плана),
поэтому корень репозитория добавляется в sys.path.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402


@pytest.fixture()
def client(monkeypatch, tmp_path):
    """TestClient веб-приложения с настройками-заглушками из умолчаний.

    Параметры подключения к MySQL — заглушки («указать_хост»), поэтому
    панель показывает «не настроена», никаких подключений и файлов
    settings.cfg в репозитории тесты не создают. Кэш проверки БД
    сбрасывается, локальный резерв SQLite переносится во временный
    каталог — тесты не зависят друг от друга и не трогают репозиторий.
    """
    import config_loader
    import db
    import webapp
    s = dict(config_loader.DEFAULTS)
    s["sqlite_path"] = str(tmp_path / "vch325_local.db")
    monkeypatch.setattr(webapp, "settings", s)
    monkeypatch.setattr(webapp, "settings_path", tmp_path / "settings.cfg")
    monkeypatch.setattr(webapp, "_local_db", None)
    monkeypatch.setattr(webapp, "_local_db_error", False)
    monkeypatch.setattr(webapp, "_sync_running", False)
    monkeypatch.setattr(webapp, "_last_sync_report", None)
    monkeypatch.setattr(webapp, "_vch", None)
    monkeypatch.setattr(webapp, "_vch_error", "")
    monkeypatch.setattr(webapp, "_screen_grab", None)
    monkeypatch.setattr(webapp, "_screen_grab_error", "")
    monkeypatch.setattr(webapp, "_file_watcher", None)
    monkeypatch.setattr(webapp, "_file_watcher_error", "")
    monkeypatch.setattr(webapp, "_measure_snap", None)
    monkeypatch.setattr(webapp, "_measure_snap_error", "")
    monkeypatch.setattr(db, "_cache", {"ts": 0.0, "ok": False, "message": ""})
    from fastapi.testclient import TestClient
    yield TestClient(webapp.app)
    if webapp._local_db is not None:
        webapp._local_db.close()


# --- Эталонные файлы данных ПО VCH325 (этап 2, задачи 1–6) ------------------
# Генерируются детерминированно по структурам Приложения А с контрольными
# значениями таблицы 29; реальные файлы из материалов проекта не хранятся
# в репозитории из-за объёма, но тесты воспроизводят их точно.

@pytest.fixture(scope="session")
def fixture_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("vch325_files")


@pytest.fixture(scope="session")
def ch0_file(fixture_dir):
    import fixture_files
    return fixture_files.make_channel_txt(
        fixture_dir / "251226ch0.txt",
        first=fixture_files.CH0["first"], sixth=fixture_files.CH0["sixth"],
        last=fixture_files.CH0["last"], seed=20261)


@pytest.fixture(scope="session")
def ch1_file(fixture_dir):
    import fixture_files
    return fixture_files.make_channel_txt(
        fixture_dir / "251226ch1.txt",
        first=fixture_files.CH1["first"], sixth=fixture_files.CH1["sixth"],
        last=fixture_files.CH1["last"], seed=20262)


@pytest.fixture(scope="session")
def spectrum_file(fixture_dir):
    import fixture_files
    return fixture_files.make_spectrum_csv(fixture_dir / "25_12_26.csv")


@pytest.fixture(scope="session")
def dat_file(fixture_dir):
    import fixture_files
    return fixture_files.make_dat(fixture_dir / "261225_01.dat")


@pytest.fixture(scope="session")
def inf_file(fixture_dir):
    import fixture_files
    return fixture_files.make_inf(fixture_dir / "261225_01.inf")
