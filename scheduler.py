"""Планировщик режимов измерения VCH-325 — этап 6 (раздел 9.7, таблица 20).

Три режима таблицы 7 плана:
* single     — разовый замер длительности T: «Старт», по истечении T —
               «Остановить» и закрытие сессии;
* cycle      — замер T с — «Остановить» — пауза P с — новый замер
               (число циклов задаётся либо до нажатия «Стоп»);
* continuous — «Старт» один раз, измерение не прерывается; каждые
               snapshot_interval_s фиксация результата (событие,
               скрины снимает screen_grab по своему таймеру этапа 4).

Управление приходит из REST API (webapp — задача 2): start/stop с
валидацией параметров (T и P — целые секунды, T 1…86 400, P 0…86 400),
клики по окну ПО VCH325 идут через подменяемые click_start/click_stop
(как capture_fn в screen_grab): логика режимов проверяется на моках
без Windows, на стенде работают штатные клики VchControl.

Блокировки (задача 3): повторный «Старт» при активном замере —
SchedulerError; «Стоп» работает в любом режиме и любой фазе (раздел 4.4
плана); клики окна и захваты скринов сериализуются контроллером VchControl.

Индикация (задача 4): command_status() возвращает режим, фазу цикла,
остаток до конца замера и счётчик циклов — панель и /api/scheduler
показывают их оператору (таблица 20).

Восстановление после перезапуска (задача 5): recover_unfinished()
закрывает незакрытые сессии в резерве с пометкой «перезапуск
приложения» — следующая сессия получает новый id. Автозапуск по
расписанию не реализуется отдельным ключом: режим всегда выбирает
оператор кнопкой (см. раздел 4.3 «Оператор (либо расписание)» —
расписание подставляется внешним watchdog-запуском /healthz и REST API).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, Optional

import config_loader
import local_db

logger = logging.getLogger("vch325.scheduler")

# Валидация параметров (задача 2): T и P — целые секунды 0…86 400
MAX_SECONDS = 86_400

MODES = ("single", "cycle", "continuous")

# Шаг ожидания фаз (замер/пауза): остаток обновляется ~5 раз в секунду.
# Ключ scheduler_tick_s (тесты/ускоренные прогоны) задаёт другой шаг.
TICK_S = 0.2


class SchedulerError(RuntimeError):
    """Команда не принята: конфликт состояний или неверные параметры."""


# --- Валидация параметров (задача 2) ----------------------------------------

def validate_params(mode: str, measure_s: int, pause_s: int,
                    cycles: Optional[int] = None) -> Dict[str, int]:
    """Проверка параметров команды start; возвращает нормализованные.

    mode — single | cycle | continuous; T от 1 до 86 400 с, P от 0 до
    86 400 с (таблица 20); число циклов ≥ 1 или None («до Стоп»).
    """
    if mode not in MODES:
        raise SchedulerError(
            f"неизвестный режим «{mode}» — single, cycle или continuous")
    if not isinstance(measure_s, int) or isinstance(measure_s, bool):
        raise SchedulerError("T должно быть целым числом секунд")
    if not isinstance(pause_s, int) or isinstance(pause_s, bool):
        raise SchedulerError("P должно быть целым числом секунд")
    if not 1 <= measure_s <= MAX_SECONDS:
        raise SchedulerError(
            f"T вне диапазона: {measure_s} (допустимо 1–86 400 с)")
    if not 0 <= pause_s <= MAX_SECONDS:
        raise SchedulerError(
            f"P вне диапазона: {pause_s} (допустимо 0–86 400 с)")
    if cycles is not None and cycles < 1:
        raise SchedulerError("число циклов должно быть 1 и больше")
    return {"measure_s": measure_s, "pause_s": pause_s}


# --- Планировщик -------------------------------------------------------------

class Scheduler:
    """Выполняет режимы измерения в одном фоновом потоке (таблица 20).

    Один Scheduler на процесс: команды из REST API сериализуются
    командной блокировкой, режим выполняется фоновым потоком; клики
    идут через подменяемые click_start/click_stop — на стенде это
    VchControl, в тестах — счётчики без Windows.
    """

    def __init__(self, settings: Dict[str, str],
                 local: Optional[local_db.LocalDB] = None,
                 click_start: Optional[Callable[[], None]] = None,
                 click_stop: Optional[Callable[[], None]] = None):
        """settings — словарь из config_loader; local — локальный резерв
        (сессии и события, задачи 3–5); click_* подменяются тестами,
        на стенде None — клики через штатный VchControl (лениво)."""
        self.settings = dict(settings)
        self._local = local
        self._click_start = click_start
        self._click_stop = click_stop
        # шаг ожидания фаз: 0.2 с; тесты ускоряют ключом scheduler_tick_s
        self._tick_s = config_loader.get_float(
            settings, "scheduler_tick_s", TICK_S)
        if self._tick_s <= 0 or self._tick_s > 60:
            self._tick_s = TICK_S
        self._lock = threading.Lock()          # всё состояние под ней
        self._thread: Optional[threading.Thread] = None
        self._shutdown = threading.Event()     # остановка планировщика
        self._new_cmd = threading.Event()      # поступила команда start
        self._pending: Optional[Dict[str, object]] = None
        self._stopping = False                 # «Стоп» от оператора
        # состояние для панели (задача 4)
        self.status: Dict[str, object] = {
            "active": False, "mode": None, "phase": "idle",
            "measure_s": None, "pause_s": None, "cycles": None,
            "cycle_count": 0, "remain_s": None, "session_id": None,
        }

    # --- Клики (подменяемые) --------------------------------------------------

    def set_clicks(self, click_start: Callable[[], None],
                   click_stop: Callable[[], None]) -> None:
        """Подмена клик-функций (мок-объекты этапа 6, задача 6)."""
        self._click_start = click_start
        self._click_stop = click_stop

    def _do_click_start(self) -> None:
        """Клик «Старт»: штатный VchControl или подменённый (диагностика)."""
        try:
            fn = self._click_start
            if fn is None:
                import vch_control                 # ленивый импорт
                fn = vch_control.VchControl(self.settings).click_start
            fn()
        except Exception as exc:                   # noqa: BLE001
            self._event("ERROR", f"клик «Старт» не выполнен: {exc}")

    def _do_click_stop(self) -> None:
        """Клик «Остановить» — работает в любом режиме и фазе."""
        try:
            fn = self._click_stop
            if fn is None:
                import vch_control                 # ленивый импорт
                fn = vch_control.VchControl(self.settings).click_stop
            fn()
        except Exception as exc:                   # noqa: BLE001
            self._event("ERROR", f"клик «Остановить» не выполнен: {exc}")

    # --- Команды из REST API (задачи 2–3) -----------------------------------

    def command_start(self, mode: str, measure_s: int, pause_s: int = 0,
                      cycles: Optional[int] = None) -> Dict[str, object]:
        """Команда «Старт»: проверка, запуск потока режима.

        Повторный старт при активном замере — SchedulerError: сначала
        «Стоп» (задача 3, раздел 4.4). Возвращает состояние для панели.
        """
        validate_params(mode, measure_s, pause_s, cycles)
        with self._lock:
            if self.status["active"]:
                raise SchedulerError(
                    "повторный «Старт» заблокирован: замер активен "
                    f"(режим {self.status['mode']}, фаза "
                    f"{self.status['phase']}) — сначала «Стоп»")
            self.status.update(
                active=True, mode=mode, phase="measure", measure_s=measure_s,
                pause_s=pause_s, cycles=cycles, cycle_count=0,
                remain_s=measure_s, session_id=None)
            self._pending = {"mode": mode, "measure_s": measure_s,
                             "pause_s": pause_s, "cycles": cycles}
            self._new_cmd.set()
        self._ensure_thread()
        logger.info("Старт: режим %s, T=%d с, P=%d с%s", mode, measure_s,
                    pause_s, f", циклов {cycles}" if cycles else "")
        return dict(self.status)

    def command_stop(self) -> Dict[str, object]:
        """Команда «Стоп»: останавливает текущий режим в любой фазе.

        Флаг _stopping виден потоку режима — фазы сворачиваются, сессия
        закрывается кликом «Остановить»; команда дожидается (раздел 4.4:
        «Стоп» работает всегда)."""
        with self._lock:
            if not self.status["active"]:
                raise SchedulerError("«Стоп» заблокирован: замер не активен")
            self._stopping = True
            phase = self.status["phase"]
        self._wait_stopped()
        with self._lock:
            self._stopping = False
            result = dict(self.status)
        logger.info("Стоп: режим %s (%s), выполнено циклов %d",
                    result.get("mode"), phase, result.get("cycle_count"))
        return result

    def command_status(self) -> Dict[str, object]:
        """Снимок состояния для панели и /api/scheduler (задача 4)."""
        with self._lock:
            return dict(self.status)

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        # Поток создаётся после постановки команды: событие уже взведено
        # (set в command_start) — не сбрасываем его, иначе wait() виснет.
        self._shutdown.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="scheduler")
        self._thread.start()

    def _wait_stopped(self, timeout: float = 10.0) -> None:
        """Ждёт, пока режим закроет сессию и активность спадёт."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if not self.status["active"]:
                    return
                thread = self._thread
            if thread is not None and not thread.is_alive():
                return
            time.sleep(0.02)
        logger.warning("«Стоп» не дождался завершения режима за %.0f с",
                       timeout)

    # --- Поток режима (задача 1) ---------------------------------------------

    def _loop(self) -> None:
        """Цикл планировщика: команды start, пока приложение работает."""
        while not self._shutdown.is_set():
            self._new_cmd.wait()
            if self._shutdown.is_set():
                break
            with self._lock:
                cmd, self._pending = self._pending, None
                self._new_cmd.clear()
            if cmd is None:
                continue
            self._execute(cmd)
        if self.status["active"]:
            self._close_session(note="остановка приложения")

    def _execute(self, cmd: Dict[str, object]) -> None:
        """Выполняет одну команду start до конца режима или до «Стоп»."""
        mode, measure_s = cmd["mode"], cmd["measure_s"]
        pause_s, cycles = cmd["pause_s"], cmd["cycles"]
        try:
            if mode == "single":
                session_id = self._open_session(mode, measure_s, pause_s)
                self._set_status(session_id=session_id)
                self._phase_measure(measure_s,
                                    note="разовый замер завершён")
                self._close_session()
            elif mode == "cycle":
                done = 0
                while cycles is None or done < cycles:
                    if self._stop_requested():
                        break
                    session_id = self._open_session(mode, measure_s, pause_s)
                    self._set_status(session_id=session_id, cycle_count=done)
                    self._phase_measure(
                        measure_s, note=f"цикл {done + 1} завершён")
                    self._close_session()
                    done += 1
                    self._set_status(cycle_count=done)
                    if cycles is not None and done >= cycles:
                        break
                    if pause_s > 0:
                        self._phase_pause(pause_s)
                        if self._stop_requested():
                            break
                self._event("INFO", f"режим cycle завершён: {done} цикл(ов)")
            elif mode == "continuous":
                session_id = self._open_session(mode, measure_s, pause_s)
                self._set_status(session_id=session_id)
                while not self._stop_requested():
                    self._phase_measure(
                        self.snapshot_s,
                        note="фиксация результата (непрерывный режим)")
                self._close_session(
                    note=None if self._stopping else "остановка приложения")
        except Exception:                            # noqa: BLE001
            logger.exception("Сбой выполнения режима %s", mode)
            self._close_session(note="сбой планировщика")
        finally:
            with self._lock:
                self.status.update(active=False, phase="idle",
                                   remain_s=None, session_id=None)

    def _phase_measure(self, measure_s: int, note: str) -> None:
        """Фаза «замер/фиксация»: переименование файлов данных, клик «Старт»,
        ожидание T с по TICK_S, обновление остатка на панели; по истечении —
        клик «Стоп», событие.

        Перед каждым стартом файлы данных переименовываются: прибор
        дописывает в них при остановке/старте, а переименование даёт ему
        свежие файлы (ключ rotate_files_on_start). В непрерывном режиме
        measure_s = snapshot_interval_s: каждый такой отрезок — фиксация
        результата (таблица 7)."""
        self._set_status(phase="measure")
        self._rotate_files_before_start()
        self._do_click_start()
        deadline = time.monotonic() + measure_s
        while time.monotonic() < deadline:
            if self._stop_requested():
                return
            self._set_status(
                remain_s=max(0, int(round(deadline - time.monotonic()))))
            time.sleep(self._tick_s)
        self._do_click_stop()
        self._set_status(remain_s=0)
        self._event("INFO", note)

    def _phase_pause(self, pause_s: int) -> None:
        """Фаза «пауза цикла»: остаток паузы на панели (задача 4)."""
        self._set_status(phase="pause")
        deadline = time.monotonic() + pause_s
        while time.monotonic() < deadline:
            if self._stop_requested():
                return
            self._set_status(
                remain_s=max(0, int(round(deadline - time.monotonic()))))
            time.sleep(self._tick_s)
        self._set_status(remain_s=0)

    def _stop_requested(self) -> bool:
        """«Стоп» от оператора или остановка приложения."""
        return self._stopping or self._shutdown.is_set()

    def _rotate_files_before_start(self) -> None:
        """Переименование файлов данных перед стартом замера.

        Прибор дописывает в файлы при остановке/старте — перед каждым
        стартом файлы переименовываются с суффиксом времени
        (file_watcher.rotate_data_files), чтобы данные не смешивались.
        Отказ не прерывает старт замера (NFR-03): фиксируется событием.
        """
        if not config_loader.get_bool(self.settings, "rotate_files_on_start",
                                     True):
            return
        try:
            import file_watcher                     # ленивый импорт
            renamed = file_watcher.rotate_data_files(self.settings)
        except Exception as exc:                    # noqa: BLE001
            self._event("ERROR",
                        f"переименование файлов перед стартом не выполнено: {exc}")
            return
        if renamed:
            names = ", ".join(item["name"] for item in renamed[:10])
            more = f" (+{len(renamed) - 10})" if len(renamed) > 10 else ""
            self._event("INFO", "перед стартом переименовано файлов: "
                        f"{len(renamed)} — {names}{more}")
            logger.info("Переименовано перед стартом: %d", len(renamed))

    # --- Сессии и события в резерве (задачи 3–5) ----------------------------

    def _set_status(self, **fields) -> None:
        with self._lock:
            self.status.update(fields)

    def _open_session(self, mode: str, measure_s: int,
                      pause_s: int) -> Optional[int]:
        """Сессия измерения в vch325_sessions; отказ — без прерывания."""
        if self._local is None:
            return None
        try:
            return self._local.add_session(mode, measure_s, pause_s)
        except local_db.LocalDBError as exc:
            logger.error("Сессия не записана в резерв: %s", exc)
            return None

    def _close_session(self, note: Optional[str] = None) -> None:
        """Закрытие сессии: клик «Остановить» + запись остановки."""
        self._do_click_stop()
        with self._lock:
            session_id = self.status.get("session_id")
        if self._local is not None and session_id is not None:
            try:
                self._local.finish_session(session_id, note=note)
            except local_db.LocalDBError as exc:
                logger.error("Сессия не закрыта в резерве: %s", exc)
        self._event("INFO", "сессия %s закрыта%s" % (
            session_id if session_id is not None else "—",
            f": {note}" if note else ""))

    def _event(self, level: str, message: str) -> None:
        if self._local is None:
            return
        with self._lock:
            session_id = self.status.get("session_id")
        try:
            self._local.add_event(level, "scheduler", message,
                                   session_id=session_id)
        except local_db.LocalDBError as exc:
            logger.error("Событие не записано в резерв: %s", exc)

    # --- Восстановление и остановка (задача 5) --------------------------------

    def recover_unfinished(self) -> list:
        """Незакрытые сессии после перезапуска закрываются с пометкой.

        Возвращает id закрытых сессий (пустой список — нечего было
        закрывать); отказ резерва — ошибка в журнале, приложение
        продолжает работу (NFR-03).
        """
        if self._local is None:
            return []
        try:
            closed = self._local.close_unfinished_sessions(
                note="перезапуск приложения")
        except local_db.LocalDBError as exc:
            logger.error("Восстановление сессий не выполнено: %s", exc)
            return []
        if closed:
            logger.info("Восстановление: закрыто незакрытых сессий — %d",
                        len(closed))
        return closed

    def stop(self, timeout: float = 5.0) -> None:
        """Остановка потока планировщика; незакрытая сессия закрывается."""
        self._shutdown.set()
        self._new_cmd.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def snapshot_s(self) -> int:
        """Интервал фиксации непрерывного режима (snapshot_interval_s)."""
        return config_loader.get_int(self.settings, "snapshot_interval_s", 600)
