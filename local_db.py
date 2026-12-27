"""Локальная база SQLite — резерв результатов измерений VCH325-WEB.

План v1.1 (раздел 7, задачи 7.6–7.8): в дополнение к MySQL приложение
ведёт локальную базу SQLite — файл по ключу sqlite_path (по умолчанию
.\\vch325_local.db). В неё дублируются все результаты измерений и
события (кроме пользователей). SQLite работает без сервера и остаётся
доступной при любых сбоях сети и MySQL — это локальный резерв; запись
в него не может быть остановлена отказом сервера.

Схема повторяет таблицы MySQL из раздела 7 плана (vch325_sessions,
vch325_events, vch325_screenshots, vch325_spectrum_keypoints,
vch325_spectrum_full, vch325_skdo_points, vch325_samples, vch325_files),
поэтому перезапись в MySQL (db.py, db_sync.py) переносит строки один
к одному. Прогресс переноса фиксируется курсорами в таблице
vch325_sync_state: что уже передано в MySQL — повторная перезапись не
дублирует строки (INSERT IGNORE по уникальному ключу sqlite_rowid).

Особенности реализации:
* режим WAL — журнал рядом с базой, запись не блокирует чтение;
* соединение — по одному на поток (threading.local), общий реестр
  для закрытия: веб-потоки и фоновые потоки (этапы 4–6) не мешают
  друг другу — потокобезопасность задачи 7.6;
* записи — батчами в одной транзакции (executemany);
* ошибки БД не прерывают измерения (NFR-03): вызывающий код ловит
  исключения LocalDBError и журналирует их.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from typing import Dict, List, Optional, Sequence, Tuple

import config_loader

logger = logging.getLogger("local_db")


class LocalDBError(RuntimeError):
    """Ошибка локальной базы: файл недоступен, схема испорчена и т. п."""


# Столбцы каждой синхронизируемой таблицы (порядок — как в tools/create_tables.sql).
TABLE_COLUMNS: Dict[str, Tuple[str, ...]] = {
    "vch325_sessions":
        ("started_at", "stopped_at", "mode", "measure_s", "pause_s",
         "operator", "note"),
    "vch325_events":
        ("session_id", "ts", "level", "source", "message"),
    "vch325_screenshots":
        ("session_id", "ts", "kind", "path"),
    "vch325_spectrum_keypoints":
        ("session_id", "ts", "curve", "f_hz", "level_db"),
    "vch325_spectrum_full":
        ("session_id", "ts", "curve", "f_hz", "level_db"),
    "vch325_skdo_points":
        ("session_id", "ts", "kind", "curve", "tau_s", "value"),
    "vch325_samples":
        ("session_id", "channel", "idx", "value"),
    "vch325_files":
        ("session_id", "name", "kind", "size", "mtime", "processed_at"),
    # Таблицы результатов измерения (план v1.2): срезы и полные данные
    "vch325_skdo_results":
        ("session_id", "ts", "filter", "tau_s", "value"),
    "vch325_fsh_results":
        ("session_id", "ts", "curve", "offset_hz", "level_db"),
    "vch325_measurements":
        ("session_id", "ts", "kind", "label", "x", "y"),
    # Срезы данных измерения каждые measurement_interval_s: каналы ch0/ch1
    # (последний отсчёт, среднее последних 100, всего) + статус окна ПО
    "vch325_measurement_snapshots":
        ("session_id", "ts", "ch0_last", "ch0_mean", "ch0_count",
         "ch1_last", "ch1_mean", "ch1_count", "vch_running",
         "vch_elapsed_s"),
}

# Порядок переноса при перезаписи в MySQL: сессии раньше всего, что бы
# ссылки session_id указывали на уже перенесённые строки.
SYNC_TABLES: Tuple[str, ...] = (
    "vch325_sessions",
    "vch325_events",
    "vch325_screenshots",
    "vch325_spectrum_keypoints",
    "vch325_spectrum_full",
    "vch325_skdo_points",
    "vch325_samples",
    "vch325_files",
    "vch325_skdo_results",
    "vch325_fsh_results",
    "vch325_measurements",
    "vch325_measurement_snapshots",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS vch325_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    stopped_at  TEXT,
    mode        TEXT NOT NULL,
    measure_s   INTEGER,
    pause_s     INTEGER,
    operator    TEXT,
    note        TEXT
);
CREATE TABLE IF NOT EXISTS vch325_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    level       TEXT NOT NULL,
    source      TEXT NOT NULL,
    message     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_session ON vch325_events(session_id);
CREATE TABLE IF NOT EXISTS vch325_screenshots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    kind        TEXT NOT NULL,
    path        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vch325_spectrum_keypoints (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    curve       TEXT NOT NULL,
    f_hz        REAL NOT NULL,
    level_db    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_keypoints_session ON vch325_spectrum_keypoints(session_id);
CREATE TABLE IF NOT EXISTS vch325_spectrum_full (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    curve       TEXT NOT NULL,
    f_hz        REAL NOT NULL,
    level_db    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS vch325_skdo_points (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    kind        TEXT NOT NULL,
    curve       TEXT NOT NULL,
    tau_s       REAL NOT NULL,
    value       REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS vch325_samples (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    channel     INTEGER NOT NULL,
    idx         INTEGER NOT NULL,
    value       REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS vch325_files (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    size        INTEGER,
    mtime       TEXT,
    processed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vch325_sync_state (
    table_name        TEXT PRIMARY KEY,
    last_synced_rowid INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS vch325_skdo_results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    filter      TEXT NOT NULL,
    tau_s       REAL NOT NULL,
    value       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skdo_results_session
    ON vch325_skdo_results(session_id, filter, tau_s);
CREATE TABLE IF NOT EXISTS vch325_fsh_results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    curve       TEXT NOT NULL,
    offset_hz   REAL NOT NULL,
    level_db    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fsh_results_session
    ON vch325_fsh_results(session_id, curve, offset_hz);
CREATE TABLE IF NOT EXISTS vch325_measurements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER,
    ts          TEXT NOT NULL,
    kind        TEXT NOT NULL,
    label       TEXT NOT NULL,
    x           REAL NOT NULL,
    y           REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_measurements_session
    ON vch325_measurements(session_id, kind, label);
CREATE TABLE IF NOT EXISTS vch325_measurement_snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id     INTEGER,
    ts             TEXT NOT NULL,
    ch0_last       REAL,
    ch0_mean       REAL,
    ch0_count      INTEGER,
    ch1_last       REAL,
    ch1_mean       REAL,
    ch1_count      INTEGER,
    vch_running    INTEGER,
    vch_elapsed_s  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_snapshots_ts
    ON vch325_measurement_snapshots(ts);
"""


