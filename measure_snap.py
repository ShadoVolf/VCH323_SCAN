"""Периодическая фиксация данных измерения — каждые measurement_interval_s.

Срез данных измерения пишется в отдельную таблицу
vch325_measurement_snapshots: последний отсчёт каждого канала ch0/ch1
(файлы каналов лежат в txt_dir), среднее последних 100 отсчётов, всего
отсчётов и статус окна ПО (running, elapsed_s). Запись:

* локальный резерв SQLite — всегда (источник истины, NFR-03);
* MySQL — при доступности, таблица создаётся при первом обращении
  («таблицу создаём, если её нет»); при недоступности срез копится в
  резерве и переносится командой db_sync.py / кнопкой перезаписи.

Структура повторяет screen_grab: подменяемый канал-ридер для тестов,
фоновая нить с интервалом, счётчики, отказы не прерывают приложение.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Optional

import config_loader
import db
import local_db
import parsers

logger = logging.getLogger("vch325.measure_snap")


class MeasureSnapshotError(RuntimeError):
    """Срез не записан: папка каналов недоступна и т. п."""


def latest_channel_file(directory: Path, suffix: str) -> Optional[Path]:
    """Последний файл канала (…ch0.txt / …ch1.txt) в txt_dir по mtime.

    Прибор пишет в файлы с постоянными именами — актуальный канал
    выбирается по времени изменения; нескольких файлов не бывает,
    свежий всегда последний по mtime.
    """
    try:
        files = [f for f in directory.rglob("*")
                 if f.is_file() and f.name.lower().endswith(suffix.lower())]
    except OSError as exc:
        logger.warning("Папка каналов %s недоступна: %s", directory, exc)
        return None
    if not files:
        return None
    return max(files, key=lambda f: f.stat().st_mtime)


def channel_stats(path: Optional[Path]) -> Optional[Dict[str, float]]:
    """Статистика канала: последний отсчёт, среднее последних 100, всего.

    Файл разбирается парсером этапа 2 (устойчив к мусорным строкам);
    пустой/повреждённый файл — None (в срезе канал остаётся NULL).
    """
    if path is None:
        return None
    try:
        values = parsers.parse_channel_txt(str(path)).values
    except Exception as exc:                        # noqa: BLE001
        logger.warning("Канал %s не прочитан: %s", path, exc)
        return None
    if not values:
        return None
    tail = values[-100:]
    return {"last": values[-1],
            "mean": sum(tail) / len(tail),
            "count": len(values)}


class MeasureSnapshot:
    """Периодическая фиксация данных измерения в отдельную таблицу."""

    def __init__(self, settings: Dict[str, str],
                 local: Optional[local_db.LocalDB] = None,
                 session_provider: Optional[Callable[[], Optional[int]]] = None,
                 status_provider: Optional[Callable[[], Optional[Dict]]] = None,
                 channel_reader: Optional[Callable[[Optional[Path]],
                                                    Optional[Dict]]] = None):
        """settings — словарь из config_loader; local — резерв (строка
        среза пишется всегда); session_provider возвращает id активной
        сессии; status_provider — состояние окна ПО {running, elapsed_s}
        или None (webapp подключает VchControl); channel_reader подменяется
        тестами.
        """
        self.settings = dict(settings)
        self.interval_s = config_loader.get_int(
            settings, "measurement_interval_s", 300)
        self.txt_dir = Path(config_loader.effective_dir(settings, "txt_dir"))
        self._local = local
        self._session_provider = session_provider or (lambda: None)
        self._status_provider = status_provider
        self._channel_reader = channel_reader or channel_stats
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.written: int = 0
        self.in_db: int = 0
        self.failed: int = 0
        self.last: Optional[Dict[str, object]] = None

    # --- Один срез -----------------------------------------------------------

    def snapshot_once(self) -> Dict[str, object]:
        """Один срез: каналы, статус окна, строка в резерв и MySQL.

        Возвращает строку среза (словарь) с пометкой in_db. Отказ записи
        — MeasureSnapshotError (таймер журналирует и продолжает).
        """
        now = datetime.now()
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        session_id = self._session_provider()
        ch0 = self._channel_reader(latest_channel_file(self.txt_dir, "ch0.txt"))
        ch1 = self._channel_reader(latest_channel_file(self.txt_dir, "ch1.txt"))
        status = None
        if self._status_provider is not None:
            try:
                status = self._status_provider() or None
            except Exception as exc:                   # noqa: BLE001
                logger.warning("Статус окна ПО не прочитан: %s", exc)
        row = (session_id, ts,
               ch0["last"] if ch0 else None,
               ch0["mean"] if ch0 else None,
               ch0["count"] if ch0 else None,
               ch1["last"] if ch1 else None,
               ch1["mean"] if ch1 else None,
               ch1["count"] if ch1 else None,
               None if status is None else int(bool(status.get("running"))),
               None if status is None else status.get("elapsed_s"))
        sqlite_rowid = self._write_local(row)
        in_db = self._write_mysql(row, sqlite_rowid)
        self.written += 1
        if in_db:
            self.in_db += 1
        self.last = {"session_id": session_id, "ts": ts,
                     "ch0_last": row[2], "ch0_mean": row[3],
                     "ch0_count": row[4], "ch1_last": row[5],
                     "ch1_mean": row[6], "ch1_count": row[7],
                     "vch_running": row[8], "vch_elapsed_s": row[9],
                     "in_db": in_db}
        logger.info("Срез данных измерения №%d: ch0=%s, ch1=%s, окно=%s%s",
                    self.written, self._fmt(ch0), self._fmt(ch1),
                    "запущено" if status and status.get("running")
                    else ("нет" if status is not None else "—"),
                    " — в MySQL" if in_db else "")
        return self.last

    @staticmethod
    def _fmt(stats: Optional[Dict[str, float]]) -> str:
        if not stats:
            return "—"
        return f"последний {stats['last']:.6g} (всего {stats['count']})"

    def _write_local(self, row: tuple) -> Optional[int]:
        """Срез в локальный резерв; возвращает sqlite_rowid (для MySQL)."""
        if self._local is None:
            return None
        try:
            self._local.insert_many(
                "vch325_measurement_snapshots", [row])
            return self._local.max_rowid("vch325_measurement_snapshots")
        except local_db.LocalDBError as exc:
            raise MeasureSnapshotError(
                f"срез не записан в резерв: {exc}") from exc

    def _write_mysql(self, row: tuple, sqlite_rowid: Optional[int]) -> bool:
        """Срез в MySQL при доступности (таблица создаётся при отсутствии)."""
        try:
            return db.store_measurement_snapshot(
                self.settings, row, sqlite_rowid)
        except Exception as exc:                       # noqa: BLE001
            logger.warning("Срез не записан в MySQL: %s", exc)
            return False

    # --- Таймер ---------------------------------------------------------------

    def start(self) -> None:
        """Запуск фоновой нити срезов; interval <= 0 — срезы выключены."""
        if self._thread is not None and self._thread.is_alive():
            return
        if self.interval_s <= 0:
            logger.info("Срезы данных измерения выключены "
                        "(measurement_interval_s=%d)", self.interval_s)
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="measure-snap")
        self._thread.start()

    def _loop(self) -> None:
        """Цикл: срез каждые interval секунд; ошибки не прерывают (NFR-03)."""
        logger.info("Срезы данных измерения: каждые %d с из %s",
                    self.interval_s, self.txt_dir)
        while not self._stop.wait(self.interval_s):
            try:
                self.snapshot_once()
            except MeasureSnapshotError as exc:
                self.failed += 1
                logger.error("Срез не записан (%d-я ошибка): %s",
                             self.failed, exc)
            except Exception:                            # noqa: BLE001
                self.failed += 1
                logger.exception("Неожиданная ошибка срезов данных")

    def stop(self, timeout: float = 5.0) -> None:
        """Остановка фоновой нити (выключение приложения)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())
