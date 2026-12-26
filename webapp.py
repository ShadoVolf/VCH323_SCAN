"""VCH325-WEB — точка входа: FastAPI + uvicorn, страницы, REST API.

Один процесс: веб-интерфейс и (с этапов 3–6) фоновые потоки —
автоматизация окна, захват скринов, мониторинг папки данных,
планировщик.

Текущее состояние (этап 1): каркас приложения — конфигурация
settings.cfg, журналирование, FastAPI-сервер с панелью и GET /healthz,
состояние MySQL на панели (задача 4), режим --no-background (задача 5).
Приложение стартует даже при недоступном MySQL.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, Optional

import config_loader
import db
import file_watcher
import local_db
import screen_grab
import vch_control

APP_NAME = "VCH325-WEB"
APP_VERSION = "0.6.0"

BASE_DIR = Path(__file__).resolve().parent

logger = logging.getLogger(APP_NAME)

# Текущие настройки: заполняются при первом обращении (ensure_settings).
settings: Dict[str, str] = {}
# Альтернативный путь к settings.cfg (аргумент --config).
settings_path: Optional[Path] = None
# Режим отладки без фоновых потоков (--no-background, задача 5):
# для локальной разработки; фоновые потоки подключаются на этапах 4–6.
no_background_mode: bool = False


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


# --- Локальный резерв SQLite (план v1.1, задачи 7.6–7.8) ------------------

_local_db: Optional[local_db.LocalDB] = None
_local_db_error: bool = False
_local_db_lock = threading.Lock()


def get_local_db() -> Optional[local_db.LocalDB]:
    """Локальная база-резерв: создаётся при первом обращении, один на процесс.

    Ключ sqlite_enabled=0 выключает резерв. Ошибки (каталог недоступен,
    файл испорчен) не прерывают приложение: фиксируются в журнале и панели,
    повторные попытки не спамятся до перезапуска (NFR-03).
    """
    global _local_db, _local_db_error
    if _local_db is not None:
        return _local_db
    if _local_db_error:
        return None
    with _local_db_lock:
        if _local_db is not None:
            return _local_db
        if _local_db_error:
            return None
        s = ensure_settings()
        base = str(settings_path.parent) if settings_path else str(BASE_DIR)
        try:
            local = local_db.open_local_db(s, base_dir=base)
        except local_db.LocalDBError as exc:
            logger.error("Локальный резерв SQLite: %s", exc)
            _local_db_error = True
            return None
        if local is None:
            logger.warning("Локальный резерв SQLite выключен (sqlite_enabled=0)")
            _local_db_error = True
            return None
        _local_db = local
        try:
            local.add_event("INFO", APP_NAME,
                            f"Запуск {APP_NAME} v{APP_VERSION}")
        except local_db.LocalDBError as exc:
            logger.error("Локальный резерв SQLite: %s", exc)
        logger.info("Локальный резерв SQLite: %s", local.path)
        return _local_db


# --- Автоматизация окна ПО VCH325 (этап 3) --------------------------------

_vch: Optional[vch_control.VchControl] = None
_vch_error: str = ""
_vch_lock = threading.Lock()


def get_vch_control() -> Optional[vch_control.VchControl]:
    """Контроллер окна ПО VCH325: создаётся при первом обращении.

    Вне Windows (или без pywinauto) контроллер недоступен — приложение
    продолжает работать, а состояние отражается в /api/vch/status
    (задача 3, этап 3).
    """
    global _vch, _vch_error
    if _vch is not None:
        return _vch
    if _vch_error:
        return None
    with _vch_lock:
        if _vch is not None:
            return _vch
        if _vch_error:
            return None
        try:
            _vch = vch_control.VchControl(ensure_settings())
        except vch_control.VchControlError as exc:
            _vch_error = str(exc)
            logger.warning("Автоматизация окна ПО VCH325: %s", _vch_error)
        return _vch


# --- Веб-приложение (этап 1, задача 3) --------------------------------------

from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from fastapi.templating import Jinja2Templates  # noqa: E402


def _vch_capture(out_path: str) -> str:
    """Захват окна штатной программы через общий контроллер этапа 3.

    Один экземпляр VchControl на процесс: снимки и клики сериализуются
    его блокировкой (раздел 4.4). Автоматизация недоступна — понятная
    ошибка для таймера и кнопки (NFR-03).
    """
    control = get_vch_control()
    if control is None:
        raise screen_grab.ScreenGrabError(
            _vch_error or "автоматизация окна ПО VCH325 недоступна")
    return control.capture_window_png(out_path)


# --- Захват скринов (этап 4) -----------------------------------------------

_screen_grab: Optional[screen_grab.ScreenGrab] = None
_screen_grab_error: str = ""
_screen_grab_lock = threading.Lock()


def get_screen_grab() -> Optional[screen_grab.ScreenGrab]:
    """Периодический захват окна ПО VCH325 — один на процесс.

    Захват подменяем (capture_fn уже привязан к контроллеру этапа 3),
    учёт — в локальный резерв; привязка к активной сессии — поставщик

    session_provider, подключается планировщиком на этапе 6.
    """
    global _screen_grab, _screen_grab_error
    if _screen_grab is not None:
        return _screen_grab
    if _screen_grab_error:
        return None
    with _screen_grab_lock:
        if _screen_grab is not None:
            return _screen_grab
        if _screen_grab_error:
            return None
        try:
            _screen_grab = screen_grab.ScreenGrab(
                ensure_settings(),
                capture_fn=_vch_capture,
                local=get_local_db(),
                session_provider=lambda: None)   # этап 6: активная сессия
        except Exception as exc:                 # noqa: BLE001
            _screen_grab_error = str(exc)
            logger.warning("Захват скринов недоступен: %s", _screen_grab_error)
            return None
        return _screen_grab


# --- Мониторинг папки данных (этап 5) ---------------------------------------

_file_watcher: Optional[file_watcher.FileWatcher] = None
_file_watcher_error: str = ""
_file_watcher_lock = threading.Lock()


def get_file_watcher() -> Optional[file_watcher.FileWatcher]:
    """Мониторинг data_dir — один на процесс; парсеры этапа 2, запись
    в локальный резерв, журнал vch325_files и архив (таблица 19)."""
    global _file_watcher, _file_watcher_error
    if _file_watcher is not None:
        return _file_watcher
    if _file_watcher_error:
        return None
    with _file_watcher_lock:
        if _file_watcher is not None:
            return _file_watcher
        if _file_watcher_error:
            return None
        try:
            _file_watcher = file_watcher.FileWatcher(
                ensure_settings(), local=get_local_db(),
                session_provider=lambda: None)   # этап 6: активная сессия
        except Exception as exc:                 # noqa: BLE001
            _file_watcher_error = str(exc)
            logger.warning("Мониторинг папки данных недоступен: %s", exc)
            return None
        return _file_watcher


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Запуск и остановка фоновых потоков (этапы 4–5)."""
    grab = watcher = None
    if not no_background_mode:
        grab = get_screen_grab()
        if grab is not None:
            grab.start()
        watcher = get_file_watcher()
        if watcher is not None:
            watcher.start()
    yield
    if watcher is not None:
        watcher.stop()
    if grab is not None:
        grab.stop()


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Управление измерениями компаратора-анализатора фазового VCH-325",
    lifespan=lifespan,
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
    Задача 7.8 (план v1.1): состояние локального резерва SQLite и кнопки
    перезаписи в MySQL (полная — через POST /api/db/sync).
    """
    s = ensure_settings()
    db_ok, db_message = db.check_connection(s)
    return templates.TemplateResponse(request, "panel.html", {
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "db_ok": db_ok,
        "db_message": db_message,
        "no_background": no_background_mode,
    })


# --- Локальный резерв и перезапись в MySQL (план v1.1, задачи 7.7–7.8) ----

# Состояние перезаписи: один поток переноса на процесс; отчёт последнего
# запуска хранится для панели и GET /api/db/sync/status.
_sync_running: bool = False
_sync_lock = threading.Lock()
_last_sync_report: Optional[Dict] = None


def _sync_report_stub(full: bool, error: str) -> Dict:
    from datetime import datetime
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return {"mode": "full" if full else "incremental",
            "started_at": now, "finished_at": now, "tables": {},
            "total_pushed": 0, "error": error}


def run_db_sync(full: bool) -> Dict:
    """Выполняет перезапись SQLite → MySQL; возвращает отчёт (задача 7.7).

    Любая ошибка попадает в отчёт и в журнал событий резерва — процесс
    приложения не прерывается (NFR-03). Используется из фонового потока
    REST API и напрямую из тестов.
    """
    global _last_sync_report
    s = ensure_settings()
    local = get_local_db()
    if local is None:
        report = _sync_report_stub(
            full, "локальный резерв SQLite выключен или недоступен")
    else:
        try:
            my = db.MySQL(s)
            try:
                my.connect()
                my.ensure_schema()
                report = db.sync_from_sqlite(
                    local, my,
                    batch=config_loader.get_int(s, "sqlite_sync_batch", 500),
                    full=full)
            finally:
                my.close()
        except db.MySQLUnavailableError as exc:
            report = _sync_report_stub(full, str(exc))
        try:
            if report.get("error"):
                local.add_event("ERROR", "db_sync",
                                f"Перезапись не выполнена: {report['error']}")
            else:
                local.add_event(
                    "INFO", "db_sync",
                    f"Перезапись SQLite → MySQL ({report['mode']}): "
                    f"{report['total_pushed']} строк")
        except local_db.LocalDBError:
            pass
    _last_sync_report = report
    return report


@app.get("/api/db/status")
def api_db_status():
    """Состояние обеих баз для панели: MySQL и локальный резерв SQLite."""
    s = ensure_settings()
    db_ok, db_message = db.check_connection(s)
    local = get_local_db()
    if local is not None:
        try:
            stats = local.stats()
            unsynced = sum(local.unsynced_count(t)
                           for t in local_db.SYNC_TABLES)
            sqlite_state: Dict = {"enabled": True, "ok": True,
                                  "path": local.path, "rows": stats,
                                  "unsynced": unsynced}
        except local_db.LocalDBError as exc:
            sqlite_state = {"enabled": True, "ok": False, "message": str(exc)}
    else:
        sqlite_state = {"enabled": False,
                        "message": "резерв выключен или недоступен (журнал — в файле приложения)"}
    with _sync_lock:
        running = _sync_running
    return {"mysql": {"ok": db_ok, "message": db_message},
            "sqlite": sqlite_state,
            "sync": {"running": running, "last_report": _last_sync_report}}


@app.post("/api/db/sync")
async def api_db_sync(request: Request):
    """Команда перезаписи резерва в MySQL: {"full": true|false} (задача 7.7).

    Перенос идёт в фоновом потоке: кнопка не подвешивает панель.
    Повторный вызов во время переноса возвращает 409.
    """
    global _sync_running
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — пустое тело = инкрементальный запуск
        body = {}
    full = bool(body.get("full")) if isinstance(body, dict) else False
    with _sync_lock:
        if _sync_running:
            raise HTTPException(status_code=409,
                                detail="Перезапись уже выполняется — "
                                       "дождитесь завершения")
        _sync_running = True

    def worker() -> None:
        global _sync_running
        try:
            run_db_sync(full)
        finally:
            with _sync_lock:
                _sync_running = False

    threading.Thread(target=worker, daemon=True,
                     name="db-sync").start()
    return {"started": True,
            "mode": "full" if full else "incremental"}


@app.get("/api/db/sync/status")
def api_db_sync_status():
    """Состояние переноса: выполняется ли сейчас и отчёт последнего запуска."""
    with _sync_lock:
        running = _sync_running
    return {"running": running, "last_report": _last_sync_report}


@app.get("/api/vch/status")
def api_vch_status():
    """Состояние измерения из окна ПО VCH325 (задача 3, этап 3).

    available=False с понятной причиной — если pywinauto недоступна
    (не Windows) или окно не найдено; измерение при этом не затрагивается.
    """
    control = get_vch_control()
    if control is None:
        return {"available": False,
                "error": _vch_error or "автоматизация недоступна"}
    try:
        state = control.read_state()
    except vch_control.VchControlError as exc:
        return {"available": False, "error": str(exc)}
    data = {"available": True}
    data.update(state.as_dict())
    return data


# --- Захват скринов (этап 4, таблица 18) ------------------------------------

@app.get("/api/screenshots")
def api_screenshots():
    """Состояние захвата и последние скрины (панель, /live)."""
    grab = get_screen_grab()
    local = get_local_db()
    shots = local.recent_screenshots(20) if local is not None else []
    state = {
        "enabled": bool(grab and grab.interval_s > 0),
        "interval_s": grab.interval_s if grab else 0,
        "running": grab.running if grab else False,
        "captured": grab.captured if grab else 0,
        "failed": grab.failed if grab else 0,
        "last": grab.last if grab else None,
    }
    return {"state": state, "shots": shots}


@app.post("/api/screenshots/now")
def api_screenshot_now():
    """Кнопка «Снять скрин сейчас» (задача 4): снимок вне таймера.

    Ошибка захвата (окно недоступно) — 502 с текстом для оператора;
    измерение при этом не затрагивается.
    """
    grab = get_screen_grab()
    if grab is None:
        raise HTTPException(status_code=503,
                            detail="Захват скринов недоступен "
                                   "(автоматизация окна не инициализирована)")
    try:
        return grab.capture_once()
    except screen_grab.ScreenGrabError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/live")
def live(request: Request):
    """Живой скрин: последний снимок окна ПО VCH325 (критерий этапа 4)."""
    local = get_local_db()
    shots = local.recent_screenshots(1) if local is not None else []
    grab = get_screen_grab()
    last = shots[0] if shots else (dict(grab.last) if grab and grab.last
                                    else None)
    return templates.TemplateResponse(request, "live.html", {
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "last": last,
    })


@app.get("/screens/{rel_path:path}")
def serve_screenshot(rel_path: str):
    """Раздача PNG из screens_dir (критерий этапа 4: скрин виден в /live)."""
    s = ensure_settings()
    root = Path(config_loader.resolve_path(
        s.get("screens_dir", r".\screens"))).resolve()
    target = (root / rel_path).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Скрин не найден")
    return FileResponse(str(target), media_type="image/png")


# --- Мониторинг папки данных (этап 5, таблица 19) ----------------------------

@app.get("/api/files")
def api_files():
    """Состояние мониторинга и журнал последних файлов (панель)."""
    watcher = get_file_watcher()
    local = get_local_db()
    files = local.recent_files(20) if local is not None else []
    state = {
        "running": watcher.running if watcher else False,
        "data_dir": str(watcher.data_dir) if watcher else "",
        "stable_s": watcher.stable_s if watcher else 0,
        "tracked": len(watcher._tracked) if watcher else 0,
        "processed": len(watcher.processed) if watcher else 0,
        "errors": watcher.errors if watcher else 0,
    }
    return {"state": state, "files": files}


# --- Запуск -----------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    """Аргументы командной строки (задача 5)."""
    parser = argparse.ArgumentParser(
        prog="webapp.py",
        description="VCH325-WEB — веб-интерфейс управления измерениями VCH-325")
    parser.add_argument(
        "--no-background", action="store_true",
        help="режим отладки: без фоновых потоков (для локальной разработки)")
    parser.add_argument(
        "--config", default=None, metavar="FILE",
        help="путь к settings.cfg (по умолчанию — рядом с webapp.py)")
    parser.add_argument(
        "--host", default=None, help="адрес веб-интерфейса (из settings.cfg)")
    parser.add_argument(
        "--port", default=None, type=int, help="порт веб-интерфейса (из settings.cfg)")
    return parser


def main(argv=None) -> int:
    global no_background_mode, settings_path
    args = _build_parser().parse_args(argv)
    no_background_mode = bool(args.no_background)
    if args.config:
        settings_path = Path(args.config)
    setup_logging()
    s = ensure_settings()
    logger.info("%s v%s — запуск (ключей настроек: %d)",
                APP_NAME, APP_VERSION, len(s))
    get_local_db()  # локальный резерв (план v1.1) — инициализация и журнал
    if no_background_mode:
        logger.info("Режим отладки: --no-background — фоновые потоки "
                    "не запускаются (этапы 4–6)")
    if not config_loader.get_bool(s, "web_enabled", True):
        logger.error("Веб-интерфейс выключен (web_enabled=0) — выход")
        return 1
    host = args.host or s.get("web_host", "0.0.0.0")
    port = args.port or config_loader.get_int(s, "web_port", 8000)
    logger.info("Веб-интерфейс: http://%s:%d", host, port)
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
