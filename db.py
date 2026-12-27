"""MySQL для VCH325-WEB: подключение, проверка доступности, запись.

Этап 1 (задача 4): проверка доступности БД для панели — без
исключений и с кэшем, чтобы страница не ждала таймаут подключения.
Состояние выводится на панель, ошибки попадают в журнал; приложение
стартует и работает при полностью не настроенной или недоступной БД
(раздел 4.5 плана: сбой MySQL никогда не останавливает приложение).

План v1.1 (задачи 7.6–7.8): класс MySQL — подключение по settings.cfg,
автосоздание схемы базы vch325 из tools/create_tables.sql, батч-запись
(INSERT IGNORE — защита от дублей, REPLACE INTO — полная перезапись),
переподключение с повторами; sync_from_sqlite() — ядро команды
перезаписи из локального резерва (local_db.py) в MySQL.

Дальнейшая реализация — этап 7 плана (раздел 9.8): retention-очистка,
авторизация. Отказ MySQL никогда не прерывает измерения (NFR-03):
данные копятся в резерве и переносятся командой db_sync.py.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import config_loader
import local_db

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
            connection_timeout=int(timeout_s),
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


def reset_cache() -> None:
    """Сброс кэша проверки — после смены настроек БД из интерфейса /settings."""
    _cache.update(ts=0.0, ok=False, message="")


# --- Класс MySQL: схема и батч-запись (план v1.1, задачи 7.6–7.7) ---------

class MySQLUnavailableError(RuntimeError):
    """MySQL недоступна: сообщение объясняет, что данные в резерве не потеряны."""


SCHEMA_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tools", "create_tables.sql")


# Дополнительные таблицы (скрины-блобы и срезы данных измерения): создаются
# отдельно от полного файла схемы, чтобы писать их при первом обращении —
# «таблицу создаём, если её нет». Те же операторы включены в
# tools/create_tables.sql (ensure_schema — полная схема).
EXTRA_TABLES_DDL = """
CREATE TABLE IF NOT EXISTS vch325_screenshot_blobs (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    kind         VARCHAR(16) NOT NULL,
    path         VARCHAR(512) NULL,
    png          MEDIUMBLOB NOT NULL,
    size_bytes   INT NOT NULL,
    KEY idx_blobs_ts (ts)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;
CREATE TABLE IF NOT EXISTS vch325_measurement_snapshots (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    ch0_last     DOUBLE NULL,
    ch0_mean     DOUBLE NULL,
    ch0_count    BIGINT NULL,
    ch1_last     DOUBLE NULL,
    ch1_mean     DOUBLE NULL,
    ch1_count    BIGINT NULL,
    vch_running  TINYINT NULL,
    vch_elapsed_s BIGINT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_snapshots_ts (ts)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;
"""


def statements_from_sql(text: str) -> List[str]:
    """Операторы из SQL-файла: разбивка по «;» с отбрасыванием комментариев."""
    statements: List[str] = []
    for chunk in text.split(";"):
        lines = [ln for ln in chunk.splitlines()
                 if ln.strip() and not ln.strip().startswith("--")]
        statement = "\n".join(lines).strip()
        if statement:
            statements.append(statement)
    return statements


class MySQL:
    """Подключение к серверу MySQL (стиль TCH2200) и запись в базу vch325.

    connect() подключается к серверу без имени базы (она может ещё не
    существовать) и повторяет попытки с паузами; ensure_schema() создаёт
    базу и таблицы операторами из tools/create_tables.sql. Все методы
    записи батчевые (executemany) — большие объёмы переносятся пакетами.
    """

    def __init__(self, settings: Dict[str, str]):
        self._settings = dict(settings)
        self._conn = None

    @property
    def database(self) -> str:
        return self._settings.get("database", "vch325")

    def connect(self, retries: int = 3, timeout_s: float = 5.0) -> None:
        """Подключение с повторами; при неудаче — MySQLUnavailableError."""
        try:
            import mysql.connector
        except ImportError as exc:
            raise MySQLUnavailableError(
                "не установлен модуль mysql-connector-python "
                "(pip install -r requirements.txt)") from exc
        last_error: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            try:
                self._conn = mysql.connector.connect(
                    host=self._settings.get("host", ""),
                    port=config_loader.get_int(self._settings, "port", 3306),
                    user=self._settings.get("user", ""),
                    password=self._settings.get("password", ""),
                    charset=self._settings.get("charset", "cp1251"),
                    connection_timeout=int(timeout_s),
                    autocommit=False,
                )
                return
            except Exception as exc:  # повторяем: сеть/сервер могут подняться
                last_error = exc
                if attempt < retries:
                    time.sleep(attempt)  # 1 с, 2 с, …
        raise MySQLUnavailableError(
            f"MySQL недоступна ({self._settings.get('host')}:{self._settings.get('port', 3306)}): "
            f"{last_error}. Проверьте host/port/user/password в settings.cfg. "
            "Данные сохранены в локальном резерве SQLite и будут перенесены "
            "командой python db_sync.py при восстановлении сервера.") from last_error

    def ensure_schema(self) -> None:
        """Создаёт базу vch325 и таблицы из tools/create_tables.sql (идемпотентно)."""
        if self._conn is None:
            raise MySQLUnavailableError("нет подключения к MySQL (сначала connect())")
        with open(SCHEMA_FILE, encoding="utf-8") as fh:
            statements = statements_from_sql(fh.read())
        cursor = self._conn.cursor()
        try:
            for statement in statements:
                cursor.execute(statement)
            self._conn.commit()
        except Exception as exc:
            try:
                self._conn.rollback()
            except Exception:
                pass
            raise MySQLUnavailableError(
                f"схема базы {self.database} не создана: {exc}") from exc
        finally:
            cursor.close()

    def ensure_extra_tables(self) -> None:
        """Создаёт таблицы блобов скринов и срезов измерений (идемпотентно).

        Отдельно от ensure_schema: запись скрина/среза в MySQL создаёт свою
        таблицу при первом обращении, не требуя полной схемы.
        """
        if self._conn is None:
            raise MySQLUnavailableError("нет подключения к MySQL (сначала connect())")
        cursor = self._conn.cursor()
        try:
            for statement in statements_from_sql(EXTRA_TABLES_DDL):
                cursor.execute(statement)
            self._conn.commit()
        except Exception as exc:
            try:
                self._conn.rollback()
            except Exception:
                pass
            raise MySQLUnavailableError(
                f"дополнительные таблицы не созданы: {exc}") from exc
        finally:
            cursor.close()

    def _bulk(self, table: str, columns: Sequence[str], rows: Sequence[Tuple],
              replace: bool) -> int:
        """Батч-запись: INSERT IGNORE (дубли пропускаются) или REPLACE."""
        if not rows:
            return 0
        cols = ", ".join(f"`{c}`" for c in columns)
        placeholder = ", ".join(["%s"] * len(columns))
        verb = "REPLACE INTO" if replace else "INSERT IGNORE INTO"
        sql = f"{verb} `{table}` ({cols}) VALUES ({placeholder})"
        cursor = self._conn.cursor()
        try:
            cursor.executemany(sql, rows)
            self._conn.commit()
            return cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else len(rows)
        except Exception as exc:
            try:
                self._conn.rollback()
            except Exception:
                pass
            raise MySQLUnavailableError(f"запись в {table} не выполнена: {exc}") from exc
        finally:
            cursor.close()

    def insert_many(self, table: str, columns: Sequence[str],
                    rows: Sequence[Tuple]) -> int:
        """INSERT IGNORE: повторная перезапись не создаёт дублей (задача 7.7)."""
        return self._bulk(table, columns, rows, replace=False)

    def replace_many(self, table: str, columns: Sequence[str],
                     rows: Sequence[Tuple]) -> int:
        """REPLACE INTO: полная перезапись строк значениями из резерва (--full)."""
        return self._bulk(table, columns, rows, replace=True)

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    # --- Скрины-блобы и срезы данных измерения (запись при доступности) ----

    def insert_screenshot_blob(self, session_id: Optional[int], ts: str,
                               kind: str, path: Optional[str],
                               png: bytes) -> None:
        """PNG-блоб скрина в vch325_screenshot_blobs (MEDIUMBLOB)."""
        if self._conn is None:
            raise MySQLUnavailableError("нет подключения к MySQL (сначала connect())")
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "INSERT INTO vch325_screenshot_blobs "
                "(session_id, ts, kind, path, png, size_bytes) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (session_id, ts, kind, path, png, len(png)))
            self._conn.commit()
        except Exception as exc:
            try:
                self._conn.rollback()
            except Exception:
                pass
            raise MySQLUnavailableError(
                f"скрин не записан в MySQL: {exc}") from exc
        finally:
            cursor.close()

    def latest_screenshot_blob(self) -> Optional[Dict[str, object]]:
        """Последний блоб скрина {ts, session_id, png} или None (таблица пуста)."""
        if self._conn is None:
            raise MySQLUnavailableError("нет подключения к MySQL (сначала connect())")
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT ts, session_id, png FROM vch325_screenshot_blobs "
                "ORDER BY id DESC LIMIT 1")
            row = cursor.fetchone()
        except Exception as exc:
            raise MySQLUnavailableError(
                f"последний скрин не прочитан из MySQL: {exc}") from exc
        finally:
            cursor.close()
        if row is None:
            return None
        return {"ts": row[0], "session_id": row[1], "png": row[2]}

    def insert_measurement_snapshot(self, row: Sequence,
                                    sqlite_rowid: Optional[int]) -> None:
        """Срез данных измерения в vch325_measurement_snapshots (INSERT IGNORE).

        row — (session_id, ts, ch0_last, ch0_mean, ch0_count, ch1_last,
        ch1_mean, ch1_count, vch_running, vch_elapsed_s); sqlite_rowid —
        ключ строки резерва: перезапись db_sync не дублирует срез.
        """
        if self._conn is None:
            raise MySQLUnavailableError("нет подключения к MySQL (сначала connect())")
        columns = list(local_db.TABLE_COLUMNS["vch325_measurement_snapshots"])
        values = list(row) + [sqlite_rowid]
        placeholder = ", ".join(["%s"] * (len(columns) + 1))
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                f"INSERT IGNORE INTO vch325_measurement_snapshots "
                f"({', '.join(columns)}, sqlite_rowid) VALUES ({placeholder})",
                tuple(values))
            self._conn.commit()
        except Exception as exc:
            try:
                self._conn.rollback()
            except Exception:
                pass
            raise MySQLUnavailableError(
                f"срез данных измерения не записан в MySQL: {exc}") from exc
        finally:
            cursor.close()


# --- Команда перезаписи SQLite → MySQL (задача 7.7) ------------------------

def sync_from_sqlite(local: local_db.LocalDB, my: MySQL,
                      batch: int = 500, full: bool = False,
                      tables: Optional[Iterable[str]] = None) -> Dict[str, object]:
    """Переносит строки резерва SQLite в MySQL; возвращает отчёт.

    Инкрементальный режим (full=False): переносятся строки с rowid выше
    курсора таблицы vch325_sync_state — батчами по `batch`; после каждого
    пакета курсор продвигается (обрыв связи не теряет прогресс).
    Полный режим (full=True): все строки резерва через REPLACE INTO —
    строки MySQL перезаписываются значениями из резерва; в конце курсор
    устанавливается в максимум.
    """
    from datetime import datetime
    order: List[str] = list(tables) if tables else list(local_db.SYNC_TABLES)
    report: Dict[str, object] = {
        "mode": "full" if full else "incremental",
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tables": {},
        "error": None,
    }
    for table in order:
        columns = ("sqlite_rowid",) + local_db.TABLE_COLUMNS[table]
        pushed = 0
        cursor_rowid = 0 if full else local.sync_cursor(table)
        while True:
            rows = local.fetch_from(table, cursor_rowid, batch)
            if not rows:
                break
            if full:
                my.replace_many(table, columns, rows)
            else:
                my.insert_many(table, columns, rows)
            pushed += len(rows)
            cursor_rowid = int(rows[-1][0])
            if not full:
                local.mark_synced(table, cursor_rowid)
        if full:
            local.mark_synced(table, local.max_rowid(table))
            cursor_rowid = local.max_rowid(table)
        report["tables"][table] = {"pushed": pushed, "cursor": cursor_rowid}
    report["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    total = sum(t["pushed"] for t in report["tables"].values())
    report["total_pushed"] = total
    logger.info("Перезапись SQLite → MySQL (%s): %d строк",
                report["mode"], total)
    return report


# --- Скрины и срезы в MySQL при доступности (запись из фоновых потоков) ----

def store_screenshot_blob(settings: Dict[str, str], session_id: Optional[int],
                          ts: str, kind: str, path: Optional[str],
                          png: bytes) -> bool:
    """PNG-блоб скрина в MySQL (таблица создаётся при отсутствии).

    Возвращает True при записи; False — MySQL недоступна: PNG остаётся
    локальным файлом в screens_dir, захват не прерывается (NFR-03).
    Кэш check_connection отсекает попытки при недоступной БД.
    """
    ok, _ = check_connection(settings)
    if not ok:
        return False
    try:
        my = MySQL(settings)
        try:
            my.connect(retries=1, timeout_s=3.0)
            my.ensure_extra_tables()
            my.insert_screenshot_blob(session_id, ts, kind, path, png)
        finally:
            my.close()
        return True
    except MySQLUnavailableError as exc:
        logger.warning("Скрин-блоб не записан в MySQL: %s", exc)
        return False
    except Exception as exc:                        # noqa: BLE001
        logger.warning("Скрин-блоб не записан в MySQL: %s", exc)
        return False


def store_measurement_snapshot(settings: Dict[str, str], row: Sequence,
                               sqlite_rowid: Optional[int]) -> bool:
    """Срез данных измерения в MySQL (таблица создаётся при отсутствии).

    Резерв SQLite остаётся источником истины: при недоступной MySQL срез
    переносится позже командой db_sync.py (INSERT IGNORE — без дублей,
    ключ sqlite_rowid). Возвращает True при прямой записи в MySQL.
    """
    ok, _ = check_connection(settings)
    if not ok:
        return False
    try:
        my = MySQL(settings)
        try:
            my.connect(retries=1, timeout_s=3.0)
            my.ensure_extra_tables()
            my.insert_measurement_snapshot(row, sqlite_rowid)
        finally:
            my.close()
        return True
    except MySQLUnavailableError as exc:
        logger.warning("Срез данных измерения не записан в MySQL: %s", exc)
        return False
    except Exception as exc:                        # noqa: BLE001
        logger.warning("Срез данных измерения не записан в MySQL: %s", exc)
        return False


def fetch_latest_screenshot_blob(settings: Dict[str, str]) \
        -> Optional[Dict[str, object]]:
    """Последний скрин из MySQL ({ts, session_id, png}) или None.

    None — MySQL недоступна, не настроена или скринов ещё нет; интерфейс
    в этом случае раздаёт локальный PNG из screens_dir.
    """
    ok, _ = check_connection(settings)
    if not ok:
        return None
    try:
        my = MySQL(settings)
        try:
            my.connect(retries=1, timeout_s=3.0)
            my.ensure_extra_tables()
            return my.latest_screenshot_blob()
        finally:
            my.close()
    except Exception:                               # noqa: BLE001
        return None


# --- Retention-очистка (задача 3, таблица 21) --------------------------------

# Таблицы с колонкой ts и периодом хранения (полные кривые и сырые
# отсчёты — раздел 7: «удаляются автоматически по истечении
# cleanup_retention_days»; keypoints, события и метаданные — навсегда)
RETENTION_TABLES = ("vch325_spectrum_full", "vch325_samples")


def cleanup_expired(my: MySQL, retention_days: int) -> Dict[str, object]:
    """Удаляет строки старше retention_days; возвращает отчёт.

    Полные кривые спектра и сырые отсчёты — объёмные таблицы (7 364
    точки на кривую), они живут cleanup_retention_days (по умолчанию
    90 дней); keypoints, события и метаданные сессий хранятся постоянно.
    Вызывается кнопкой «Запустить очистку» (Администратор, этап 8) и
    по расписанию из webapp (задача 3: ежедневно в 03:00).
    """
    from datetime import datetime, timedelta
    if retention_days <= 0:
        return {"error": None, "deleted": 0, "tables": {},
                "reason": "очистка выключена (cleanup_retention_days<=0)"}
    cutoff = datetime.now() - timedelta(days=retention_days)
    report: Dict[str, object] = {"error": None, "deleted": 0, "tables": {}}
    cursor = my._conn.cursor()
    try:
        for table in RETENTION_TABLES:
            cursor.execute(f"DELETE FROM `{table}` WHERE ts < %s",
                           (cutoff.strftime("%Y-%m-%d %H:%M:%S"),))
            deleted = cursor.rowcount if cursor.rowcount and \
                cursor.rowcount > 0 else 0
            report["tables"][table] = deleted       # type: ignore
            report["deleted"] = int(report["deleted"]) + deleted  # type: ignore
        my._conn.commit()
    except Exception as exc:                         # noqa: BLE001
        try:
            my._conn.rollback()
        except Exception:
            pass
        report["error"] = f"очистка не выполнена: {exc}"
        logger.error("%s", report["error"])
    finally:
        cursor.close()
    if not report["error"]:
        logger.info("Retention-очистка (%d дней): удалено строк — %d",
                    retention_days, int(report["deleted"]))
    return report
