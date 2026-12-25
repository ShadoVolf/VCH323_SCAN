"""Тесты журналирования — этап 1, задача 2 (раздел 9.2 плана)."""
import logging
import logging.handlers

import webapp


def test_setup_logging_console_and_rotating_file(tmp_path):
    """Консоль + файл vch325-web.log с ротацией; повторный вызов идемпотентен."""
    webapp.setup_logging._configured = False
    before = list(logging.getLogger().handlers)
    try:
        webapp.setup_logging(log_dir=tmp_path)
        root = logging.getLogger()
        rotating = [h for h in root.handlers
                    if isinstance(h, logging.handlers.RotatingFileHandler)]
        assert rotating, "нет обработчика файла с ротацией"
        assert rotating[0].maxBytes == 1_000_000
        assert rotating[0].backupCount == 5
        assert any(isinstance(h, logging.StreamHandler)
                   and not isinstance(h, logging.handlers.RotatingFileHandler)
                   for h in root.handlers), "нет консольного обработчика"

        logging.getLogger("test").info("запись в журнал")
        log_file = tmp_path / "vch325-web.log"
        assert log_file.is_file()
        assert "запись в журнал" in log_file.read_text(encoding="utf-8")

        count = len(logging.getLogger().handlers)
        webapp.setup_logging()  # повторный вызов — обработчиков не добавляется
        assert len(logging.getLogger().handlers) == count
    finally:
        root = logging.getLogger()
        for handler in list(root.handlers):
            if handler not in before:
                root.removeHandler(handler)
                handler.close()
        webapp.setup_logging._configured = False
