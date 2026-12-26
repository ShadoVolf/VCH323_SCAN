# -*- coding: utf-8 -*-
"""Журналирование приложения (Этап 1, задача 2): консоль + файл с ротацией.

Все модули приложения пишут через логгер «vch325.<имя>». Ротация —
RotatingFileHandler в logs/vch325_web.log рядом с приложением; файл
открывается в кодировке utf-8, чтобы русские подписи состояний прибора
читались в любом редакторе.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent / "logs"
LOG_FILE = LOG_DIR / "vch325_web.log"

FMT = "%(asctime)s %(levelname)-5s [%(name)s] %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"

_MAX_BYTES = 5 * 1024 * 1024  # 5 МБ
_BACKUPS = 3                    # хранятся 3 предыдущих файла


def setup_logging(level: int = logging.INFO, log_file: str | Path = LOG_FILE) -> logging.Handler:
    """Настроить корневой логгер: консоль + ротатируемый файл. Вернуть файловый handler."""
    log_file = Path(log_file)
    log_file.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):  # защита от повторной настройки в тестах
        root.removeHandler(handler)

    formatter = logging.Formatter(FMT, datefmt=DATEFMT)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=_MAX_BYTES, backupCount=_BACKUPS, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # Приложенческие логгеры — под корнем; pywinauto/watchdog не гремят в DEBUG.
    for noisy in ("PIL", "matplotlib", "watchdog", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger("vch325").info(
        "Журналирование настроено: консоль + %s (ротация %d МБ × %d)",
        log_file, _MAX_BYTES // (1024 * 1024), _BACKUPS)
    return file_handler


if __name__ == "__main__":  # pragma: no cover
    setup_logging()
    logging.getLogger("vch325.demo").info("проверка INFO")
    logging.getLogger("vch325.demo").warning("проверка WARN")
    logging.getLogger("vch325.demo").error("проверка ERROR")
    print(f"журнал: {LOG_FILE}")
