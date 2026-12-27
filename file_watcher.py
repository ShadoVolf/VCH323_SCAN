"""Мониторинг папки данных ПО VCH325 — этап 5 (раздел 9.6, таблица 19).

Наблюдение watchdog за созданием и изменением файлов пяти форматов
(задача 1); ожидание «дозревания» — размер файла стабилен file_stable_s
секунд, только после этого разбор (задача 2, устойчивость к частичной
записи — задача 6); разбор парсерами этапа 2 и запись результатов в
локальный резерв: ключевые точки спектров (vch325_spectrum_keypoints),
СКДО — отклонение Алана по отсчётам каналов (vch325_skdo_points),
метаданные сессий из .inf (vch325_sessions) (задача 3); журнал
обработки vch325_files — имя, размер, время, статус, повторная
обработка не создаёт дублей (задача 4); копирование разобранных
файлов в архив archive_dir (задача 5).

Времена усреднения СКДО (tau_s) — в отсчётах канала: интервал опроса
прибора уточняется на стенде при вводе в эксплуатацию, после чего
пересчитывается в секунды (фиксируется в журнале и CHANGELOG).
Полные кривые спектров и сырые отсчёты пишутся только при ключах
full_spectra_to_db / samples_to_db (раздел 7 плана, NFR по объёму).
"""

from __future__ import annotations

import logging
import re
import math
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config_loader
import local_db
import parsers
import results

logger = logging.getLogger("vch325.file_watcher")

# Форматы (таблица 2, Приложение А) и парсеры этапа 2
KIND_BY_SUFFIX = {".csv": "csv", ".dat": "dat", ".inf": "inf"}

# Файлы каналов: 251226ch0.txt и переименованные перед стартом замера
# 251226ch0_20261227_1530[[_N]].txt — суффикс времени ротации не меняет
# формат (classify остаётся применим к переименованным файлам).
_CHANNEL_TXT_RE = re.compile(r"ch([01])(?:_\d{8}_\d{6}(?:_\d+)?)?\.txt$")


def classify(name: str) -> Optional[str]:
    """Формат файла по имени: ch0/ch1, csv, dat, inf; None — не файл данных.

    Файлы каналов узнаются и после переименования перед стартом замера
    (суффикс _ГГГГММДД_ЧЧММСС), формат .dat/.csv/.inf — по расширению
    (ротация суффиксом расширение не меняет).
    """
    low = name.lower()
    match = _CHANNEL_TXT_RE.search(low)
    if match:
        return f"ch{match.group(1)}"
    suffix = Path(low).suffix
    return KIND_BY_SUFFIX.get(suffix)


# --- Папки наблюдения: .dat и .txt в разных директориях ----------------------

def effective_watch_dirs(settings: Dict[str, str]) -> List[Tuple[str, Path]]:
    """Папки наблюдения: dat_dir (файлы .dat/.inf/.csv) и txt_dir (ch0/ch1.txt).

    Файлы .dat и .txt лежат в разных директориях — ключи задаёт оператор
    (страница /settings). Пустое значение ключа — общая папка data_dir
    (запасной вариант: все форматы в одной папке — прежнее поведение).
    Каталог, совпадающий с data_dir, помечается «data»: архив сохраняет
    прежнюю разметку (файлы прямо в archive_dir/<подпапки>). Повторяющиеся
    пути склеиваются.
    """
    data = str(settings.get("data_dir", r"C:\VCH325\Data")).strip()
    dat = str(settings.get("dat_dir", "")).strip()
    txt = str(settings.get("txt_dir", "")).strip()
    dirs: List[Tuple[str, Path]] = []
    seen = set()
    for label, raw in (("dat", dat or data), ("txt", txt or data)):
        if not raw:
            continue
        path = Path(config_loader.resolve_path(raw))
        if str(path) in seen:
            continue
        seen.add(str(path))
        dirs.append(("data" if raw == data else label, path))
    if not dirs:
        dirs.append(("data", Path(r"C:\VCH325\Data")))
    return dirs


# --- Переименование файлов перед стартом замера -----------------------------

