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
import time
import logging
import logging.handlers
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Optional

import config_loader
import db
import file_watcher
import local_db
import measure_snap
import scheduler
import screen_grab
import vch_control
from auth import (Authenticator, AuthError, AuthUnavailableError,
                  TooManyAttemptsError)

APP_NAME = "VCH325-WEB"
APP_VERSION = "1.0.0"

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

from urllib.parse import quote  # noqa: E402

import plots  # noqa: E402
from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,  # noqa: E402
                                RedirectResponse, Response)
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
                session_provider=_scheduler_session_id)  # этап 6: сессия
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
                session_provider=lambda: _scheduler_session_id())
        except Exception as exc:                 # noqa: BLE001
            _file_watcher_error = str(exc)
            logger.warning("Мониторинг папки данных недоступен: %s", exc)
            return None
        return _file_watcher


# --- Срезы данных измерения (каждые N минут — отдельная таблица) -------------

_measure_snap: Optional[measure_snap.MeasureSnapshot] = None
_measure_snap_error: str = ""
_measure_snap_lock = threading.Lock()


def _vch_status_provider() -> Optional[Dict]:
    """Состояние окна ПО для среза данных измерения (running, elapsed_s)."""
    control = get_vch_control()
    if control is None:
        return None
    try:
        state = control.read_state().as_dict()
    except Exception:                            # noqa: BLE001
        return None
    running = state.get("running")
    if running is None:
        return None
    return {"running": bool(running), "elapsed_s": state.get("elapsed_s")}


def get_measure_snap() -> Optional[measure_snap.MeasureSnapshot]:
    """Периодическая фиксация данных измерения — один на процесс.

    Срезы пишутся в резерв SQLite всегда и в MySQL при доступности
    (таблица vch325_measurement_snapshots создаётся при отсутствии);
    при недоступной MySQL данные копятся в резерве и переносятся
    перезаписью db_sync (NFR-03).
    """
    global _measure_snap, _measure_snap_error
    if _measure_snap is not None:
        return _measure_snap
    if _measure_snap_error:
        return None
    with _measure_snap_lock:
        if _measure_snap is not None:
            return _measure_snap
        if _measure_snap_error:
            return None
        try:
            _measure_snap = measure_snap.MeasureSnapshot(
                ensure_settings(),
                local=get_local_db(),
                session_provider=_scheduler_session_id,
                status_provider=_vch_status_provider)
        except Exception as exc:                 # noqa: BLE001
            _measure_snap_error = str(exc)
            logger.warning("Срезы данных измерения недоступны: %s",
                           _measure_snap_error)
            return None
        return _measure_snap


# --- Планировщик режимов измерения (этап 6) ---------------------------------

_scheduler: Optional[scheduler.Scheduler] = None
_scheduler_error: str = ""
_scheduler_lock = threading.Lock()


def _scheduler_session_id() -> Optional[int]:
    """id активной сессии планировщика для привязки скринов и файлов."""
    if _scheduler is None:
        return None
    try:
        st = _scheduler.command_status()
        return st.get("session_id") if st.get("active") else None
    except Exception:                            # noqa: BLE001
        return None


