"""Тесты управления окном ПО VCH325 — этап 3 (раздел 9.4).

Без Windows и прибора: реальный бэкенд подменяется подставным, проверяется
логика — поиск окна, диагностика, клики по подписи, чтение состояния,
обработка свёрнутого/занятого окна, захват изображения, сериализация.
"""
import threading
import time

import pytest

import config_loader
import vch_control


class FakeButton:
    """Кнопка с журналами: клики, «занятость», параллельность."""

    def __init__(self, label, log=None, busy_times=0, delay=0.0):
        self.label = label
        self.log = log if log is not None else []
        self.busy_times = busy_times
        self.delay = delay
        self.clicks = 0
        self.active = 0
        self.max_active = 0

    def click(self):
        with threading.Lock():
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.busy_times > 0:
                self.busy_times -= 1
                raise vch_control.VchControlError("окно занято")
            self.clicks += 1
            self.log.append(("click", self.label))
        finally:
            with threading.Lock():
                self.active -= 1


class FakeWindow:
    def __init__(self, title, buttons=None, texts=None, minimized=False):
        self.title = title
        self.buttons = dict(buttons or {})
        self.texts_list = list(texts or [])
        self.minimized = minimized
        self.log = []
        self.captured = 0
        for button in self.buttons.values():
            button.log = self.log

    def window_text(self):
        return self.title

    def texts(self):
        return [self.title] + self.texts_list

    def button(self, label):
        return self.buttons.get(label)

    def is_minimized(self):
        return self.minimized

    def restore(self):
        self.log.append(("restore", None))
        self.minimized = False

    def set_focus(self):
        self.log.append(("set_focus", None))

    def capture_image(self):
        from PIL import Image
        self.captured += 1
        return Image.new("RGB", (16, 12), "white")


class FakeBackend:
    def __init__(self, windows):
        self.windows = windows
        self.find_calls = 0

    def window_titles(self):
        return [w.title for w in self.windows]

    def find_window(self, title_pattern):
        import re
        rx = re.compile(title_pattern, re.IGNORECASE)
        self.find_calls += 1
        for w in self.windows:
            if rx.search(w.title):
                return w
        return None


def make_control(backend, **overrides):
    settings = dict(config_loader.DEFAULTS)
    settings.update(overrides)
    return vch_control.VchControl(settings, backend=backend)


VCH_TITLE = "Программа компаратора-анализатора фазового VCH-325"
OTHER_TITLE = "Блокнот — readme.txt"


# --- Задача 1: поиск окна и диагностика --------------------------------------

def test_find_window_by_partial_title():
    window = FakeWindow(VCH_TITLE)
    control = make_control(FakeBackend([FakeWindow(OTHER_TITLE), window]))
    assert control.find_window() is window


def test_window_not_found_message_helps_operator():
    backend = FakeBackend([FakeWindow(OTHER_TITLE)])
    control = make_control(backend)
    with pytest.raises(vch_control.VchWindowNotFoundError) as excinfo:
        control.find_window()
    text = str(excinfo.value)
    assert "vch_window_title" in text          # какой ключ править
    assert "Программа компаратора-анализатора" in text   # текущее значение
    assert "Блокнот" in text                  # список видимых окон


def test_window_not_found_no_windows_hint():
    control = make_control(FakeBackend([]))
    with pytest.raises(vch_control.VchWindowNotFoundError) as excinfo:
        control.find_window()
    assert "видимые окна отсутствуют" in str(excinfo.value)


def test_custom_title_from_settings():
    control = make_control(
        FakeBackend([FakeWindow("Custom App 1.2")]),
        vch_window_title="Custom App")
    control.find_window()                      # не бросает


# --- Задача 2: клики по подписи с паузой -------------------------------------

def test_click_start_and_stop_by_label():
    window = FakeWindow(VCH_TITLE, buttons={
        "Старт": FakeButton("Старт"),
        "Остановить": FakeButton("Остановить"),
        "Настройки": FakeButton("Настройки"),
    })
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    control.click_start()
    control.click_stop()
    assert ("click", "Старт") in window.log
    assert ("click", "Остановить") in window.log
    assert ("click", "Настройки") not in window.log   # чужие кнопки не трогаем


def test_click_pause_applied():
    """vch_click_pause_ms выдерживается после клика (по умолчанию 300 мс)."""
    window = FakeWindow(VCH_TITLE, buttons={"Старт": FakeButton("Старт")})
    control = make_control(FakeBackend([window]), vch_click_pause_ms=120)
    started = time.perf_counter()
    control.click_start()
    assert time.perf_counter() - started >= 0.11


