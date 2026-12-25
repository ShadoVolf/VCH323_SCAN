# -*- coding: utf-8 -*-
"""Точка входа: FastAPI + uvicorn, страницы Jinja2, REST API, запуск фоновых потоков.

Этап 1, задачи 3–5: страница-заглушка панели управления, GET /healthz,
запуск без MySQL (состояние БД выводится на панель) и режим --no-background
для локальной разработки. Фоновые потоки подключаются на этапах 4–6.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from applog import setup_logging
from config_loader import get_bool, get_int, load_config

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))

APP_VERSION = "0.1.0-dev"


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Старт процесса: метка времени запуска (конфиг уже загружен в init_app)."""
    if STATE["started_at"] is None:
        STATE["started_at"] = datetime.now()
    yield


app = FastAPI(title="VCH325-WEB", version=APP_VERSION, docs_url="/api/docs",
              lifespan=lifespan)

# Глобальное состояние приложения (пополняется на следующих этапах)
STATE = {
    "started_at": None,       # время старта сервера
    "config": {},             # типизированные значения settings.cfg
    "background_threads": [], # (имя, thread) фоновых потоков
    "db_status": "не проверялся",  # Этап 7: подключение MySQL
    "scheduler_status": "остановлен",  # Этап 6: состояние планировщика
    "vch_window_status": "не проверялся",  # Этап 3: окно ПО VCH325
}


def init_app(no_background: bool = False) -> dict:
    """Инициализация вне ASGI: конфиг, журналирование, фоновые потоки.

    Вызывается из main() перед uvicorn.run; в тестах — напрямую.
    """
    setup_logging()
    config = load_config()
    STATE["config"] = config

    import logging
    log = logging.getLogger("vch325.webapp")
    log.info("Старт VCH325-WEB %s", APP_VERSION)

    if get_bool(config, "web_enabled", default=True) is False:
        log.warning("Веб-интерфейс выключен в settings.cfg (web_enabled=0)")

    if not no_background:
        start_background_threads()
    else:
        log.info("Режим --no-background: фоновые потоки не запускаются")
    return dict(STATE)


def start_background_threads() -> list:
    """Запустить фоновые потоки приложения (заполняется на этапах 4–6)."""
    import logging
    threads: list[tuple[str, threading.Thread]] = []
    log = logging.getLogger("vch325.webapp")
    log.info("Фоновые потоки: пока не реализованы (этапы 4–6)")
    STATE["background_threads"] = threads
    return threads


# --- Страницы ---

@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def dashboard(request: Request):
    """Панель управления — заглушка Этапа 1; наполнение на Этапе 8."""
    cfg = STATE["config"] or load_config()
    return TEMPLATES.TemplateResponse(
        request=request, name="dashboard.html",
        context={
            "title": "VCH325-WEB — панель управления",
            "version": APP_VERSION,
            "started_at": STATE["started_at"],
            "db_status": STATE["db_status"],
            "scheduler_status": STATE["scheduler_status"],
            "vch_window_status": STATE["vch_window_status"],
            "web_host": cfg.get("web_host", "0.0.0.0"),
            "web_port": cfg.get("web_port", "8000"),
        })


# --- REST API ---

@app.get("/healthz")
async def healthz():
    """Проверка живости процесса (мониторинг, автозапуск)."""
    started = STATE["started_at"]
    return {
        "status": "ok",
        "app": "vch325-web",
        "version": APP_VERSION,
        "uptime_s": round((datetime.now() - started).total_seconds(), 1) if started else 0.0,
        "time": datetime.now().isoformat(sep=" ", timespec="seconds"),
    }


@app.get("/api/state")
async def api_state():
    """Состояние приложения для панели и мониторинга."""
    return {
        "version": APP_VERSION,
        "db_status": STATE["db_status"],
        "scheduler_status": STATE["scheduler_status"],
        "vch_window_status": STATE["vch_window_status"],
        "background_threads": [name for name, _ in STATE["background_threads"]],
    }


def main(argv: list[str] | None = None) -> int:
    """Запуск сервера из командной строки: python webapp.py [--no-background]."""
    parser = argparse.ArgumentParser(description="VCH325-WEB — сервер управления измерениями")
    parser.add_argument("--no-background", action="store_true",
                        help="не запускать фоновые потоки (локальная разработка)")
    parser.add_argument("--host", default=None, help="переопределить web_host")
    parser.add_argument("--port", type=int, default=None, help="переопределить web_port")
    args = parser.parse_args(argv)

    config = load_config()
    init_app(no_background=args.no_background)
    STATE["config"] = config  # init_app уже сохранил, повторно для ясности

    host = args.host or config.get("web_host", "0.0.0.0")
    port = args.port or get_int(config, "web_port", default=8000)

    import logging
    logging.getLogger("vch325.webapp").info(
        "HTTP: http://%s:%s (панель /, живость /healthz)", host, port)

    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
