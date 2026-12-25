# -*- coding: utf-8 -*-
"""Автоматизация окна штатной программы VCH325 через pywinauto (Этап 3).

Задачи этапа 3 (таблица 17 плана):
1) поиск окна по части заголовка из settings.cfg + диагностика «окно не найдено»;
2) клик по кнопкам «Старт»/«Остановить» по подписи (не по координатам),
   пауза vch_click_pause_ms;
3) чтение состояния «Измерение: запущено N с» / «остановлено»;
4) обработка состояний: окно свёрнуто/перекрыто/занято, высокое DPI
   (клики по элементам, не по координатам);
5) захват изображения окна (основа screen_grab Этапа 4);
6) протокол ручных испытаний — docs/protocol_stage3.md.

pywinauto импортируется отложенно (только Windows): автотесты работают
на любой платформе через подстановку backend-объекта (mock).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol

logger = logging.getLogger("vch325.vch_control")

# Регулярка состояния: «Измерение: запущено N с» / «Измерение: остановлено 0 с»
STATE_RE = re.compile(r"Измерение[:\s]+(запущено|остановлено)\s+(\d+)\s*с", re.IGNORECASE)


@dataclass
class WindowState:
    """Состояние, прочитанное из окна ПО VCH325."""

    running: Optional[bool] = None      # None — не удалось прочитать
    seconds: Optional[int] = None        # длительность «запущено N с»
    raw: str = ""                        # исходный текст
    found: bool = False                  # окно найдено
    error: str = ""                      # диагностика для оператора


class VchBackend(Protocol):
    """Интерфейс слоя pywinauto — мок в тестах, pywinauto на Windows.

    Методы: find_window(title_part) -> handle, texts(handle) -> [str],
    click_button(handle, label) -> bool, capture_window(handle, path) -> bool,
    restore_window(handle) -> None.
    """

    def find_window(self, title_part: str) -> Optional[Any]: ...
    def texts(self, handle: Any) -> list[str]: ...
    def click_button(self, handle: Any, label: str) -> bool: ...
    def capture_window(self, handle: Any, path: str) -> bool: ...
    def restore_window(self, handle: Any) -> None: ...


class PywinautoBackend:
    """Реальный backend на pywinauto (только Windows)."""

    def __init__(self, backend: str = "uia") -> None:
        import pywinauto  # отложенный импорт: вне Windows не нужен
        self.pywinauto = pywinauto
        self.backend = backend

    def find_window(self, title_part: str) -> Optional[Any]:
        """Найти окно по части заголовка (обрезанный заголовок на скриншотах)."""
        try:
            desktop = self.pywinauto.Desktop(backend=self.backend)
            for window in desktop.windows():
                if title_part.lower() in window.window_text().lower():
                    return window
        except Exception as exc:  # диагностика вместо падения
            logger.error("pywinauto: ошибка перебора окон: %s", exc)
        return None

    def texts(self, handle: Any) -> list[str]:
        """Все тексты окна: состояние измерения и подписи элементов."""
        try:
            handle.restore()  # свёрнутое окно разворачивается перед чтением
        except Exception:
            pass  # окно уже развёрнуто или не сворачивалось
        out: list[str] = []
        try:
            for ctrl in handle.descendants():
                text = ctrl.window_text()
                if text:
                    out.append(text)
        except Exception as exc:
            logger.warning("pywinauto: чтение текстов окна: %s", exc)
        return out

    def click_button(self, handle: Any, label: str) -> bool:
        """Клик по кнопке по подписи — устойчиво к высокому DPI (не по координатам)."""
        try:
            for ctrl in handle.descendants(control_type="Button"):
                if ctrl.window_text().strip() == label:
                    # invoke вместо click: не зависит от перекрытия окна
                    try:
                        ctrl.invoke()
                    except Exception:
                        ctrl.click_input()
                    return True
        except Exception as exc:
            logger.error("pywinauto: клик «%s»: %s", label, exc)
        return False

    def capture_window(self, handle: Any, path: str) -> bool:
        """Захват изображения окна (основа screen_grab Этапа 4)."""
        try:
            handle.set_focus()
            time.sleep(0.2)
            handle.capture_as_image().save(path)
            return True
        except Exception as exc:
            logger.error("pywinauto: захват окна: %s", exc)
            return False

    def restore_window(self, handle: Any) -> None:
        try:
            if handle.is_minimized():
                handle.restore()
        except Exception:
            pass


class VchControl:
    """Управление окном ПО VCH325: подписи и тайминги из settings.cfg."""

    def __init__(self, config: dict, backend: Optional[VchBackend] = None) -> None:
        self.title_part: str = config.get("vch_window_title", "Программа компаратора-анализатора фазового")
        self.btn_start: str = config.get("vch_btn_start", "Старт")
        self.btn_stop: str = config.get("vch_btn_stop", "Остановить")
        self.pause_ms: int = int(config.get("vch_click_pause_ms", "300"))
        self.backend = backend  # None => PywinautoBackend лениво при первом действии

    def _real_backend(self) -> Optional[VchBackend]:
        if self.backend is None:
            try:
                self.backend = PywinautoBackend()
            except Exception as exc:
                logger.error("pywinauto недоступен (не Windows?): %s", exc)
                return None
        return self.backend

    # --- публичные операции (каждая возвращает диагностику, а не исключение) ---

    def find_window(self):
        """Найти окно ПО; диагностика при отсутствии — с подсказкой оператору."""
        backend = self.backend or self._real_backend()
        if backend is None:
            return None, "pywinauto недоступен — автоматизация работает только под Windows"
        handle = backend.find_window(self.title_part)
        if handle is None:
            logger.warning("Окно ПО VCH325 не найдено (заголовок: «%s»)", self.title_part)
            return None, (
                "Окно программы VCH325 не найдено. Проверьте, что штатная программа "
                "запущена, и что заголовок содержит «%s» (vch_window_title в settings.cfg)."
                % self.title_part
            )
        return handle, ""

    def click_start(self) -> WindowState:
        return self._click(self.btn_start)

    def click_stop(self) -> WindowState:
        return self._click(self.btn_stop)

    def _click(self, label: str) -> WindowState:
        """Клик по кнопке с подписью label + пауза + чтение состояния после."""
        handle, error = self.find_window()
        if handle is None:
            return WindowState(found=False, error=error)
        backend = self.backend
        ok = backend.click_button(handle, label) if backend else False
        if not ok:
            msg = f"Кнопка «{label}» не найдена в окне ПО VCH325 (проверьте vch_btn_* в settings.cfg)"
            logger.error(msg)
            return WindowState(found=True, error=msg)
        time.sleep(self.pause_ms / 1000.0)  # пауза vch_click_pause_ms после клика
        return self.read_state()

    def read_state(self) -> WindowState:
        """Прочитать состояние «Измерение: запущено N с» / «остановлено»."""
        handle, error = self.find_window()
        if handle is None:
            return WindowState(found=False, error=error)
        backend = self.backend
        if backend is not None:
            backend.restore_window(handle)  # свёрнутое окно разворачивается
        texts = backend.texts(handle) if backend else []
        for text in texts:
            match = STATE_RE.search(text)
            if match:
                running = match.group(1).lower() == "запущено"
                return WindowState(running=running, seconds=int(match.group(2)),
                                   raw=text, found=True)
        # строка состояния не найдена — сообщаем без падения
        logger.warning("Строка состояния не найдена среди %d текстов окна", len(texts))
        return WindowState(found=True, raw="; ".join(texts[:5]))

    def capture(self, path: str) -> tuple[bool, str]:
        """Захватить изображение окна в PNG (для screen_grab Этапа 4)."""
        handle, error = self.find_window()
        if handle is None:
            return False, error or "окно не найдено"
        backend = self.backend
        if backend is None:
            return False, "backend недоступен"
        ok = backend.capture_window(handle, path)
        return ok, "" if ok else "захват окна не удался (см. журнал)"
