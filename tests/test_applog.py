# -*- coding: utf-8 -*-
"""Тесты журналирования (Этап 1, задача 2)."""

import logging
from pathlib import Path

from applog import setup_logging


def test_setup_logging_console_and_file(tmp_path: Path):
    """После настройки логгер пишет в ротатируемый файл в указанном каталоге."""
    log_file = tmp_path / "logs" / "vch325_web.log"
    setup_logging(log_file=log_file)

    logger = logging.getLogger("vch325.test")
    logger.info("проверка INFO")
    logger.warning("проверка WARN")
    logger.error("проверка ERROR")

    for handler in logging.getLogger().handlers:
        handler.flush()

    assert log_file.is_file(), "файл журнала не создан"
    text = log_file.read_text(encoding="utf-8")
    assert "проверка INFO" in text
    assert "проверка WARN" in text
    assert "проверка ERROR" in text
    assert "[vch325.test]" in text, "имя логгера не выводится"


def test_rotation_keeps_backups(tmp_path: Path):
    """Ротация: при превышении размера создаётся .1 и запись продолжается."""
    from logging.handlers import RotatingFileHandler

    log_file = tmp_path / "rotation.log"
    handler = RotatingFileHandler(
        log_file, maxBytes=200, backupCount=2, encoding="utf-8")
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    logger = logging.getLogger("vch325.rotation")
    for i in range(30):
        logger.info("сообщение номер %03d — немного текста для заполнения", i)
    handler.flush()

    files = sorted(p.name for p in tmp_path.glob("rotation.log*"))
    assert any(f.endswith(".1") for f in files), f"ротация не сработала: {files}"
    assert log_file.is_file(), "текущий журнал отсутствует"
    for h in list(root.handlers):
        root.removeHandler(h)
