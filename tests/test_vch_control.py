# -*- coding: utf-8 -*-
"""Тесты vch_control на мок-backend (Этап 3, задачи 1–5).

pywinauto на стенде нет: все сценарии проверяются через мок-объект,
реализующий протокол VchBackend. Реальные испытания на машине с ПО VCH325 —
docs/protocol_stage3.md (задача 6 этапа).
"""

import pytest

from vch_control import VchControl, WindowState

CONFIG = {
    "vch_window_title": "Программа компаратора-анализатора фазового",
    "vch_btn_start": "Старт",
    "vch_btn_stop": "Остановить",
    "vch_click_pause_ms": "0",  # мгновенно в тестах
}


class MockBackend:
    """Мок pywinauto: окно с кнопками и строкой состояния."""

    def __init__(self, *, running: bool = False, seconds: int = 42,
                 has_window: bool = True, buttons: tuple = ("Старт", "Остановить")):
        self.has_window = has_window
        self.running = running
        self.seconds = seconds
        self.available_buttons = list(buttons)
        self.clicks: list[str] = []
        self.captured: list[str] = []
        self.restored = 0

    def find_window(self, title_part: str):
        self.last_title_part = title_part
        return object() if self.has_window else None

    def texts(self, handle) -> list[str]:
        word = "запущено" if self.running else "остановлено"
        return [
            "Программа компаратора-анализатора фазового",
            "Измерение: %s %d с" % (word, self.seconds),
            "Режим: 3 входа",
        ]

    def click_button(self, handle, label: str) -> bool:
        if label not in self.available_buttons:
            return False
        self.clicks.append(label)
        # после клика «Старт» измерение идёт; после «Остановить» — остановлено
        if label == "Старт":
            self.running = True
        elif label == "Остановить":
            self.running = False
        return True

    def capture_window(self, handle, path: str) -> bool:
        self.captured.append(path)
        return True

    def restore_window(self, handle) -> None:
        self.restored += 1


def test_window_found_reads_state():
    mock = MockBackend(running=True, seconds=100)
    ctl = VchControl(CONFIG, backend=mock)
    state = ctl.read_state()
    assert state.found
    assert state.running is True
    assert state.seconds == 100
    assert state.raw.startswith("Измерение:")


def test_window_not_found_diagnostics():
    mock = MockBackend(has_window=False)
    ctl = VchControl(CONFIG, backend=mock)
    state = ctl.read_state()
    assert not state.found
    assert "Окно программы VCH325 не найдено" in state.error
    assert "vch_window_title" in state.error  # подсказка оператору


def test_click_start_by_label_not_coordinates():
    mock = MockBackend(running=False)
    ctl = VchControl(CONFIG, backend=mock)
    state = ctl.click_start()
    assert mock.clicks == ["Старт"]
    assert state.found and state.running is True  # состояние после клика


def test_click_stop():
    mock = MockBackend(running=True, seconds=7)
    ctl = VchControl(CONFIG, backend=mock)
    state = ctl.click_stop()
    assert mock.clicks == ["Остановить"]
    assert state.running is False


def test_click_button_missing_diagnostic():
    mock = MockBackend(buttons=("Остановить",))  # «Старт» отсутствует
    ctl = VchControl(CONFIG, backend=mock)
    state = ctl.click_start()
    assert state.found
    assert "Старт" in state.error and "vch_btn_" in state.error


def test_state_not_readable_does_not_crash():
    class NoStateTexts(MockBackend):
        def texts(self, handle):
            return ["Программа компаратора-анализатора", "Режим: 3 входа"]

    ctl = VchControl(CONFIG, backend=NoStateTexts())
    state = ctl.read_state()
    assert state.found
    assert state.running is None  # не прочитано, но без падения


def test_capture_window_called_with_path():
    mock = MockBackend()
    ctl = VchControl(CONFIG, backend=mock)
    ok, err = ctl.capture("/tmp/shot.png")
    assert ok and err == ""
    assert mock.captured == ["/tmp/shot.png"]


def test_capture_without_window_fails_cleanly():
    mock = MockBackend(has_window=False)
    ctl = VchControl(CONFIG, backend=mock)
    ok, err = ctl.capture("/tmp/shot.png")
    assert not ok
    assert "не найдено" in err


def test_minimized_window_restored_before_reading():
    """Свёрнутое окно разворачивается перед чтением состояния (задача 4)."""
    mock = MockBackend()
    ctl = VchControl(CONFIG, backend=mock)
    ctl.read_state()
    assert mock.restored >= 1


def test_click_pause_respected():
    """Пауза vch_click_pause_ms выдерживается после клика (задача 2)."""
    import time
    cfg = dict(CONFIG, vch_click_pause_ms="250")
    mock = MockBackend()
    ctl = VchControl(cfg, backend=mock)
    t0 = time.perf_counter()
    ctl.click_start()
    elapsed = time.perf_counter() - t0
    assert elapsed >= 0.2, f"пауза после клика не выдержана ({elapsed:.3f} с)"