def rotate_data_files(settings: Dict[str, str],
                      now: Optional[datetime] = None) -> List[Dict[str, str]]:
    """Переименовывает файлы данных с суффиксом времени (перед стартом).

    Прибор дописывает данные в те же файлы при повторной установке
    «Стоп»/«Старт», поэтому перед стартом замера существующие файлы
    переименовываются (имя_ГГГГММДД_ЧЧММСС.расширение, при коллизии —
    допись _1, _2…): прибор создаёт свежие файлы, переименованные
    разбираются мониторингом и архивируются. Отказ (файл занят, папка
    недоступна) не прерывает старт — фиксируется в журнале.
    """
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    renamed: List[Dict[str, str]] = []
    for _label, directory in effective_watch_dirs(settings):
        try:
            entries = [entry for entry in directory.rglob("*")
                       if entry.is_file()
                       and classify(entry.name) is not None]
        except OSError as exc:
            logger.warning("Папка данных %s недоступна: %s", directory, exc)
            continue
        for entry in sorted(entries):
            target = entry.with_name(f"{entry.stem}_{stamp}{entry.suffix}")
            counter = 1
            while target.exists():
                target = entry.with_name(
                    f"{entry.stem}_{stamp}_{counter}{entry.suffix}")
                counter += 1
            try:
                entry.rename(target)
            except OSError as exc:
                logger.warning("Файл %s не переименован: %s", entry, exc)
                continue
            renamed.append({"old": str(entry), "new": str(target),
                            "name": target.name})
            logger.info("Файл переименован перед стартом: %s -> %s",
                        entry.name, target.name)
    return renamed


PARSERS = {
    "ch0": parsers.parse_channel_txt,
    "ch1": parsers.parse_channel_txt,
    "csv": parsers.parse_spectrum_csv,
    "dat": parsers.parse_dat,
    "inf": parsers.parse_inf,
}

# СКДО: точки по логарифмической сетке окон осреднения (в отсчётах)
SKDO_TAUS = tuple(dict.fromkeys(              # 1, 2, 3, 4, 6, 8, ... 1024
    max(1, int(round(2 ** (x / 2)))) for x in range(0, 21)))


def allan_deviation(values: List[float],
                    taus: tuple = SKDO_TAUS) -> List[Optional[float]]:
    """Отклонение Алана (СКДО) для окон осреднения taus — в отсчётах.

    Классический двувыборочный estimator по неперекрывающимся блокам:
    sigma(tau) = sqrt( 1/(2(M-1)) * sum_i (y_mean[i+1] - y_mean[i])^2 ),
    где y_mean — средние по блокам из tau отсчётов. Тау, для которых
    меньше двух полных блоков, дают None.
    """
    import numpy as np
    data = np.asarray(values, dtype=float)
    result: List[Optional[float]] = []
    for tau in taus:
        blocks = len(data) // tau
        if blocks < 2:
            result.append(None)
            continue
        means = data[: blocks * tau].reshape(blocks, tau).mean(axis=1)
        diff = means[1:] - means[:-1]
        result.append(float(math.sqrt(float((diff ** 2).mean()) / 2)))
    return result


def _mature_priority(path: str) -> tuple:
    """Порядок обработки дозревших файлов: каналы → CSV → остальное.

    Таблицы результатов v1.2 строятся по спектру CSV с кэшами каналов
    (_store_results_cross): каналы ch0/ch1 обрабатываются раньше CSV,
    как и пишет их штатное ПО. Порядок возвращает не каталог, а приоритет —
    одновременное дозревание (переименование перед стартом) не путает его.
    """
    kind = classify(Path(path).name)
    if kind in ("ch0", "ch1"):
        return (0, str(path))
    if kind == "csv":
        return (1, str(path))
    return (2, str(path))