def get_scheduler() -> Optional[scheduler.Scheduler]:
    """Планировщик режимов — один на процесс (таблица 20).

    Клики — через контроллер этапа 3: команды REST API и захваты
    скринов сериализуются блокировкой VchControl (раздел 4.4). При
    старте закрываются незакрытые сессии прошлого запуска (задача 5).
    """
    global _scheduler, _scheduler_error
    if _scheduler is not None:
        return _scheduler
    if _scheduler_error:
        return None
    with _scheduler_lock:
        if _scheduler is not None:
            return _scheduler
        if _scheduler_error:
            return None
        try:
            _scheduler = scheduler.Scheduler(ensure_settings(),
                                             local=get_local_db())
            _scheduler.recover_unfinished()
        except Exception as exc:                   # noqa: BLE001
            _scheduler_error = str(exc)
            logger.warning("Планировщик недоступен: %s", exc)
            return None
        return _scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Запуск и остановка фоновых потоков (этапы 4–7).

    Задача 5 (таблица 20): при scheduler_autostart=1 режим
    default_mode/default_measure_s/default_pause_s запускается сам;
    восстановление незакрытых сессий выполняется до автозапуска.
    Задачи 3 и 5 (таблица 21): роли и admin создаются при старте,
    retention-очистка гоняется по расписанию раз в сутки.
    """
    grab = watcher = sch = snap = None
    if not no_background_mode:
        sch = get_scheduler()           # восстановление сессий — задача 5
        grab = get_screen_grab()
        if grab is not None:
            grab.start()
        watcher = get_file_watcher()
        if watcher is not None:
            watcher.start()
        snap = get_measure_snap()
        if snap is not None:
            snap.start()
        if sch is not None:
            _scheduler_autostart(sch)
    _first_start_auth()                 # роли и admin (задача 5, таблица 21)
    _retention_loop = threading.Thread(
        target=_retention_daemon, daemon=True, name="retention")
    _retention_loop.start()
    yield
    if watcher is not None:
        watcher.stop()
    if grab is not None:
        grab.stop()
    if snap is not None:
        snap.stop()
    if sch is not None:
        sch.stop()                      # активная сессия закрывается с пометкой


def _mysql_connect_factory():
    """Фабрика подключений MySQL для auth и очистки (на время операции)."""
    s = ensure_settings()

    def connect():
        my = db.MySQL(s)
        my.connect()
        return my
    return connect


def _first_start_auth() -> None:
    """Задача 5 (таблица 21): роли и admin при первом старте.

    MySQL не настроена — сообщение в журнале, приложение работает
    (NFR-03); при появлении сервера admin создаётся при перезапуске.
    """
    try:
        authenticator = Authenticator(ensure_settings(),
                                      connect=_mysql_connect_factory())
        info = authenticator.ensure_roles_and_admin()
        logger.info("Первый старт: роли (%d), пользователей — %d",
                    info["roles"], info["users"])
    except AuthUnavailableError as exc:
        logger.warning("Роли/admin не созданы: %s", exc)


def _retention_daemon() -> None:
    """Задача 3 (таблица 21): retention-очистка раз в сутки.

    Первый прогон — сразу при старте (недоочищенное за время простоя),
    далее каждые 24 ч. MySQL недоступна — попытка повторится через
    сутки, ошибки не прерывают приложение (NFR-03): поток цикла
    переживает любой отказ (в том числе запись события в резерв).
    """
    day_s = 24 * 3600
    while True:
        s = ensure_settings()
        days = config_loader.get_int(s, "cleanup_retention_days", 90)
        if days > 0:
            try:
                my = db.MySQL(s)
                try:
                    my.connect()
                    report = db.cleanup_expired(my, days)
                finally:
                    my.close()
                if not report.get("error"):
                    local = get_local_db()
                    if local is not None:
                        try:
                            local.add_event(
                                "INFO", "db",
                                f"Retention-очистка: удалено строк — "
                                f"{report['deleted']}")
                        except local_db.LocalDBError as exc:
                            logger.error("Событие не записано в резерв: %s",
                                         exc)
            except Exception as exc:                     # noqa: BLE001
                logger.warning("Retention-очистка пропущена: %s", exc)
        time.sleep(day_s)


def _scheduler_autostart(sch: scheduler.Scheduler) -> None:
    """Автозапуск режима из settings.cfg — задача 5 (таблица 20).

    Ошибки автозапуска (например, неверный default_mode) журналируются
    и не мешают старту приложения (NFR-03).
    """
    s = ensure_settings()
    if not config_loader.get_bool(s, "scheduler_autostart", False):
        return
    mode = s.get("default_mode", "single")
    measure_s = config_loader.get_int(s, "default_measure_s", 3600)
    pause_s = config_loader.get_int(s, "default_pause_s", 0)
    try:
        sch.command_start(mode, measure_s, pause_s)
        logger.info("Автозапуск: режим %s, T=%d с, P=%d с",
                    mode, measure_s, pause_s)
    except scheduler.SchedulerError as exc:
        logger.error("Автозапуск не выполнен: %s", exc)


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Управление измерениями компаратора-анализатора фазового VCH-325",
    lifespan=lifespan,
)
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


# --- Авторизация (этап 7, задачи 4–5, таблица 21) ---------------------------

_auth: Optional[Authenticator] = None
_auth_error: str = ""
_auth_lock = threading.Lock()

SESSION_COOKIE = "vch325_session"


def get_auth() -> Optional[Authenticator]:
    """Аутентификатор — один на процесс; MySQL — на время операции."""
    global _auth, _auth_error
    if _auth is not None:
        return _auth
    if _auth_error:
        return None
    with _auth_lock:
        if _auth is not None:
            return _auth
        if _auth_error:
            return None
        try:
            _auth = Authenticator(ensure_settings(),
                                  connect=_mysql_connect_factory())
        except Exception as exc:                     # noqa: BLE001
            logger.error("Инициализация авторизации не удалась: %s", exc)
            _auth_error = str(exc)
            return None
        return _auth


def _current_user(request: Request) -> Optional[Dict[str, object]]:
    """Пользователь cookie-сессии или None (панель доступна и так)."""
    auth = get_auth()
    if auth is None:
        return None
    return auth.session(request.cookies.get(SESSION_COOKIE))


def _require_role(request: Request, *roles: str) -> Dict[str, object]:
    """Только указанные роли; иначе 401/403 (механизм этапа 8)."""
    auth = get_auth()
    if auth is None:
        raise HTTPException(503, "авторизация недоступна — смотрите журнал")
    user = auth.session(request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(401, "требуется вход (POST /api/login)")
    if roles and user.get("role") not in roles:
        raise HTTPException(403, "недостаточно прав: " + ", ".join(roles))
    return user


@app.post("/api/login")
async def api_login(request: Request):
    """Вход: {login, password} → HttpOnly-cookie на auth_session_hours.

    Ошибки: 401 — неверная пара, 429 — лимит попыток, 503 — MySQL
    недоступна (измерения не затрагиваются, NFR-03).
    """
    auth = get_auth()
    if auth is None:
        raise HTTPException(503, "авторизация недоступна")
    try:
        body = await request.json()
    except Exception:                              # noqa: BLE001
        raise HTTPException(422, "тело запроса — JSON с login и password")
    login_name = str(body.get("login", "")).strip()
    password = str(body.get("password", ""))
    if not login_name or not password:
        raise HTTPException(422, "укажите login и password")
    try:
        data = auth.login(login_name, password)
    except TooManyAttemptsError as exc:
        raise HTTPException(429, str(exc))
    except AuthError as exc:
        raise HTTPException(401, str(exc))
    except AuthUnavailableError as exc:
        raise HTTPException(503, str(exc))
    response = JSONResponse({"ok": True, **{k: data[k] for k in
                                            ("login", "full_name", "role",
                                             "expires_s")}})
    response.set_cookie(
        SESSION_COOKIE, data["session_id"],
        max_age=data["expires_s"], httponly=True, samesite="lax")
    return response


@app.post("/api/logout")
def api_logout(request: Request):
    """Выход: сессия удаляется, cookie сбрасывается."""
    auth = get_auth()
    if auth is not None:
        auth.logout(request.cookies.get(SESSION_COOKIE))
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/api/me")
def api_me(request: Request):
    """Текущий пользователь cookie-сессии (None — не входил)."""
    user = _current_user(request)
    if user is None:
        return {"authenticated": False}
    return {"authenticated": True,
            "login": user["login"], "full_name": user["full_name"],
            "role": user["role"]}


@app.post("/api/db/cleanup")
def api_db_cleanup(request: Request):
    """Retention-очистка (Администратор, задача 3): удаление строк
    старше cleanup_retention_days из vch325_spectrum_full/samples."""
    user = _require_role(request, ensure_settings().get(
        "auth_admin_role", "Администратор"))
    s = ensure_settings()
    days = config_loader.get_int(s, "cleanup_retention_days", 90)
    try:
        my = db.MySQL(s)
        try:
            my.connect()
            report = db.cleanup_expired(my, days)
        finally:
            my.close()
    except db.MySQLUnavailableError as exc:
        raise HTTPException(503, str(exc))
    logger.info("Очистка запущена %s: %s", user["login"], report)
    return report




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


# --- Настройки в интерфейсе: БД и расположение файлов (/settings) ------------

SETTINGS_KEYS_DB = ("host", "port", "user", "password", "database", "charset")
SETTINGS_KEYS_PATHS = ("data_dir", "dat_dir", "txt_dir", "screens_dir",
                       "archive_dir")


@app.get("/settings")
def settings_page(request: Request):
    """Страница настроек: индикация и изменение настроек БД и путей файлов.

    Значения подставляются из текущих настроек (пароль не отдаётся —
    поле пустое, «оставьте пустым, чтобы не менять»); проверка/сохранение —
    кнопками через /api/settings/test-db и /api/settings.
    """
    s = ensure_settings()
    db_ok, db_message = db.check_connection(s)
    screenshot_min = config_loader.get_int(s, "screenshot_interval_s", 60) // 60
    measurement_min = config_loader.get_int(
        s, "measurement_interval_s", 300) // 60
    return templates.TemplateResponse(request, "settings.html", {
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "db_ok": db_ok,
        "db_message": db_message,
        "values": {
            "host": s.get("host", ""),
            "port": s.get("port", ""),
            "user": s.get("user", ""),
            "database": s.get("database", ""),
            "charset": s.get("charset", ""),
            "data_dir": s.get("data_dir", ""),
            "dat_dir": s.get("dat_dir", ""),
            "txt_dir": s.get("txt_dir", ""),
            "screens_dir": s.get("screens_dir", ""),
            "archive_dir": s.get("archive_dir", ""),
            "screenshot_interval_min": screenshot_min,
            "measurement_interval_min": measurement_min,
            "rotate_files_on_start": config_loader.get_bool(
                s, "rotate_files_on_start", True),
        },
        "password_set": not config_loader.is_placeholder(s.get("password")),
    })


@app.get("/api/settings")
def api_settings():
    """Текущие настройки БД, путей и интервалов; пароль не отдаётся."""
    s = ensure_settings()
    db_ok, db_message = db.check_connection(s)
    paths = {key: s.get(key, "") for key in SETTINGS_KEYS_PATHS}
    dirs_exist = {}
    for key in SETTINGS_KEYS_PATHS:
        raw = str(s.get(key, "")).strip()
        dirs_exist[key] = bool(
            raw and Path(config_loader.resolve_path(raw)).is_dir())
    return {
        "db": {"host": s.get("host", ""), "port": s.get("port", ""),
                "user": s.get("user", ""),
                "database": s.get("database", ""),
                "charset": s.get("charset", ""),
                "password_set": not config_loader.is_placeholder(
                    s.get("password")),
                "ok": db_ok, "message": db_message},
        "paths": paths,
        "dirs_exist": dirs_exist,
        "effective": {
            "dat_dir": config_loader.effective_dir(s, "dat_dir"),
            "txt_dir": config_loader.effective_dir(s, "txt_dir"),
        },
        "intervals": {
            "screenshot_interval_s": config_loader.get_int(
                s, "screenshot_interval_s", 60),
            "screenshot_interval_min": config_loader.get_int(
                s, "screenshot_interval_s", 60) // 60,
            "measurement_interval_s": config_loader.get_int(
                s, "measurement_interval_s", 300),
            "measurement_interval_min": config_loader.get_int(
                s, "measurement_interval_s", 300) // 60,
        },
        "rotate_files_on_start": config_loader.get_bool(
            s, "rotate_files_on_start", True),
        "settings_file": str(settings_path or (BASE_DIR / "settings.cfg")),
    }


@app.post("/api/settings")
async def api_settings_save(request: Request):
    """Сохранение настроек БД и путей файлов: settings.cfg + применение на лету.

    Тело — JSON: host/port/user/password/database/charset,
    data_dir/dat_dir/txt_dir/screens_dir/archive_dir,
    screenshot_interval_min и measurement_interval_min (в минутах),
    rotate_files_on_start. Пустой пароль — прежний не меняется.
    Фоновые потоки, зависящие от настроек, перезапускаются; активное
    измерение не затрагивается.
    """
    try:
        body = await request.json()
    except Exception:                              # noqa: BLE001
        raise HTTPException(422, "тело запроса — JSON с настройками")
    if not isinstance(body, dict):
        raise HTTPException(422, "тело запроса — JSON с настройками")
    updates, error = _validate_settings_body(body)
    if error:
        raise HTTPException(422, error)
    applied = _save_and_apply_settings(updates)
    return {"ok": True, "saved": sorted(updates), "applied": applied}


def _validate_settings_body(body: Dict) -> tuple:
    """Проверка полей /api/settings; возвращает (updates, ошибка | None)."""
    updates: Dict[str, str] = {}
    for key in ("host", "user", "database", "charset", "data_dir",
                "dat_dir", "txt_dir", "screens_dir", "archive_dir"):
        if key in body:
            updates[key] = str(body[key]).strip()
    if "port" in body:
        try:
            port = int(str(body["port"]).strip())
        except (TypeError, ValueError):
            return {}, "port — целое число 1–65535"
        if not 1 <= port <= 65535:
            return {}, "port вне диапазона 1–65535"
        updates["port"] = str(port)
    if "password" in body and str(body["password"]).strip():
        updates["password"] = str(body["password"])
    for key, seconds_key in (("screenshot_interval_min",
                             "screenshot_interval_s"),
                            ("measurement_interval_min",
                             "measurement_interval_s")):
        if key in body:
            try:
                minutes = int(str(body[key]).strip())
            except (TypeError, ValueError):
                return {}, f"{key} — целое число минут"
            if minutes < 0 or minutes > 1440:
                return {}, f"{key} вне диапазона 0–1440 минут"
            updates[seconds_key] = str(minutes * 60)
    if "rotate_files_on_start" in body:
        updates["rotate_files_on_start"] = (
            "1" if body["rotate_files_on_start"] in
            (True, 1, "1", "true", "да", "on") else "0")
    return updates, None


def _save_and_apply_settings(updates: Dict[str, str]) -> Dict[str, object]:
    """Сохраняет settings.cfg и применяет изменения без перезапуска.

    Глобальный словарь настроек обновляется на месте (его держат фабрики
    подключений MySQL), кэш проверки БД сбрасывается, фоновые потоки
    захвата скринов, мониторинга папок и срезов данных пересоздаются;
    планировщик перечитывает ключи динамически (snapshot_interval_s,
    rotate_files_on_start).
    """
    path = settings_path or (BASE_DIR / "settings.cfg")
    merged = config_loader.save_settings(str(path), updates)
    ensure_settings().update(merged)
    db.reset_cache()
    restarted = _restart_workers_after_settings()
    logger.info("Настройки из интерфейса сохранены (%s); перезапущено: %s",
                ", ".join(sorted(updates)) or "—",
                ", ".join(restarted) or "—")
    return {"restarted": restarted, "settings_file": str(path)}


def _restart_workers_after_settings() -> List[str]:
    """Перезапуск фоновых потоков с новыми настройками (кроме планировщика).

    Потоки, копирующие настройки при создании (захват скринов, мониторинг
    папок, срезы данных), пересоздаются; планировщик не прерывается — его
    словарь настроек обновляется на месте.
    """
    restarted: List[str] = []
    for name, attr, err_attr, factory in (
            ("file_watcher", "_file_watcher", "_file_watcher_error",
             get_file_watcher),
            ("screen_grab", "_screen_grab", "_screen_grab_error",
             get_screen_grab),
            ("measure_snap", "_measure_snap", "_measure_snap_error",
             get_measure_snap)):
        worker = globals()[attr]
        if worker is None:
            continue
        was_running = bool(worker.running)
        try:
            worker.stop()
        except Exception:                          # noqa: BLE001
            pass
        globals()[attr] = None
        globals()[err_attr] = ""
        if was_running and not no_background_mode:
            fresh = factory()
            if fresh is not None:
                fresh.start()
                restarted.append(name)
    if _scheduler is not None:
        _scheduler.settings.update(ensure_settings())
        restarted.append("scheduler_settings")
    return restarted


@app.post("/api/settings/test-db")
async def api_settings_test_db(request: Request):
    """Проверка предложенных параметров MySQL без сохранения настроек."""
    try:
        body = await request.json()
    except Exception:                              # noqa: BLE001
        raise HTTPException(422, "тело запроса — JSON с параметрами MySQL")
    if not isinstance(body, dict):
        raise HTTPException(422, "тело запроса — JSON с параметрами MySQL")
    s = dict(ensure_settings())
    for key in ("host", "user", "database", "charset"):
        if key in body:
            value = str(body[key]).strip()
            if value:
                s[key] = value
    if "port" in body and str(body["port"]).strip():
        try:
            port = int(str(body["port"]).strip())
        except (TypeError, ValueError):
            raise HTTPException(422, "port — целое число 1–65535")
        if not 1 <= port <= 65535:
            raise HTTPException(422, "port вне диапазона 1–65535")
        s["port"] = str(port)
    if "password" in body and str(body["password"]).strip():
        s["password"] = str(body["password"])
    ok, message = db.check_connection(s, timeout_s=3.0, use_cache=False)
    return {"ok": ok, "message": message}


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


# --- Планировщик режимов (этап 6, таблица 20) -------------------------------

@app.get("/api/scheduler/status")
def api_scheduler_status():
    """Состояние планировщика для панели: режим, фаза, остаток (задача 4)."""
    if _scheduler is None:
        return {"available": False,
                "error": _scheduler_error or "планировщик не создан"}
    data = {"available": True}
    data.update(_scheduler.command_status())
    return data


@app.post("/api/scheduler/start")
async def api_scheduler_start(request: Request):
    """Команда «Старт»: режим single|cycle|continuous, T и P (задача 2).

    Валидация — scheduler.validate_params (T 1–86 400 с, P 0–86 400 с);
    конфликтные команды — 409, неверные параметры — 422 (таблица 20).
    """
    if _scheduler is None:
        raise HTTPException(503, "планировщик недоступен — смотрите журнал")
    try:
        body = await request.json()
    except Exception:                              # noqa: BLE001
        raise HTTPException(422, "тело запроса — JSON с mode/measure_s")
    mode = body.get("mode", "")
    measure_s = body.get("measure_s")
    pause_s = body.get("pause_s", 0)
    cycles = body.get("cycles")
    try:
        scheduler.validate_params(mode, measure_s, pause_s, cycles)
    except (scheduler.SchedulerError, TypeError) as exc:
        raise HTTPException(422, str(exc))
    try:
        return _scheduler.command_start(mode, int(measure_s),
                                        int(pause_s), cycles)
    except scheduler.SchedulerError as exc:
        raise HTTPException(409, str(exc))


@app.post("/api/scheduler/stop")
def api_scheduler_stop():
    """Команда «Стоп»: работает в любом режиме и фазе (раздел 4.4)."""
    if _scheduler is None:
        raise HTTPException(503, "планировщик недоступен — смотрите журнал")
    try:
        return _scheduler.command_stop()
    except scheduler.SchedulerError as exc:
        raise HTTPException(409, str(exc))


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


@app.get("/api/screenshots/last")
def api_screenshots_last():
    """Последний скрин: метаданные и наличие блоба в MySQL (индикация)."""
    s = ensure_settings()
    blob = db.fetch_latest_screenshot_blob(s)
    grab = get_screen_grab()
    local = get_local_db()
    last = dict(grab.last) if grab and grab.last else None
    if last is None and local is not None:
        shots = local.recent_screenshots(1)
        if shots:
            last = dict(shots[0])
    return {"mysql_blob": {"available": blob is not None,
                           "ts": blob["ts"] if blob else None},
            "last": last}


@app.get("/api/screenshots/last/image")
def api_screenshots_last_image():
    """PNG последнего скрина: из MySQL при доступности, иначе локальный файл.

    Интерфейс показывает последний скрин (панель и /live) даже при
    недоступной БД — раздаётся локальный PNG из screens_dir.
    """
    s = ensure_settings()
    blob = db.fetch_latest_screenshot_blob(s)
    if blob is not None and blob.get("png"):
        return Response(content=blob["png"], media_type="image/png")
    root = Path(config_loader.resolve_path(
        s.get("screens_dir", r".\screens"))).resolve()
    rel_path = None
    grab = get_screen_grab()
    local = get_local_db()
    if grab is not None and grab.last:
        rel_path = grab.last.get("path")
    if not rel_path and local is not None:
        shots = local.recent_screenshots(1)
        if shots:
            rel_path = shots[0].get("path")
    if rel_path:
        target = (root / str(rel_path)).resolve()
        if (root == target or root in target.parents) and target.is_file():
            return FileResponse(str(target), media_type="image/png")
    raise HTTPException(status_code=404, detail="Скринов ещё нет")


# --- Срезы данных измерения (каждые N минут — отдельная таблица) -------------

@app.get("/api/measurements")
def api_measurements():
    """Срезы данных измерения: состояние таймера и последний срез (панель)."""
    snap = get_measure_snap()
    local = get_local_db()
    last = local.last_measurement_snapshot() if local else None
    state = {
        "enabled": bool(snap and snap.interval_s > 0),
        "interval_s": snap.interval_s if snap else 0,
        "running": snap.running if snap else False,
        "written": snap.written if snap else 0,
        "in_db": snap.in_db if snap else 0,
        "failed": snap.failed if snap else 0,
        "txt_dir": str(snap.txt_dir) if snap else "",
    }
    return {"state": state, "last": last}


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
        "dirs": [{"label": label, "path": str(directory)}
                 for label, directory in getattr(watcher, "watch_dirs", [])]
                 if watcher else [],
        "stable_s": watcher.stable_s if watcher else 0,
        "tracked": len(watcher._tracked) if watcher else 0,
        "processed": len(watcher.processed) if watcher else 0,
        "errors": watcher.errors if watcher else 0,
    }
    return {"state": state, "files": files}


# --- Веб-интерфейс этапа 8 (таблица 22) ----------------------------------------

MODE_LABELS = {"single": "разовый", "cycle": "цикл",
               "continuous": "непрерывный"}


def _q(request: Request, name: str, default: str = "") -> str:
    return str(request.query_params.get(name, default)).strip()


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    """Страница входа (таблица 19: POST формы → /api/login)."""
    user = _current_user(request)
    if user is not None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {
        "app_name": APP_NAME, "version": APP_VERSION,
        "error": _q(request, "error"),
    })


@app.post("/login-form")
async def login_form(request: Request):
    """Обработка формы входа: HTML-POST → cookie → редирект."""
    auth = get_auth()
    if auth is None:
        return RedirectResponse(
            "/login?error=" + quote("авторизация недоступна"), status_code=303)
    body = await request.form()
    login_name = str(body.get("login", "")).strip()
    password = str(body.get("password", ""))
    target = str(body.get("next", "/") or "/")
    if not target.startswith("/"):
        target = "/"
    try:
        data = auth.login(login_name, password)
    except TooManyAttemptsError as exc:
        return RedirectResponse(
            "/login?error=" + quote(str(exc)), status_code=303)
    except AuthError:
        return RedirectResponse(
            "/login?error=" + quote("неверный логин или пароль"),
            status_code=303)
    except AuthUnavailableError as exc:
        return RedirectResponse(
            "/login?error=" + quote(str(exc)), status_code=303)
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        SESSION_COOKIE, data["session_id"],
        max_age=data["expires_s"], httponly=True, samesite="lax")
    logger.info("Вход (форма): %s", login_name)
    return response


@app.get("/logout")
def logout_link(request: Request):
    """Ссылка выхода на страницах: удаляет сессию и cookie."""
    auth = get_auth()
    if auth is not None:
        auth.logout(request.cookies.get(SESSION_COOKIE))
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/sessions")
def sessions_page(request: Request):
    """История сессий: фильтры по датам и режиму, пагинация (задача 3)."""
    local = get_local_db()
    date_from, date_to = _q(request, "from"), _q(request, "to")
    mode = _q(request, "mode") or None
    page = max(1, _q(request, "page", "1") and int(_q(request, "page", "1") or 1))
    per_page = 20
    total = local.count_sessions(date_from, date_to, mode) if local else 0
    rows = (local.list_sessions(date_from, date_to, mode, per_page,
                                 (page - 1) * per_page)
            if local else [])
    return templates.TemplateResponse(request, "sessions.html", {
        "app_name": APP_NAME, "version": APP_VERSION,
        "rows": rows, "total": total, "page": page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "mode_labels": MODE_LABELS,
        "f_from": date_from, "f_to": date_to, "f_mode": mode or "",
    })


@app.get("/sessions/{session_id}")
def session_card(request: Request, session_id: int):
    """Карточка сессии: параметры, результаты, графики, скрины (задача 4)."""
    local = get_local_db()
    sess = local.get_session(session_id) if local else None
    if sess is None:
        raise HTTPException(404, "сессия не найдена")
    results = (local.session_results(session_id) if local
               else {"skdo": [], "fsh": [], "measurements": [],
                     "screenshots": []})
    return templates.TemplateResponse(request, "session.html", {
        "app_name": APP_NAME, "version": APP_VERSION,
        "sess": sess, "mode_label": MODE_LABELS.get(sess["mode"],
                                                   sess["mode"]),
        "skdo": results["skdo"], "fsh": results["fsh"],
        "screenshots": results["screenshots"],
        "measurements": results["measurements"][:500],
        "session_id": session_id,
    })


@app.get("/sessions/{session_id}/export.csv")
def session_export_csv(session_id: int):
    """Экспорт результатов сессии в CSV utf-8-sig для Excel (задача 4,
    FR-11: ключевые точки, СКДО, ФШ — срезы таблиц v1.2)."""
    local = get_local_db()
    if local is None or local.get_session(session_id) is None:
        raise HTTPException(404, "сессия не найдена")
    results = local.session_results(session_id)
    import io
    buf = io.StringIO()
    buf.write("Категория;Метка;X;Y\r\n")
    for r in results["skdo"]:
        buf.write(f"СКДО;фильтр {r['filter']} tau {r['tau_s']:.0f} с;"
                  f";{r['value']:.6e}\r\n")
    for r in results["fsh"]:
        buf.write(f"ФШ;{r['curve']} {r['offset_hz']:.0f} Гц;"
                  f"{r['level_db']:.4f}\r\n")
    for m in results["measurements"]:
        buf.write(f"{m['kind']};{m['label']};{m['x']:.6g};{m['y']:.6g}\r\n")
    data = buf.getvalue().encode("utf-8-sig")
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition":
                 f'attachment; filename="session_{session_id}.csv"'})


@app.get("/log")
def log_page(request: Request):
    """Журнал событий: фильтры по уровню и источнику (задача 5)."""
    local = get_local_db()
    level, source = _q(request, "level") or None, _q(request, "source") or None
    page = max(1, int(_q(request, "page", "1") or 1))
    per_page = 50
    total = local.count_events(level, source) if local else 0
    rows = (local.list_events(level, source, per_page,
                              (page - 1) * per_page) if local else [])
    return templates.TemplateResponse(request, "log.html", {
        "app_name": APP_NAME, "version": APP_VERSION,
        "rows": rows, "total": total, "page": page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "f_level": level or "", "f_source": source or "",
    })


@app.get("/api/sessions")
def api_sessions(request: Request):
    """GET /api/sessions?from&to&page — список сессий (таблица 12)."""
    local = get_local_db()
    if local is None:
        return {"sessions": [], "total": 0}
    date_from, date_to = _q(request, "from"), _q(request, "to")
    mode = _q(request, "mode") or None
    page = max(1, int(_q(request, "page", "1") or 1))
    per_page = 50
    total = local.count_sessions(date_from, date_to, mode)
    rows = local.list_sessions(date_from, date_to, mode, per_page,
                               (page - 1) * per_page)
    return {"sessions": rows, "total": total, "page": page}


@app.get("/api/sessions/{session_id}/values")
def api_session_values(session_id: int):
    """Значения сессии: СКДО, ФШ, события (таблица 12)."""
    local = get_local_db()
    if local is None or local.get_session(session_id) is None:
        raise HTTPException(404, "сессия не найдена")
    return local.session_results(session_id)


# --- Собственные графики (этап 9, таблица 23) ---------------------------------

@app.get("/plots/spectrum")
def api_plot_spectrum():
    """PNG «Спектр» по последнему CSV в data_dir (задача 1)."""
    s = ensure_settings()
    path = _latest_data_file(s, ".csv")
    if path is None:
        raise HTTPException(404, "CSV спектров в папке данных нет")
    return Response(content=plots.plot_from_file(str(path)),
                    media_type="image/png")


@app.get("/plots/skdo")
def api_plot_skdo():
    """PNG «СКДО и кросс-СКДО» по последним ch0/ch1 (задача 2)."""
    s = ensure_settings()
    ch0 = _latest_data_file(s, "ch0.txt")
    ch1 = _latest_data_file(s, "ch1.txt")
    values0 = _channel_values(ch0)
    values1 = _channel_values(ch1)
    if not values0 and not values1:
        raise HTTPException(404, "файлы каналов в папке данных нет")
    return Response(content=plots.plot_skdo(values0, values1),
                    media_type="image/png")


@app.get("/plots/readouts")
def api_plot_readouts():
    """PNG «Отсчёты частоты и фазы» по последним ch0/ch1 (задача 3)."""
    s = ensure_settings()
    ch0 = _latest_data_file(s, "ch0.txt")
    ch1 = _latest_data_file(s, "ch1.txt")
    values0 = _channel_values(ch0)
    values1 = _channel_values(ch1)
    if not values0 and not values1:
        raise HTTPException(404, "файлы каналов в папке данных нет")
    return Response(content=plots.plot_readouts(values0, values1),
                    media_type="image/png")


@app.get("/sessions/{session_id}/plot/{kind}")
def api_session_plot(session_id: int, kind: str):
    """PNG графика сессии: spectrum | skdo | readouts (задача 4)."""
    local = get_local_db()
    if local is None or local.get_session(session_id) is None:
        raise HTTPException(404, "сессия не найдена")
    if kind not in ("spectrum", "skdo", "readouts"):
        raise HTTPException(422, "kind: spectrum, skdo или readouts")
    results = local.session_results(session_id)
    meas = results["measurements"]
    spec_points = [m for m in meas if m["kind"] == "spectrum"]
    if kind == "spectrum" and spec_points:
        from parsers import SpectrumData
        # сетка частот и кривые собираются порознь: сетка — все x первой
        # кривой (кривые спектра разделяют одну сетку CSV), кривые
        # обрезаются до общей длины (выборка LIMIT может быть неполной)
        curves: Dict[str, List[float]] = {}
        xs: Dict[str, List[float]] = {}
        for m in spec_points:
            curves.setdefault(m["label"], []).append(float(m["y"]))
            xs.setdefault(m["label"], []).append(float(m["x"]))
        grid = xs[next(iter(xs))]
        size = min(len(values) for values in curves.values())
        spectrum = SpectrumData(
            f"session_{session_id}", grid[:size],
            {label: values[:size] for label, values in curves.items()})
        return Response(content=plots.plot_spectrum(spectrum),
                        media_type="image/png")
    ch0 = [float(m["y"]) for m in meas
           if m["kind"] == "sample" and m["label"] == "ch0"]
    ch1 = [float(m["y"]) for m in meas
           if m["kind"] == "sample" and m["label"] == "ch1"]
    if kind == "readouts":
        return Response(content=plots.plot_readouts(ch0, ch1),
                        media_type="image/png")
    return Response(content=plots.plot_skdo(ch0, ch1),
                    media_type="image/png")


def _latest_data_file(settings: Dict[str, str], suffix: str) -> Optional[Path]:
    """Последний файл данных с суффиксом в папках наблюдения (для графиков).

    Файлы каналов ch0/ch1.txt ищутся в txt_dir, спектры CSV — в dat_dir
    (.dat/.inf/.csv); пустые ключи означают общую data_dir (совместимость:
    все форматы в одной папке).
    """
    if suffix.lower().endswith(".txt"):
        directories = [config_loader.effective_dir(settings, "txt_dir")]
    else:
        directories = [config_loader.effective_dir(settings, "dat_dir")]
    files: List[Path] = []
    for directory in directories:
        if not directory:
            continue
        try:
            files += [f for f in Path(directory).rglob("*")
                      if f.is_file() and f.name.lower().endswith(
                          suffix.lower().lstrip("."))]
        except OSError:
            continue
    if not files:
        return None
    return max(files, key=lambda f: f.stat().st_mtime)


def _channel_values(path: Optional[Path]) -> List[float]:
    if path is None:
        return []
    try:
        import parsers
        return parsers.parse_channel_txt(str(path)).values
    except Exception as exc:                        # noqa: BLE001
        logger.warning("Канал %s не прочитан: %s", path, exc)
        return []


# --- Запуск -----------------------------------------------------------------

# Порт веб-интерфейса по умолчанию — 18000. Прежний 8000 в Windows часто
# попадает в зарезервированные ОС диапазоны (Hyper-V/WSL): bind падает с
# Errno 10048 (WSAEADDRINUSE) даже когда netstat не показывает слушателя.
# Диапазоны можно проверить: netsh interface ipv4 show excludedportrange
# protocol=tcp — старое значение 8000 мигрирует на 18000 (см. _resolve_web_port).
DEFAULT_WEB_PORT = 18000
LEGACY_WEB_PORT = "8000"


def _resolve_web_port(cli_port: Optional[int], s: Dict[str, str]) -> int:
    """Порт веб-интерфейса: --port переопределяет settings.cfg.

    settings.cfg, созданный прежней версией с web_port=8000 (старое
    умолчание), переписывается на 18000 при запуске без --port: порт
    8000 в Windows часто занят или зарезервирован (Hyper-V/WSL) без
    слушателя. Явный --port 8000 по-прежнему возможен.
    """
    if cli_port is not None:
        return cli_port
    raw = str(s.get("web_port", "")).strip()
    if raw == LEGACY_WEB_PORT:
        path = settings_path or (BASE_DIR / "settings.cfg")
        try:
            config_loader.save_settings(
                str(path), {"web_port": str(DEFAULT_WEB_PORT)})
            s["web_port"] = str(DEFAULT_WEB_PORT)
            logger.warning(
                "web_port=8000 (старый порт по умолчанию) заменён на %d "
                "в settings.cfg: в Windows порт 8000 часто занят или "
                "зарезервирован (Hyper-V/WSL) без слушателя",
                DEFAULT_WEB_PORT)
        except Exception as exc:                     # noqa: BLE001
            logger.warning("web_port=8000: settings.cfg не переписан (%s) "
                           "— в этом запуске порт %d", exc, DEFAULT_WEB_PORT)
        return DEFAULT_WEB_PORT
    return config_loader.get_int(s, "web_port", DEFAULT_WEB_PORT)


def _port_available(host: str, port: int) -> bool:
    """Проверка привязки порта до старта uvicorn: занятый порт —
    понятное сообщение вместо стека bind-исключения (Errno 10048)."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, port))
        return True
    except OSError:
        return False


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
    port = _resolve_web_port(args.port, s)
    logger.info("Веб-интерфейс: http://%s:%d", host, port)
    if not _port_available(host, port):
        logger.error(
            "Порт %d занят или зарезервирован ОС (bind не удался). "
            "Проверьте: netstat -ano | findstr :%d и "
            "netsh interface ipv4 show excludedportrange protocol=tcp "
            "(Windows резервирует диапазоны портов для Hyper-V/WSL "
            "даже без слушателя). Смените web_port в settings.cfg "
            "или укажите --port.", port, port)
        return 2
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