def _now_ts() -> str:
    """Отметка времени в формате MySQL DATETIME: YYYY-MM-DD HH:MM:SS."""
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class LocalDB:
    """Потокобезопасная обёртка SQLite-резерва (задача 7.6).

    Один экземпляр на процесс; соединения создаются по одному на поток
    с режимом WAL и общим реестром для close().
    """

    def __init__(self, path: str, timeout_s: float = 10.0):
        self._path = str(path)
        self._timeout = timeout_s
        self._local = threading.local()
        self._registry: List[sqlite3.Connection] = []
        self._registry_lock = threading.Lock()
        self._write_lock = threading.RLock()

    @property
    def path(self) -> str:
        return self._path

    # --- Соединения ---------------------------------------------------------

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            try:
                conn = sqlite3.connect(
                    self._path, timeout=self._timeout,
                    check_same_thread=False, isolation_level=None)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA busy_timeout=10000")
                conn.execute("PRAGMA foreign_keys=ON")
            except sqlite3.Error as exc:
                raise LocalDBError(
                    f"локальная база SQLite недоступна ({self._path}): {exc}"
                ) from exc
            self._local.conn = conn
            with self._registry_lock:
                self._registry.append(conn)
        return conn

    def journal_mode(self) -> str:
        """Текущий режим журнала (для диагностики: ожидается wal)."""
        return str(self._conn().execute("PRAGMA journal_mode").fetchone()[0])

    def close(self) -> None:
        """Закрывает все соединения (допустимо из любого потока)."""
        with self._registry_lock:
            for conn in self._registry:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._registry.clear()
        self._local = threading.local()

    # --- Схема ---------------------------------------------------------------

    def init_schema(self) -> None:
        """Создаёт таблицы (идемпотентно) и стартовые курсоры синхронизации."""
        with self._write_lock:
            try:
                self._conn().executescript(_SCHEMA)
                for table in SYNC_TABLES:
                    self._conn().execute(
                        "INSERT OR IGNORE INTO vch325_sync_state "
                        "(table_name, last_synced_rowid) VALUES (?, 0)",
                        (table,))
            except sqlite3.Error as exc:
                raise LocalDBError(f"схема SQLite не создана: {exc}") from exc

    # --- Запись ---------------------------------------------------------------

    def insert_many(self, table: str, rows: Sequence[Tuple]) -> int:
        """Батч-запись строк таблицы; возвращает число добавленных строк."""
        if table not in TABLE_COLUMNS:
            raise LocalDBError(f"неизвестная таблица: {table}")
        columns = TABLE_COLUMNS[table]
        placeholders = ", ".join("?" * 1 for _ in columns)
        sql = (f"INSERT INTO {table} ({', '.join(columns)}) "
               f"VALUES ({placeholders})")
        with self._write_lock, self._conn() as conn:
            try:
                conn.execute("BEGIN")
                conn.executemany(sql, rows)
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise LocalDBError(f"запись в {table} не выполнена: {exc}") from exc
        return len(rows)

    def add_event(self, level: str, source: str, message: str,
                  session_id: Optional[int] = None,
                  ts: Optional[str] = None) -> int:
        """Запись события в журнал vch325_events (rowid новой строки)."""
        row = (session_id, ts or _now_ts(), level, source, message)
        with self._write_lock, self._conn() as conn:
            try:
                cur = conn.execute(
                    "INSERT INTO vch325_events "
                    "(session_id, ts, level, source, message) "
                    "VALUES (?, ?, ?, ?, ?)", row)
            except sqlite3.Error as exc:
                raise LocalDBError(f"событие не записано: {exc}") from exc
            return int(cur.lastrowid)

    def add_session(self, mode: str, measure_s: int, pause_s: int,
                    operator: Optional[str] = None, note: Optional[str] = None,
                    started_at: Optional[str] = None,
                    stopped_at: Optional[str] = None) -> int:
        """Сессия измерения (планировщик — этап 6; rowid новой строки)."""
        row = (started_at or _now_ts(), stopped_at, mode, measure_s,
               pause_s, operator, note)
        with self._write_lock, self._conn() as conn:
            try:
                cur = conn.execute(
                    "INSERT INTO vch325_sessions "
                    "(started_at, stopped_at, mode, measure_s, pause_s, "
                    "operator, note) VALUES (?, ?, ?, ?, ?, ?, ?)", row)
            except sqlite3.Error as exc:
                raise LocalDBError(f"сессия не записана: {exc}") from exc
            return int(cur.lastrowid)

    def add_screenshot(self, session_id: Optional[int], kind: str, path: str,
                       ts: Optional[str] = None) -> int:
        """Учёт скрина/графика в vch325_screenshots (этапы 4, 9)."""
        row = (session_id, ts or _now_ts(), kind, path)
        with self._write_lock, self._conn() as conn:
            try:
                cur = conn.execute(
                    "INSERT INTO vch325_screenshots "
                    "(session_id, ts, kind, path) VALUES (?, ?, ?, ?)", row)
            except sqlite3.Error as exc:
                raise LocalDBError(f"скрин не записан: {exc}") from exc
            return int(cur.lastrowid)

    def finish_session(self, session_id: int, note: Optional[str] = None,
                       stopped_at: Optional[str] = None) -> None:
        """Закрытие сессии: stopped_at и заметка (планировщик — этап 6).

        Повторное закрытие уже закрытой сессии — LocalDBError (сессии
        одноразовые): незакрытая после перезапуска закрывается
        close_unfinished_sessions с пометкой (раздел 4.5, задача 5).
        """
        with self._write_lock, self._conn() as conn:
            try:
                cur = conn.execute(
                    "UPDATE vch325_sessions SET stopped_at = ?, note = "
                    "COALESCE(?, note) WHERE id = ? AND stopped_at IS NULL",
                    (stopped_at or _now_ts(), note, session_id))
            except sqlite3.Error as exc:
                raise LocalDBError(f"сессия не закрыта: {exc}") from exc
            if cur.rowcount == 0:
                raise LocalDBError(
                    f"сессия {session_id} не закрыта: не найдена или "
                    "уже закрыта")

    def close_unfinished_sessions(
            self, note: Optional[str] = None) -> List[int]:
        """Закрывает все сессии с пустым stopped_at; возвращает их id.

        Вызывается при старте планировщика после перезапуска приложения
        (задача 5): каждая незакрытая сессия получает пометку в note —
        история БД показывает, что закрыта автоматически.
        """
        with self._write_lock, self._conn() as conn:
            try:
                rows = conn.execute(
                    "SELECT id FROM vch325_sessions "
                    "WHERE stopped_at IS NULL").fetchall()
                ids = [int(r[0]) for r in rows]
                for sid in ids:
                    conn.execute(
                        "UPDATE vch325_sessions SET stopped_at = ?, note = "
                        "COALESCE(?, note) WHERE id = ?",
                        (_now_ts(), note, sid))
            except sqlite3.Error as exc:
                raise LocalDBError(
                    f"незакрытые сессии не обработаны: {exc}") from exc
        return ids


    # --- Чтение для веб-интерфейса (этап 8, таблица 22) ----------------------

    def list_sessions(self, date_from: Optional[str] = None,
                      date_to: Optional[str] = None,
                      mode: Optional[str] = None,
                      limit: int = 50, offset: int = 0) -> List[Dict]:
        """История сессий: фильтры по датам и режиму, пагинация.

        Даты — 'YYYY-MM-DD' или полная метка; сравнение по префиксу
        started_at (SQLite LIKE). Возвращает строки с id, режимом,
        длительностями, оператором, заметкой и числом событий сессии.
        """
        sql = ("SELECT id, started_at, stopped_at, mode, measure_s, "
               "pause_s, operator, note FROM vch325_sessions")
        where, params = [], []
        if date_from:
            where.append("started_at >= ?")
            params.append(date_from)
        if date_to:
            where.append("started_at <= ?")
            params.append(date_to + " 23:59:59" if len(date_to) == 10
                          else date_to)
        if mode:
            where.append("mode = ?")
            params.append(mode)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def count_sessions(self, date_from: Optional[str] = None,
                       date_to: Optional[str] = None,
                       mode: Optional[str] = None) -> int:
        """Число сессий под фильтром (пагинация /sessions)."""
        sql = "SELECT COUNT(*) FROM vch325_sessions"
        where, params = [], []
        if date_from:
            where.append("started_at >= ?")
            params.append(date_from)
        if date_to:
            where.append("started_at <= ?")
            params.append(date_to + " 23:59:59" if len(date_to) == 10
                          else date_to)
        if mode:
            where.append("mode = ?")
            params.append(mode)
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._conn() as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def get_session(self, session_id: int) -> Optional[Dict]:
        """Карточка сессии: параметры и пометки (страница сессии)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, started_at, stopped_at, mode, measure_s, "
                "pause_s, operator, note FROM vch325_sessions "
                "WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def session_events(self, session_id: int,
                       limit: int = 200) -> List[Dict]:
        """События сессии (карточка сессии, /log с фильтром по сессии)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT ts, level, source, message FROM vch325_events "
                "WHERE session_id = ? OR session_id IS NULL "
                "ORDER BY id DESC LIMIT ?", (session_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def list_events(self, level: Optional[str] = None,
                    source: Optional[str] = None,
                    limit: int = 100, offset: int = 0) -> List[Dict]:
        """Журнал /log: фильтры по уровню и источнику, пагинация."""
        sql = "SELECT ts, level, source, message FROM vch325_events"
        where, params = [], []
        if level:
            where.append("level = ?")
            params.append(level)
        if source:
            where.append("source = ?")
            params.append(source)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def count_events(self, level: Optional[str] = None,
                     source: Optional[str] = None) -> int:
        with self._conn() as conn:
            sql = "SELECT COUNT(*) FROM vch325_events"
            where, params = [], []
            if level:
                where.append("level = ?")
                params.append(level)
            if source:
                where.append("source = ?")
                params.append(source)
            if where:
                sql += " WHERE " + " AND ".join(where)
            return int(conn.execute(sql, params).fetchone()[0])

    def session_results(self, session_id: int) -> Dict[str, List[Dict]]:
        """Результаты измерения сессии — таблицы v1.2 (карточка).

        Возвращает срезы: СКДО по фильтрам (окна 1/10/100 с), ФШ на
        отстройках 1…100 000 Гц и точки полных данных (графики).
        """
        out: Dict[str, List[Dict]] = {}
        with self._conn() as conn:
            out["skdo"] = [dict(r) for r in conn.execute(
                "SELECT filter, tau_s, value, ts FROM vch325_skdo_results "
                "WHERE session_id = ? ORDER BY filter, tau_s",
                (session_id,)).fetchall()]
            out["fsh"] = [dict(r) for r in conn.execute(
                "SELECT curve, offset_hz, level_db, ts FROM vch325_fsh_results "
                "WHERE session_id = ? ORDER BY curve, offset_hz",
                (session_id,)).fetchall()]
            out["measurements"] = [dict(r) for r in conn.execute(
                "SELECT kind, label, x, y FROM vch325_measurements "
                "WHERE session_id = ? ORDER BY kind, label, x LIMIT 20000",
                (session_id,)).fetchall()]
            out["screenshots"] = [dict(r) for r in conn.execute(
                "SELECT ts, kind, path FROM vch325_screenshots "
                "WHERE session_id = ? ORDER BY id", (session_id,)).fetchall()]
        return out

    # --- Чтение и синхронизация ----------------------------------------------

    def fetch_from(self, table: str, after_rowid: int,
                   limit: int) -> List[Tuple]:
        """Строки таблицы с rowid > after_rowid (rowid — первым столбцом).

        Порядок по rowid: инкрементальная перезапись в MySQL переносит
        строки ровно по одному разу (db.sync_from_sqlite, задача 7.7).
        """
        if table not in TABLE_COLUMNS:
            raise LocalDBError(f"неизвестная таблица: {table}")
        columns = ", ".join(TABLE_COLUMNS[table])
        sql = (f"SELECT rowid AS sqlite_rowid, {columns} FROM {table} "
               f"WHERE rowid > ? ORDER BY rowid LIMIT ?")
        with self._conn() as conn:
            return [tuple(row) for row in conn.execute(sql, (after_rowid, limit))]

    def max_rowid(self, table: str) -> int:
        with self._conn() as conn:
            row = conn.execute(
                f"SELECT COALESCE(MAX(rowid), 0) FROM {table}").fetchone()
        return int(row[0])

    def sync_cursor(self, table: str) -> int:
        """Курсор переноса: все строки с rowid <= курсора уже в MySQL."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT last_synced_rowid FROM vch325_sync_state "
                "WHERE table_name = ?", (table,)).fetchone()
        if row is None:
            return 0
        return int(row[0])

    def mark_synced(self, table: str, max_rowid: int) -> None:
        """Продвигает курсор переноса (не откатывается назад)."""
        with self._write_lock, self._conn() as conn:
            try:
                conn.execute(
                    "UPDATE vch325_sync_state SET last_synced_rowid = ? "
                    "WHERE table_name = ? AND last_synced_rowid < ?",
                    (max_rowid, table, max_rowid))
            except sqlite3.Error as exc:
                raise LocalDBError(f"курсор {table} не обновлён: {exc}") from exc

    def unsynced_count(self, table: str) -> int:
        """Сколько строк ещё не перенесено в MySQL (для --dry-run)."""
        with self._conn() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE rowid > ?",
                (self.sync_cursor(table),)).fetchone()
        return int(row[0])

    def count(self, table: str) -> int:
        with self._conn() as conn:
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        return int(row[0])

    def stats(self) -> Dict[str, int]:
        """Число строк по всем синхронизируемым таблицам (панель, CLI)."""
        return {table: self.count(table) for table in SYNC_TABLES}

    def recent_events(self, limit: int = 20) -> List[Dict[str, object]]:
        """Последние события журнала (диагностика на панели)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT ts, level, source, message FROM vch325_events "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def recent_screenshots(self, limit: int = 20) -> List[Dict[str, object]]:
        """Последние скрины/графики (панель и /live — этап 4).

        Порядок — новые первыми; session_id может быть NULL, если
        активная сессия не указана (до этапа 6).
        """
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT ts, kind, session_id, path FROM vch325_screenshots "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def recent_files(self, limit: int = 20) -> List[Dict[str, object]]:
        """Последние обработанные файлы данных (панель — этап 5, задача 4).

        Журнал vch325_files: имя, формат, размер, статусы-строки
        processed_at; повторные запуски не создают дублей (ключ имя+размер).
        processed_at; повторные запуски не создают дублей (ключ имя+размер).
        """
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT name, kind, size, mtime, processed_at, session_id "
                "FROM vch325_files ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(row) for row in rows]

    def last_measurement_snapshot(self) -> Optional[Dict]:
        """Последний срез данных измерения (панель — карточка срезов).

        Каналы без файлов — NULL: срез пишется и без данных, чтобы в
        таблице оставалась непрерывная история каждые N минут.
        """
        with self._conn() as conn:
            row = conn.execute(
                "SELECT session_id, ts, ch0_last, ch0_mean, ch0_count, "
                "ch1_last, ch1_mean, ch1_count, vch_running, "
                "vch_elapsed_s FROM vch325_measurement_snapshots "
                "ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def is_file_processed(self, name: str, size: int) -> bool:
        """Был ли уже обработан файл с таким именем и размером (задача 4).

        Перезапуск приложения не обрабатывает файлы повторно: журнал
        читается из базы, а не только из памяти процесса.
        """
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM vch325_files WHERE name = ? "
                "AND size = ?", (name, size)).fetchone()
        return int(row[0]) > 0


def open_local_db(settings: Dict[str, str],
                  base_dir: Optional[str] = None) -> Optional[LocalDB]:
    """Открывает резерв по настройкам (sqlite_enabled, sqlite_path).

    Возвращает None, если резерв выключен ключом sqlite_enabled=0.
    Ошибки открытия не прерывают приложение — текст для журнала
    включён в исключение LocalDBError (ловит вызывающий код).
    """
    if str(settings.get("sqlite_enabled", "1")).strip().lower() in (
            "0", "false", "нет", "no", "off"):
        return None
    path = config_loader.sqlite_path(settings, base_dir)
    local = LocalDB(path)
    local.init_schema()
    return local
