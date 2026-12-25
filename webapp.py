"""VCH325-WEB — точка входа: FastAPI + uvicorn, страницы, REST API.

Один процесс: веб-интерфейс и (с этапов 3–6) фоновые потоки —
автоматизация окна, захват скринов, мониторинг папки данных,
планировщик.

Текущее состояние (этап 1, задача 2): настроено журналирование —
консоль + файл logs/vch325-web.log с ротацией. Веб-сервер и панель —
задача 3.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Dict, Optional

import config_loader

APP_NAME = "VCH325-WEB"
APP_VERSION = "0.1.0"

BASE_DIR = Path(__file__).resolve().parent

logger = logging.getLogger(APP_NAME)

# Текущие настройки: заполняются при первом обращении (ensure_settings).
settings: Dict[str, str] = {}
# Альтернативный путь к settings.cfg (аргумент --config появится в задаче 5).
settings_path: Optional[Path] = None


# --- Журналирование (этап 1, задача 2) ------------------------------------

def setup_logging(level: int = logging.INFO,
                  log_dir: Optional[Path] = None) -> None:
    """Журналирование: консоль + файл с ротацией (1 МБ, 5 файлов, utf-8).

    Уровни INFO/WARNING/ERROR задаются стандартным logging; формат —
    дата, уровень, модуль, сообщение. Повторные вызовы не дублируют
    обработчики (защита от повторной инициализации в тестах).
    """
    if getattr(setup_logging, "_configured", False):
        return
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    log_dir = Path(log_dir) if log_dir is not None else BASE_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "vch325-web.log",
        maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    setup_logging._configured = True


# --- Настройки (этап 1, задача 1) -------------------------------------------

def ensure_settings() -> Dict[str, str]:
    """Возвращает настройки; при первом обращении создаёт settings.cfg."""
    if not settings:
        path = settings_path or (BASE_DIR / "settings.cfg")
        settings.update(config_loader.load_settings(str(path)))
    return settings


def main(argv=None) -> int:
    """Заглушка до задач 3–5: проверка журналирования и конфигурации."""
    setup_logging()
    s = ensure_settings()
    logger.info("%s v%s — каркас: журналирование настроено", APP_NAME, APP_VERSION)
    logger.info("Настроек прочитано: %d (пример: web_port=%s)",
                len(s), s.get("web_port"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
