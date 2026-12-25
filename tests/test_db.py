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
