"""MySQL для VCH325-WEB: подключение, проверка доступности, запись.

Этап 1 (задача 4): проверка доступности БД для панели — без
исключений и с кэшем, чтобы страница не ждала таймаут подключения.
Состояние выводится на панель, ошибки попадают в журнал; приложение
стартует и работает при полностью не настроенной или недоступной БД
(раздел 4.5 плана: сбой MySQL никогда не останавливает приложение).

Полная реализация — этап 7 плана разработки (раздел 9.8): схема
базы vch325, батч-запись, INSERT IGNORE, локальная очередь,
retention-очистка.
"""

from __future__ import annotations

import logging
import time
from typing import Dict, Tuple

import config_loader

logger = logging.getLogger("db")

# Кэш последней проверки: панель не должна ждать подключение при
# каждом обновлении страницы.
_CACHE_TTL_S = 5.0
_cache: Dict[str, object] = {"ts": 0.0, "ok": False, "message": ""}


def _probe(settings: Dict[str, str], timeout_s: float) -> Tuple[bool, str]:
    """Однократная проверка доступности MySQL; исключения не покидают модуль."""
    if not config_loader.db_configured(settings):
        return False, ("не настроена — заполните host, user и password "
                       "в settings.cfg (раздел 6 плана)")
    try:
        import mysql.connector
    except ImportError:
        return False, "не установлен модуль mysql-connector-python"
    try:
        conn = mysql.connector.connect(
            host=settings.get("host", ""),
            port=config_loader.get_int(settings, "port", 3306),
            user=settings.get("user", ""),
            password=settings.get("password", ""),
            database=settings.get("database", "vch325"),
            charset=settings.get("charset", "cp1251"),
            connection_timeout=timeout_s,
        )
        conn.close()
        return True, "подключение установлено (%s)" % settings.get("host")
    except Exception as exc:  # любая ошибка БД не роняет приложение
        return False, "недоступна — %s" % exc


def check_connection(settings: Dict[str, str], timeout_s: float = 3.0,
                     use_cache: bool = True) -> Tuple[bool, str]:
    """Доступность MySQL: (ok, сообщение для панели). Не бросает исключений.

    Если host/user/password в settings.cfg — заглушки («указать_хост»),
    подключение не выполняется: БД считается не настроенной.

    use_cache=True — результат кэшируется на _CACHE_TTL_S секунд (панель
    не ждёт подключение при каждом обновлении); use_cache=False — полный
    обход кэша, без чтения и без записи (проверки из тестов и CLI).
    """
    if use_cache and (time.monotonic() - float(_cache["ts"])) < _CACHE_TTL_S:
        return bool(_cache["ok"]), str(_cache["message"])
    ok, message = _probe(settings, timeout_s)
    if use_cache:
        _cache.update(ts=time.monotonic(), ok=ok, message=message)
    if not ok:
        logger.warning("MySQL: %s", message)
    return ok, message
