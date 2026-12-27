"""Периодический захват окна ПО VCH325 в PNG — этап 4 (раздел 9.5).

Таймер с интервалом screenshot_interval_s (задача 1), сохранение
в screens_dir с автоматическим созданием подпапок по датам (задача 2),
регистрация каждого скрина в vch325_screenshots с привязкой к активной
сессии (задача 3), отдельный скрин по требованию — кнопка «Снять скрин
сейчас» в веб-интерфейсе (задача 4: POST /api/screenshots/now в
webapp). Опция OCR таблицы значений со скринов (задача 5) — ключ
screenshot_ocr, по умолчанию выключена: значения берутся из CSV
(этап 5, FR-08).

Захват подменяем (capture_fn) — как бэкенд VchControl в этапе 3:
логика таймера, имён и учёта проверяется тестами без Windows, а на
машине стенда работает штатный путь через VchControl.capture_window_png
(этап 3, задача 5). Снимок и клики идут через один контроллер —
сериализация захвата с кликами обеспечена его блокировкой.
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

logger = logging.getLogger("vch325.screen_grab")


class ScreenGrabError(RuntimeError):
    """Захват не выполнен: окно недоступно, каталог не записывается и т. п."""


def default_capture_factory(settings: Dict[str, str]) -> Callable[[str], str]:
    """Штатный захват: окно ПО VCH325 через VchControl (этап 3, задача 5)."""
    import vch_control                                        # ленивый импорт

    control = vch_control.VchControl(settings)

    def capture(out_path: str) -> str:
        return control.capture_window_png(out_path)

    return capture


class ScreenGrab:
    """Периодический захват окна ПО VCH325 в PNG (таблица 18)."""

    def __init__(self, settings: Dict[str, str],
                 capture_fn: Optional[Callable[[str], str]] = None,
                 local: Optional[local_db.LocalDB] = None,
                 session_provider: Optional[Callable[[], Optional[int]]] = None):
        """settings — словарь из config_loader; capture_fn подменяется
        тестами; local — локальный резерв (учёт скринов, задача 3);
        session_provider возвращает id активной сессии или None —
        подключается планировщиком на этапе 6.
        """
        self.settings = dict(settings)
        self.interval_s = config_loader.get_int(
            settings, "screenshot_interval_s", 60)
        self.screens_dir = Path(config_loader.resolve_path(
            settings.get("screens_dir", r".\screens")))
        self.ocr_enabled = config_loader.get_bool(
            settings, "screenshot_ocr", False)
        self._capture_fn = capture_fn
        self._local = local
        self._session_provider = session_provider or (lambda: None)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # захват по кнопке не пересекается с захватом по таймеру
        self._capture_lock = threading.Lock()
        # последний снимок — для панели и /live (даже если БД недоступна)
        self.last: Optional[Dict[str, object]] = None
        self.captured: int = 0
        self.failed: int = 0

    # --- Один снимок (задачи 1–3) -----------------------------------------

    def _ensure_capture(self) -> Callable[[str], str]:
        """Функция захвата: подменённая или штатная (создаётся лениво)."""
        if self._capture_fn is None:
            self._capture_fn = default_capture_factory(self.settings)
        return self._capture_fn

    def _make_path(self, now: datetime) -> Path:
        """Имя файла по времени: screens/ГГГГ-ММ-ДД/vch325_ГГГГММДД_ЧЧММСС.png.

        Подпапка по дате создаётся автоматически (задача 2); файлы разных
        дней не сваливаются в один каталог.
        """
        sub = self.screens_dir / now.strftime("%Y-%m-%d")
        sub.mkdir(parents=True, exist_ok=True)
        return sub / f"vch325_{now.strftime('%Y%m%d_%H%M%S')}.png"

    def _record(self, session_id: Optional[int], rel_path: str,
                ts: str) -> None:
        """Регистрация скрина в vch325_screenshots (задача 3).

        Отказ резерва не роняет захват: PNG уже сохранён, ошибка — в журнал
        (NFR-03); при появлении MySQL строка уедет перезаписью db_sync.
        """
        if self._local is None:
            return
        try:
            self._local.add_screenshot(session_id, "window", rel_path, ts)
        except local_db.LocalDBError as exc:
            logger.error("Скрин не записан в резерв: %s", exc)

    def capture_once(self) -> Dict[str, object]:
        """Один снимок: захват, файл и учёт; вызывается таймером и кнопкой.

        Возвращает {path, url, session_id, ts, size, in_db}. Ошибки захвата —
        ScreenGrabError (таймер журналирует и продолжает, кнопка
        показывает оператору). PNG всегда сохраняется локально в screens_dir;
        при доступной MySQL блоб дополнительно пишется в таблицу
        vch325_screenshot_blobs (создаётся при отсутствии), иначе — только
        локально (NFR-03: захват не прерывается).
        """
        now = datetime.now()
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        out = self._make_path(now)
        session_id = self._session_provider()
        with self._capture_lock:
            try:
                self._ensure_capture()(str(out))
            except ScreenGrabError:
                raise
            except Exception as exc:                     # noqa: BLE001
                raise ScreenGrabError(f"снимок окна не получен: {exc}") from exc
        self.captured += 1
        rel_path = str(out.relative_to(self.screens_dir)).replace("\\", "/")
        try:
            size = out.stat().st_size
        except OSError:
            size = None
        in_db = self._store_blob(session_id, ts, rel_path, out)
        self.last = {"path": rel_path, "url": f"/screens/{rel_path}",
                     "session_id": session_id, "ts": ts, "size": size,
                     "in_db": in_db, "captured": self.captured}
        self._record(session_id, rel_path, ts)
        logger.info("Скрин №%d: %s (сессия %s)%s", self.captured, out,
                    session_id if session_id is not None else "—",
                    " — в MySQL" if in_db else " — локально")
        return self.last

    def _store_blob(self, session_id: Optional[int], ts: str,
                    rel_path: str, out: Path) -> bool:
        """PNG-блоб в MySQL при доступности (иначе — локальный файл).

        Отказ БД не роняет захват: PNG уже сохранён локально, ошибка —
        в журнал (NFR-03); строка учёта в резерве остаётся источником
        для перезаписи db_sync.
        """
        try:
            png = out.read_bytes()
        except OSError as exc:
            logger.warning("PNG не прочитан для записи в MySQL: %s", exc)
            return False
        if not png:
            return False
        try:
            return db.store_screenshot_blob(
                self.settings, session_id, ts, "window", rel_path, png)
        except Exception as exc:                       # noqa: BLE001
            logger.warning("Скрин-блоб не записан в MySQL: %s", exc)
            return False

    # --- Таймер (задача 1) ---------------------------------------------------

    def start(self) -> None:
        """Запуск фоновой нити захвата; interval <= 0 — захват выключен."""
        if self._thread is not None and self._thread.is_alive():
            return
        if self.ocr_enabled:
            logger.warning("screenshot_ocr=1: OCR таблицы значений со "
                           "скринов не реализован — значения берутся из "
                           "CSV (этап 5, FR-08)")
        if self.interval_s <= 0:
            logger.info("Захват скринов выключен (screenshot_interval_s=%d)",
                        self.interval_s)
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="screen-grab")
        self._thread.start()

    def _loop(self) -> None:
        """Цикл: снимок каждые interval секунд; ошибки не прерывают (NFR-03)."""
        logger.info("Захват скринов: каждые %d с в %s",
                    self.interval_s, self.screens_dir)
        while not self._stop.wait(self.interval_s):
            try:
                self.capture_once()
            except ScreenGrabError as exc:
                self.failed += 1
                logger.error("Скрин не снят (%d-я ошибка): %s",
                             self.failed, exc)
            except Exception:                            # noqa: BLE001
                self.failed += 1
                logger.exception("Неожиданная ошибка захвата скринов")

    def stop(self, timeout: float = 5.0) -> None:
        """Остановка фоновой нити (выключение приложения)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())
