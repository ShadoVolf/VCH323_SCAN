"""Управление окном штатной программы VCH325 (pywinauto) — этап 3.

Единственный сериализованный исполнитель действий с окном (раздел 4.4
плана): клики и чтение состояния никогда не пересекаются. Все подписи
— заголовок окна, названия кнопок — берутся из settings.cfg, поэтому
обновление интерфейса ПО прибора лечится правкой конфига, а не кода
(риск 1 таблицы 28).

Реальный бэкенд (pywinauto, backend uia) доступен только под Windows
и импортируется лениво; в тестах и на машинах разработки используется
подставной бэкенд — логика управления проверяется без прибора
(раздел 9.4, задача 6 — ручные испытания на машине с ПО VCH325).
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
from typing import Callable, Dict, List, Optional

import config_loader

logger = logging.getLogger("vch_control")


class VchControlError(RuntimeError):
    """Ошибка автоматизации: диагностика для оператора, не сырой текст."""


class VchWindowNotFoundError(VchControlError):
    """Окно ПО VCH325 не найдено по заголовку из settings.cfg."""


class VchButtonNotFoundError(VchControlError):
    """Кнопка не найдена в окне — проверьте ключ settings.cfg."""


# --- Реальный бэкенд: pywinauto (только Windows, ленивый импорт) ------------


class _PywinautoButton:
    """Кнопка окна: invoke() как основной путь, click_input() — запасной."""

    def __init__(self, obj):
        self._obj = obj

    def click(self) -> None:
        try:
            self._obj.invoke()
        except Exception:                     # часть кнопок — toggle-элементы
            self._obj.click_input()


class _PywinautoWindow:
    """Окно ПО VCH325 из pywinauto: тексты, кнопки, восстановление, снимок."""

    def __init__(self, obj):
        self._obj = obj

    def window_text(self) -> str:
        return self._obj.window_text() or ""

    def texts(self) -> List[str]:
        out = [self.window_text()]
        try:
            for control in self._obj.descendants():
                text = control.window_text()
                if text:
                    out.append(text)
        except Exception:                     # чтение текстов не критично
            pass
        return out

    def button(self, label: str) -> Optional[_PywinautoButton]:
        for control in self._obj.descendants(control_type="Button"):
            if (control.window_text() or "").strip() == label:
                return _PywinautoButton(control)
        return None

    def is_minimized(self) -> bool:
        try:
            return bool(self._obj.is_minimized())
        except Exception:
            return False

    def restore(self) -> None:
        self._obj.restore()

    def set_focus(self) -> None:
        try:
            self._obj.set_focus()
        except Exception as exc:               # перекрытие не должно ронять клик
            logger.warning("set_focus не выполнен: %s", exc)

    def capture_image(self):
        """PIL Image области окна — основа screen_grab (этап 4)."""
        return self._obj.capture_as_image()


class PywinautoBackend:
    """Бэкенд автоматизации через pywinauto (backend «uia», Windows)."""

    def __init__(self):
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise VchControlError(
                "pywinauto не установлена — автоматизация окна доступна "
                "только под Windows (см. requirements.txt)") from exc
        self._desktop = Desktop(backend="uia")

    def window_titles(self) -> List[str]:
        try:
            return [w.window_text() or "" for w in self._desktop.windows()]
        except Exception:
            return []

    def find_window(self, title_pattern: str) -> Optional[_PywinautoWindow]:
        rx = re.compile(title_pattern, re.IGNORECASE)
        for window in self._desktop.windows():
            if rx.search(window.window_text() or ""):
                return _PywinautoWindow(window)
        return None


# --- Контроллер окна (задачи 1–5, этап 3) -----------------------------------

_STATE_RE = re.compile(
    r"Измерени\w*\s*[:：]?\s*(запущено|остановлено)\s*(\d+)?", re.IGNORECASE)


class MeasurementState:
    """Состояние измерения по тексту окна ПО VCH325 (задача 3).

    running=True/False — «Измерение: запущено N с» / «остановлено N с»;
    running=None — текст состояния в окне не найден.
    """

    def __init__(self, running: Optional[bool], elapsed_s: Optional[int],
                 raw_text: str):
        self.running = running
        self.elapsed_s = elapsed_s
        self.raw_text = raw_text

    def as_dict(self) -> Dict[str, object]:
        return {"running": self.running, "elapsed_s": self.elapsed_s,
                "raw_text": self.raw_text}


class VchControl:
    """Сериализованные операции с окном ПО VCH325 (раздел 4.4 плана).

    Все обращения к окну идут через self._lock — клики из веб-интерфейса,
    планировщика (этап 6) и захват скринов (этап 4) не пересекаются.
    Бэкенд подменяется в тестах; в работе — PywinautoBackend.
    """

    def __init__(self, settings: Dict[str, str], backend=None):
        self._settings = dict(settings)
        self._title = settings.get("vch_window_title",
                                   "Программа компаратора-анализатора фазового")
        self._btn_start = settings.get("vch_btn_start", "Старт")
        self._btn_stop = settings.get("vch_btn_stop", "Остановить")
        self._pause_s = config_loader.get_int(settings, "vch_click_pause_ms",
                                             300) / 1000.0
        self._lock = threading.RLock()
        self._backend = backend if backend is not None else PywinautoBackend()
        if sys.platform == "win32":
            self._ensure_dpi_awareness()

    # -- Диагностика и поиск окна (задача 1) --------------------------------

    @staticmethod
    def _ensure_dpi_awareness() -> None:
        """Высокий DPI Windows не искажает координаты кликов (задача 4).

        PER_MONITOR_DPI_AWARE — если не сработает, тишина: поведение
        по умолчанию сохраняется, клики по подписям всё равно идут через
        элементы управления, а не через экранные координаты.
        """
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

    def window_titles(self) -> List[str]:
        return self._backend.window_titles()

    def find_window(self):
        """Окно ПО VCH325 по части заголовка из settings.cfg (задача 1).

        Возвращает объект окна или бросает VchWindowNotFoundError с
        подсказкой: список видимых окон и имя ключа настройки.
        """
        window = self._backend.find_window(self._title)
        if window is None:
            titles = [t for t in self.window_titles()[:10] if t.strip()]
            hint = "; ".join(titles) if titles else "видимые окна отсутствуют"
            raise VchWindowNotFoundError(
                f"Окно программы VCH325 не найдено по заголовку "
                f"'{self._title}'. Запустите ПО VCH325 или поправьте ключ "
                f"vch_window_title в settings.cfg. Видимые окна: {hint}")
        return window

    # -- Клик по кнопкам (задача 2; состояния окна — задача 4) ---------------

    def _click_button(self, label: str, key_hint: str) -> None:
        """Клик по подписи (не по координатам) с паузой vch_click_pause_ms.

        Состояния окна (задача 4): свёрнутое — восстанавливается,
        перекрытое — переводится на передний план (set_focus), занятое —
        до трёх попыток с паузами. Высокий DPI обрабатывается отдельным
        режимом процесса (см. _ensure_dpi_awareness).
        """
        with self._lock:
            window = self.find_window()
            if window.is_minimized():
                window.restore()                 # свёрнуто — задача 4
            window.set_focus()                   # перекрыто — задача 4
            button = window.button(label)
            if button is None:
                raise VchButtonNotFoundError(
                    f"Кнопка '{label}' не найдена в окне ПО VCH325. "
                    f"Проверьте ключ {key_hint} в settings.cfg "
                    f"(текущее значение: '{label}').")
            for attempt in (1, 2, 3):            # окно может быть занято
                try:
                    button.click()
                    break
                except Exception as exc:
                    if attempt == 3:
                        raise VchControlError(
                            f"окно ПО VCH325 занято, клик '{label}' не "
                            f"удался после трёх попыток: {exc}") from exc
                    time.sleep(0.5)
            if self._pause_s > 0:
                time.sleep(self._pause_s)      # vch_click_pause_ms из настроек

    def click_start(self) -> None:
        """Нажимает «Старт» (vch_btn_start) — запуск измерения."""
        self._click_button(self._btn_start, "vch_btn_start")

    def click_stop(self) -> None:
        """Нажимает «Остановить» (vch_btn_stop) — остановка измерения."""
        self._click_button(self._btn_stop, "vch_btn_stop")

    # -- Чтение состояния (задача 3) ----------------------------------------

    def read_state(self) -> MeasurementState:
        """Читает состояние измерения из текста окна (задача 3).

        «Измерение: запущено N с» → running=True; «Измерение: остановлено
        N с» → running=False. Текст состояния не найден — running=None
        (диагностика для оператора, не ошибка).
        """
        with self._lock:
            window = self.find_window()
            for text in window.texts():
                match = _STATE_RE.search(text)
                if match:
                    running = match.group(1).lower() == "запущено"
                    elapsed = int(match.group(2)) if match.group(2) else None
                    return MeasurementState(running, elapsed, text.strip())
            return MeasurementState(
                None, None,
                "текст состояния «Измерение: …» в окне ПО VCH325 не найден")

    # -- Захват изображения окна (задача 5; screen_grab — этап 4) ------------

    def capture_window_png(self, out_path) -> str:
        """Сохраняет снимок окна ПО VCH325 в PNG; возвращает путь (задача 5).

        Снимок берётся системными средствами pywinauto
        (capture_as_image) — окно не обязано быть на переднем плане.
        Каталог создаётся при необходимости. Используется screen_grab
        на этапе 4 (таймер screenshot_interval_s) и кнопкой «снять скрин
        сейчас» (этап 8).
        """
        from pathlib import Path
        with self._lock:
            window = self.find_window()
            image = window.capture_image()
            out = Path(out_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            image.save(out)
            logger.info("Скрин окна ПО VCH325: %s", out)
            return str(out)
