"""VCH325-WEB — точка входа: FastAPI + uvicorn, страницы, REST API.

Один процесс: веб-интерфейс и (с этапов 3–6) фоновые потоки —
автоматизация окна, захват скринов, мониторинг папки данных,
планировщик.

Текущее состояние (этап 1): каркас приложения — конфигурация
settings.cfg, журналирование, FastAPI-сервер с панелью-заглушкой и
GET /healthz. Приложение стартует даже при недоступном MySQL
(задача 4 — состояние БД выводится на панель); фоновые потоки и
аргумент --no-background — задача 5.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Dict, Optional

import config_loader
import db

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


# --- Веб-приложение (этап 1, задача 3) --------------------------------------

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from fastapi.templating import Jinja2Templates  # noqa: E402

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Управление измерениями компаратора-анализатора фазового VCH-325",
)
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.get("/healthz")
def healthz():
    """Живость процесса — для мониторинга и автозапуска (раздел 8 плана)."""
    return {"ok": True, "app": APP_NAME, "version": APP_VERSION}


@app.get("/")
def panel(request: Request):
    """Панель управления — заглушка этапа 1 (полная — этап 8).

    Задача 4: состояние MySQL выводится всегда — и когда БД настроена,
    и когда нет; ошибки не прерывают работу приложения (NFR-03).
    """
    s = ensure_settings()
    db_ok, db_message = db.check_connection(s)
    return templates.TemplateResponse(request, "panel.html", {
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "db_ok": db_ok,
        "db_message": db_message,
    })


# --- Запуск -----------------------------------------------------------------

def main(argv=None) -> int:
    setup_logging()
    s = ensure_settings()
    logger.info("%s v%s — запуск (ключей настроек: %d)",
                APP_NAME, APP_VERSION, len(s))
    if not config_loader.get_bool(s, "web_enabled", True):
        logger.error("Веб-интерфейс выключен (web_enabled=0) — выход")
        return 1
    host = s.get("web_host", "0.0.0.0")
    port = config_loader.get_int(s, "web_port", 8000)
    logger.info("Веб-интерфейс: http://%s:%d", host, port)
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
