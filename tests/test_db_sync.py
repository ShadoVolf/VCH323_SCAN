"""Тесты db_sync.py — команда перезаписи резерва в MySQL (задача 7.7).

Без реального MySQL: успешный перенос проверяется на подставном классе,
недоступный сервер — на закрытом порту (понятная диагностика, код 1).
"""
import socket

import local_db
import db_sync


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _fill_reserve(tmp_path, n_events: int = 3) -> None:
    base = local_db.LocalDB(str(tmp_path / "local.db"))
    base.init_schema()
    for i in range(n_events):
        base.add_event("INFO", "test", f"событие {i}")
    base.close()


def _write_cfg(tmp_path, extra: str = "") -> str:
    cfg = tmp_path / "settings.cfg"
    cfg.write_text(
        f"sqlite_path={tmp_path}/local.db\n{extra}", encoding="utf-8")
    return str(cfg)


def test_cli_disabled_reserve(tmp_path, capsys):
    """sqlite_enabled=0: перезапись не нужна, код выхода 2."""
    cfg = tmp_path / "settings.cfg"
    cfg.write_text("sqlite_enabled=0\n", encoding="utf-8")
    assert db_sync.main(["--config", str(cfg)]) == 2
    assert "выключен" in capsys.readouterr().out


def test_cli_dry_run_counts_without_writing(tmp_path, capsys):
    """--dry-run печатает объём переноса и не трогает MySQL."""
    _fill_reserve(tmp_path, n_events=3)
    assert db_sync.main(["--config", _write_cfg(tmp_path), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "vch325_events" in out
    assert "ИТОГО" in out
    assert "--dry-run" in out
    # курсоры не тронуты — строки остались неперенесёнными
    base = local_db.LocalDB(str(tmp_path / "local.db"))
    base.init_schema()
    assert base.unsynced_count("vch325_events") == 3
    base.close()


def test_cli_mysql_unavailable_friendly(tmp_path, capsys):
    """Недоступный сервер: понятная ошибка, код 1, данные в резерве."""
    _fill_reserve(tmp_path, n_events=2)
    cfg = _write_cfg(
        tmp_path,
        extra=(f"host=127.0.0.1\nport={_closed_port()}\n"
               "user=u\npassword=p\n"))
    assert db_sync.main(["--config", cfg]) == 1
    out = capsys.readouterr().out
    assert "ОШИБКА" in out
    assert "резерве" in out


def test_cli_successful_sync(tmp_path, capsys, monkeypatch):
    """Успешная перезапись: код 0, отчёт со количеством строк."""
    import db

    class FakeMy:
        def __init__(self, settings):
            self.settings = settings
        def connect(self, **kw):
            pass
        def ensure_schema(self):
            pass
        def close(self):
            pass
        def insert_many(self, table, columns, rows):
            return len(rows)
        def replace_many(self, table, columns, rows):
            return len(rows)

    monkeypatch.setattr(db, "MySQL", FakeMy)
    _fill_reserve(tmp_path, n_events=4)
    # параметры заполнены (db_configured), сервер подменён — успешный перенос
    cfg = _write_cfg(tmp_path, extra="host=127.0.0.1\nuser=u\npassword=p\n")
    assert db_sync.main(["--config", cfg]) == 0
    out = capsys.readouterr().out
    assert "Всего перенесено строк: 4" in out
    # курсоры продвинулись: повторный запуск переносит только журнальное
    # событие о самой перезаписи (аудит переноса тоже попадает в MySQL)
    assert db_sync.main(["--config", cfg]) == 0
    assert "Всего перенесено строк: 1" in capsys.readouterr().out
    # пустая таблица — перезаписывать нечего
    assert db_sync.main(["--config", cfg,
                          "--tables", "vch325_files"]) == 0
    assert "Новых строк нет" in capsys.readouterr().out


def test_cli_unknown_table_rejected(tmp_path, capsys):
    _fill_reserve(tmp_path, n_events=1)
    rc = db_sync.main(["--config", _write_cfg(tmp_path),
                       "--tables", "vch325_events,no_such_table"])
    assert rc == 2
    assert "неизвестные таблицы" in capsys.readouterr().out


def test_cli_mysql_not_configured_friendly(tmp_path, capsys):
    """Параметры-заглушки: понятное «не настроена», без попытки подключения."""
    _fill_reserve(tmp_path, n_events=1)
    assert db_sync.main(["--config", _write_cfg(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "не настроена" in out
    assert "settings.cfg" in out