class FileWatcher:
    """Мониторинг папки данных: дозревание, разбор, запись, журнал, архив."""

    def __init__(self, settings: Dict[str, str],
                 local: Optional[local_db.LocalDB] = None,
                 session_provider=None, poll_s: float = 1.0):
        """settings — из config_loader; local — резерв (учёт результатов);
        session_provider возвращает id активной сессии (этап 6) или None;
        poll_s — такт потока дозревания (в тестах ускоряется).

        Папки наблюдения — dat_dir (.dat/.inf/.csv) и txt_dir (ch0/ch1.txt):
        файлы .dat и .txt лежат в разных директориях; пустые ключи —
        общая data_dir (совместимость).
        """
        self.settings = dict(settings)
        self.data_dir = Path(config_loader.resolve_path(
            settings.get("data_dir", r"C:\VCH325\Data")))
        self.watch_dirs = effective_watch_dirs(settings)
        self.archive_dir = Path(config_loader.resolve_path(
            settings.get("archive_dir", r".\archive")))
        self.stable_s = config_loader.get_float(settings, "file_stable_s", 3.0)
        self.poll_s = poll_s
        self._local = local
        self._session_provider = session_provider or (lambda: None)
        self._observers = []
        self._observer = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        # дозревание: путь -> (размер, момент последнего изменения размера)
        self._tracked: Dict[str, tuple] = {}
        self._tracked_lock = threading.Lock()
        # задача 4: обработанные ключи (имя, размер, mtime) этого запуска
        self._done_keys: set = set()
        self.processed: List[Dict[str, object]] = []
        self.errors = 0
        # кэши для таблиц результатов (v1.2): последние отсчёты каналов
        # (СКДО/кросс-СКДО) и последний спектр (ФШ/полные данные)
        self._channel_cache: Dict[str, List[float]] = {}
        self._spectrum_cache = None

    # --- Наблюдение (задача 1) ------------------------------------------------

    def note_event(self, path: str) -> None:
        """Событие watchdog: файл создан/изменён — ставится на дозревание."""
        kind = classify(Path(path).name)
        if kind is None:
            return
        with self._tracked_lock:
            self._tracked.setdefault(str(path), None)

    def _scan(self) -> None:
        """Полное сканирование папок наблюдения: файлы, не попавшие в события.

        Устойчивость (задача 6): часть событий может потеряться при
        конкурентом доступе; раз в цикл папки сканируются целиком.
        Список папок пересчитывается на каждом такте — созданная позже
        старта папка подхватывается без перезапуска (NFR-03).
        """
        self.watch_dirs = effective_watch_dirs(self.settings)
        for _label, directory in self.watch_dirs:
            try:
                entries = list(directory.rglob("*"))
            except OSError as exc:
                logger.warning("Папка данных %s недоступна: %s", directory, exc)
                continue
            for entry in entries:
                if entry.is_file() and classify(entry.name):
                    with self._tracked_lock:
                        self._tracked.setdefault(str(entry), None)

    # --- Дозревание (задача 2) ------------------------------------------------

    def _matured(self) -> List[str]:
        """Файлы с размером, стабильным file_stable_s секунд.

        Порядок: каналы ch0/ch1 раньше CSV (кэши каналов к моменту
        спектра — таблицы v1.2 заполнены), затем прочие форматы.
        """
        now = time.time()
        ready = []
        with self._tracked_lock:
            for path, state in list(self._tracked.items()):
                try:
                    stat = Path(path).stat()
                except OSError:
                    continue                       # файл ещё пишется/исчез
                size = stat.st_size
                mtime = stat.st_mtime
                if state is None or state[0] != size:
                    self._tracked[path] = (size, now, mtime)
                    continue
                if now - state[1] >= self.stable_s:
                    ready.append(path)
            for path in ready:
                del self._tracked[path]
        ready.sort(key=_mature_priority)
        return ready

    # --- Разбор и запись (задача 3) -------------------------------------------

    def _already_done(self, path: Path, size: int, mtime: float) -> bool:
        """Задача 4: повторная обработка не создаёт дублей."""
        if (path.name, size, round(mtime, 3)) in self._done_keys:
            return True
        if self._local is not None:
            try:
                if self._local.is_file_processed(path.name, size):
                    return True
            except local_db.LocalDBError:
                pass                              # журнал недоступен — обработаем
        return False

    def _write_rows(self, table: str, rows: List[tuple]) -> int:
        if not rows or self._local is None:
            return 0
        try:
            return self._local.insert_many(table, rows)
        except local_db.LocalDBError as exc:
            logger.error("Запись в %s не выполнена: %s", table, exc)
            return 0

    def _ts(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # --- Таблицы результатов измерения (v1.2) -------------------------------

    def _store_results_ch(self, kind: str, session_id, ts: str) -> int:
        """СКДО одного канала 1/10/100 с — vch325_skdo_results.

        Каналы-фильтры: ch0, ch1; кросс-пара — когда оба канала уже
        обработаны (_store_results_cross)."""
        rows = results.skdo_result_rows(session_id, self._channel_cache.get("ch0", []),
                                        self._channel_cache.get("ch1", []))
        keep = [r for r in rows if r[2] == kind or r[2] == "cross"]
        return self._write_rows("vch325_skdo_results", keep)

    def _store_results_cross(self, session_id, ts: str) -> int:
        """Кросс-СКДО и полные данные по обоим каналам (v1.2).

        Вызывается по спектру CSV: к этому моменту каналы ch0/ch1
        обычно уже обработаны (порядок файлов ПО: каналы, затем CSV).
        Полная таблица vch325_measurements — спектр, отсчёты и СКДО
        по всем окнам 1–1024 с."""
        ch0 = self._channel_cache.get("ch0", [])
        ch1 = self._channel_cache.get("ch1", [])
        if not (ch0 or ch1):
            return 0
        rows = results.measurement_rows(session_id, ch0, ch1,
                                        spectrum=self._spectrum_cache)
        return self._write_rows("vch325_measurements", rows)

    def _handle(self, kind: str, path: Path) -> tuple:
        """Разбор одного файла; возвращает (rows_written, warnings).

        Этапы 5 и v1.2: таблицы переноса (skdo_points, keypoints,
        full/samples по ключам) + таблицы результатов измерения
        (results.py): СКДО 1/10/100 с по фильтрам, ФШ на отстройках
        1…100 000 Гц, полные данные измерения — всегда.
        """
        session_id = self._session_provider()
        ts = self._ts()
        data = PARSERS[kind](path)
        rows = 0
        if kind in ("ch0", "ch1"):
            values = data.values
            # СКДО — отклонение Алана по отсчётам канала (задача 3)
            taus = [t for t in SKDO_TAUS if len(values) >= 2 * t]
            skdo = allan_deviation(values, tuple(taus))
            skdo_rows = [(session_id, ts, "skdo", kind, tau, sigma)
                         for tau, sigma in zip(taus, skdo)
                         if sigma is not None]
            rows += self._write_rows("vch325_skdo_points", skdo_rows)
            # таблица результатов: СКДО 1/10/100 с по фильтрам (v1.2)
            self._channel_cache[kind] = values
            rows += self._store_results_ch(kind, session_id, ts)
            if config_loader.get_bool(self.settings, "samples_to_db", False):
                samples = [(session_id, kind, i, v)
                           for i, v in enumerate(values)]
                rows += self._write_rows("vch325_samples", samples)
        elif kind == "csv":
            points = [(session_id, ts, curve, f_hz, level)
                      for curve, f_hz, level in data.keypoints()
                      if level is not None]
            rows += self._write_rows("vch325_spectrum_keypoints", points)
            # таблицы результатов: ФШ на отстройках + полная кривая (v1.2)
            fsh = results.fsh_result_rows(session_id, data)
            rows += self._write_rows("vch325_fsh_results", fsh)
            meas = results.measurement_rows(session_id, [], [], spectrum=data)
            rows += self._write_rows("vch325_measurements", meas)
            self._spectrum_cache = data
            self._store_results_cross(session_id, ts)
            if config_loader.get_bool(self.settings, "full_spectra_to_db",
                                      False) and data.grid:
                full = [(session_id, ts, curve, f, v)
                        for curve, levels in data.curves.items()
                        for f, v in zip(data.grid, levels)]
                rows += self._write_rows("vch325_spectrum_full", full)
        elif kind == "dat":
            if config_loader.get_bool(self.settings, "samples_to_db", False):
                samples = [(session_id, "dat", i, v)
                           for i, v in data.records]
                rows += self._write_rows("vch325_samples", samples)
            if data.session_breaks:
                logger.info("%s: сбросы индекса (границы сессий) на записях %s",
                            path.name, data.session_breaks)
                if self._local is not None:
                    try:
                        self._local.add_event(
                            "INFO", "file_watcher",
                            f"{path.name}: сбросы индекса (границы сессий) "
                            f"на записях {data.session_breaks}")
                    except local_db.LocalDBError:
                        pass
        elif kind == "inf":
            for record in data.records:          # метаданные сессий (задача 3)
                if record.is_header:
                    continue
                note = f"{record.dut_label} / {record.ref_label}".strip(" /")
                try:
                    self._local.add_session(
                        mode="", measure_s=None, pause_s=None,
                        operator="", note=note or "",
                        started_at=(record.start.strftime(
                            "%Y-%m-%d %H:%M:%S") if record.start else None),
                        stopped_at=(record.end.strftime(
                            "%Y-%m-%d %H:%M:%S") if record.end else None))
                    rows += 1
                except (AttributeError, local_db.LocalDBError) as exc:
                    logger.error("Сессия не записана: %s", exc)
        return rows, data.warnings, data.errors, session_id

    def process(self, path) -> Dict[str, object]:
        """Полный цикл обработки дозревшего файла (задачи 3–5).

        Возвращает сводку {name, kind, status, rows, warnings, errors};
        ошибки разбора не прерывают мониторинг (NFR-03) — фиксируются
        в журнале и событиях.
        """
        path = Path(path)
        kind = classify(path.name)
        if kind is None:
            return {"name": path.name, "kind": None, "status": "skipped"}
        try:
            stat = path.stat()
        except OSError as exc:
            return {"name": path.name, "kind": kind, "status": "error",
                    "error": str(exc)}
        size, mtime = stat.st_size, stat.st_mtime
        if self._already_done(path, size, mtime):
            logger.info("Файл уже обработан — пропуск: %s", path.name)
            return {"name": path.name, "kind": kind, "status": "duplicate"}
        try:
            rows, warnings, errors, session_id = self._handle(kind, path)
        except Exception as exc:                   # noqa: BLE001
            logger.exception("Разбор %s не выполнен", path.name)
            errors, rows = [str(exc)], 0
            session_id = self._session_provider()
        status = "error" if errors else "ok"
        self._done_keys.add((path.name, size, round(mtime, 3)))
        # журнал обработки (задача 4)
        if self._local is not None:
            try:
                self._local.insert_many("vch325_files", [(
                    session_id, path.name, kind, size,
                    datetime.fromtimestamp(mtime).strftime(
                        "%Y-%m-%d %H:%M:%S"), self._ts())])
                for warn in warnings:
                    self._local.add_event("WARNING", "file_watcher",
                                          f"{path.name}: {warn}")
                if errors:
                    self._local.add_event("ERROR", "file_watcher",
                                          f"{path.name}: {errors[0]}")
                else:
                    self._local.add_event("INFO", "file_watcher",
                                           f"{path.name} ({kind}) обработан: "
                                           f"строк {rows}")
            except local_db.LocalDBError as exc:
                logger.error("Журнал файлов не записан: %s", exc)
        # архив (задача 5)
        archived = None
        try:
            target = self.archive_dir / self._archive_rel(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            archived = str(target)
        except OSError as exc:
            logger.error("Архивирование %s не выполнено: %s", path.name, exc)
        self.processed.append({"name": path.name, "kind": kind,
                               "status": status, "rows": rows,
                               "warnings": len(warnings),
                               "errors": len(errors),
                               "archived": archived})
        if errors:
            self.errors += 1
        return {"name": path.name, "kind": kind, "status": status,
                "rows": rows, "warnings": warnings, "errors": errors,
                "archived": archived}

    def _archive_rel(self, path: Path) -> Path:
        """Относительный путь файла в архиве: по папке наблюдения-источнику.

        Файлы из общей data_dir лежат в архиве по прежней схеме
        (архив/<подпапки>), из отдельных dat_dir/txt_dir — в подпапках
        dat/ и txt/ (разные директории не смешиваются).
        """
        for label, directory in self.watch_dirs:
            if path.is_relative_to(directory):
                rel = path.relative_to(directory)
                return rel if label == "data" else Path(label) / rel
        return Path(path.name)

    # --- Поток мониторинга ------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                         name="file-watcher")
        self._thread.start()
        self._start_observer()

    def _start_observer(self) -> None:
        """Задача 1: наблюдатели watchdog за всеми папками наблюдения."""
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer

            watcher = self

            class Handler(FileSystemEventHandler):
                def on_any_event(self, event):
                    if not event.is_directory:
                        watcher.note_event(event.src_path)

            if Observer is not None:
                for _label, directory in self.watch_dirs:
                    if not directory.is_dir():
                        continue
                    observer = Observer()
                    observer.schedule(
                        Handler(), str(directory), recursive=True)
                    observer.daemon = True
                    observer.start()
                    self._observers.append(observer)
                    logger.info("watchdog следит за %s", directory)
        except Exception as exc:                 # noqa: BLE001
            logger.warning("watchdog недоступен (%s) — остаётся "
                          "периодическое сканирование", exc)

    def _loop(self) -> None:
        """Цикл: сканирование, дозревание, обработка (критерий: ≤ 5 с)."""
        logger.info("Мониторинг папок данных: %s (дозревание %d с)",
                    ", ".join(str(d) for _l, d in self.watch_dirs),
                    self.stable_s)
        while not self._stop.wait(self.poll_s):
            self._scan()
            for path in self._matured():
                self.process(path)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        for observer in self._observers:
            observer.stop()
            try:
                observer.join(timeout=timeout)
            finally:
                pass
        self._observers = []
        if self._observer is not None:
            self._observer.stop()
            try:
                self._observer.join(timeout=timeout)
            finally:
                self._observer = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())