def test_missing_button_message_names_key():
    window = FakeWindow(VCH_TITLE, buttons={"Старт": FakeButton("Старт")})
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    with pytest.raises(vch_control.VchButtonNotFoundError) as excinfo:
        control.click_stop()
    text = str(excinfo.value)
    assert "Остановить" in text
    assert "vch_btn_stop" in text


def test_clicks_serialized_single_window_actor():
    """Раздел 4.4: параллельные клики не пересекаются (одновременность ≤ 1)."""
    start = FakeButton("Старт", delay=0.05)
    window = FakeWindow(VCH_TITLE, buttons={"Старт": start})
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    threads = [threading.Thread(target=control.click_start) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert start.clicks == 6
    assert start.max_active == 1               # клики строго по одному


# --- Задача 3: чтение состояния ----------------------------------------------

def test_read_state_running_and_stopped():
    window = FakeWindow(VCH_TITLE, texts=[
        "Режим: 3 входа",
        "Измерение: запущено 42 с",
        "ИС (10МГц)",
    ])
    control = make_control(FakeBackend([window]))
    state = control.read_state()
    assert state.running is True
    assert state.elapsed_s == 42

    window.texts_list = ["Измерение: остановлено 0 с"]
    state = control.read_state()
    assert state.running is False
    assert state.elapsed_s == 0


def test_read_state_without_elapsed_number():
    window = FakeWindow(VCH_TITLE, texts=["Измерение: остановлено"])
    control = make_control(FakeBackend([window]))
    state = control.read_state()
    assert state.running is False
    assert state.elapsed_s is None


def test_read_state_text_missing_is_none():
    window = FakeWindow(VCH_TITLE, texts=["Режим: 3 входа"])
    control = make_control(FakeBackend([window]))
    state = control.read_state()
    assert state.running is None
    assert "не найден" in state.raw_text


# --- Задача 4: свёрнуто, перекрыто, занято, высокий DPI ------------------------

def test_minimized_window_restored_before_click():
    """Свёрнутое окно восстанавливается до клика (задача 4)."""
    window = FakeWindow(VCH_TITLE, buttons={"Старт": FakeButton("Старт")},
                        minimized=True)
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    control.click_start()
    assert window.log[0] == ("restore", None)        # сначала восстановление
    assert ("click", "Старт") in window.log            # затем клик
    assert window.is_minimized() is False


def test_focus_set_before_click():
    """Перекрытое окно переводится на передний план (set_focus)."""
    window = FakeWindow(VCH_TITLE, buttons={"Старт": FakeButton("Старт")})
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    control.click_start()
    assert ("set_focus", None) in window.log


def test_busy_window_retried_then_succeeds():
    """Занятое окно: клик повторяется и достигает цели (задача 4)."""
    start = FakeButton("Старт", busy_times=2)         # два раза «занято»
    window = FakeWindow(VCH_TITLE, buttons={"Старт": start})
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    control.click_start()
    assert start.clicks == 1                          # третья попытка удалась


def test_permanently_busy_window_reports_error():
    start = FakeButton("Старт", busy_times=99)
    window = FakeWindow(VCH_TITLE, buttons={"Старт": start})
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    with pytest.raises(vch_control.VchControlError) as excinfo:
        control.click_start()
    assert "занято" in str(excinfo.value)
    assert start.clicks == 0


def test_dpi_awareness_call_is_safe():
    """SetProcessDpiAwareness не падает на любой платформе (тихий провал)."""
    vch_control.VchControl._ensure_dpi_awareness()    # без исключений


# --- Задача 5: захват изображения окна ----------------------------------------

def test_capture_window_png_creates_file(tmp_path):
    """Снимок окна сохраняется в PNG — основа screen_grab (этап 4)."""
    window = FakeWindow(VCH_TITLE)
    control = make_control(FakeBackend([window]))
    out = tmp_path / "sub" / "screen.png"
    result = control.capture_window_png(out)
    assert result == str(out)
    assert out.is_file()
    assert out.stat().st_size > 0                 # не пустой PNG
    assert window.captured == 1

    from PIL import Image
    with Image.open(out) as img:
        assert img.format == "PNG"
        assert img.size == (16, 12)                # содержимое снимка


def test_capture_serialized_with_clicks(tmp_path):
    """Захват и клики идут через общий замок (раздел 4.4)."""
    start = FakeButton("Старт", delay=0.03)
    window = FakeWindow(VCH_TITLE, buttons={"Старт": start})
    control = make_control(FakeBackend([window]), vch_click_pause_ms=0)
    threads = [threading.Thread(target=control.click_start) for _ in range(3)]
    threads.append(threading.Thread(
        target=control.capture_window_png, args=(tmp_path / "s.png",)))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert start.max_active == 1
    assert window.captured == 1
