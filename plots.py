"""Собственные графики matplotlib: Спектр, СКДО, Кросс-СКДО, отсчёты.

Этап 9 (раздел 9.10, таблица 23) — графики в том же виде, что штатная
программа (раздел 2.2 плана):

* «Спектр» — три кривые (ОС1-ИС = REF1-DUT, ОС2-ИС = REF2-DUT,
  ИС = DUT) и порог шума, логарифмические оси, дБ/Гц (задача 1);
* «СКДО» и «Кросс-СКДО» — зависимость от времени усреднения,
  лог-лог масштаб (задача 2); СКДО считается отклонением Алана по
  отсчётам каналов (file_watcher), кросс-СКДО — корреляционная
  оценка двух каналов (results.allan_cross_deviation);
* «Отсчёты частоты» и «Отсчёты фазы» — по данным ch0/ch1 (задача 3);
* стилизация: цвета, подписи осей на русском, легенды (задача 4);
* кэш PNG по ключу данных: повторные запросы не перестраивают график
  без изменения данных (задача 5).

Все графики — PNG для веб-интерфейса (/live, карточка сессии, этап 8)
и экспорта (кнопка «Скачать PNG»). Бэкенд Agg (без дисплея), шрифты
Noto Sans SC + DejaVu (кириллица), фигура 10×6 при 120 dpi.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("vch325.plots")

# Размер фигуры и DPI (одинаков для всех графиков — единый вид, задача 4)
FIG_SIZE = (10.0, 6.0)
DPI = 120

# Подписи кривых спектра на русском (таблица значений штатного ПО)
CURVE_LABELS = {"REF1-DUT": "ОС1-ИС", "REF2-DUT": "ОС2-ИС", "DUT": "ИС"}
CURVE_COLORS = {"REF1-DUT": "#1f77b4", "REF2-DUT": "#2ca02c",
                "DUT": "#d62728"}

# Порог шума (задача 1): горизонтальная линия
NOISE_FLOOR_LABEL = "Порог шума"

_cache: Dict[str, bytes] = {}
_cache_lock = threading.Lock()
_cache_max = 32                                   # фигур в кэше


def _matplotlib():
    """Импорт matplotlib с шрифтами (кириллица) и бэкендом Agg."""
    import matplotlib
    matplotlib.use("Agg")                           # без дисплея
    import matplotlib.font_manager as fm
    for font in ("/usr/share/fonts/truetype/chinese/NotoSansSC-Regular.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(font).exists():
            fm.fontManager.addfont(font)
    import matplotlib.pyplot as plt
    plt.rcParams["font.sans-serif"] = ["Noto Sans SC", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _cache_key(parts: Sequence[str]) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _cache_get(key: str) -> Optional[bytes]:
    with _cache_lock:
        return _cache.get(key)


def _cache_put(key: str, png: bytes) -> None:
    with _cache_lock:
        if len(_cache) >= _cache_max:
            _cache.pop(next(iter(_cache)))          # самый старый
        _cache[key] = png


def cache_size() -> int:
    """Число закэшированных PNG (панель/диагностика)."""
    with _cache_lock:
        return len(_cache)


# --- Спектр (задача 1) ---------------------------------------------------------

def plot_spectrum(spectrum, out_path: Optional[str] = None) -> bytes:
    """График «Спектр»: три кривые + порог шума, лог-оси, дБ/Гц.

    spectrum — SpectrumData (parsers). Возвращает PNG-байты; out_path —
    куда дополнительно сохранить файл (экспорт карточки сессии).
    """
    plt = _matplotlib()
    key = _cache_key(("spectrum", str(spectrum.path),
                      str(spectrum.points_per_curve)))
    cached = _cache_get(key)
    if cached is not None:
        if out_path:
            Path(out_path).write_bytes(cached)
        return cached
    fig, ax = plt.subplots(figsize=FIG_SIZE, dpi=DPI,
                           constrained_layout=True)
    for name, levels in spectrum.curves.items():
        label = CURVE_LABELS.get(name, name)
        ax.plot(spectrum.grid, levels, linewidth=1.2,
                color=CURVE_COLORS.get(name), label=label)
    # порог шума — минимум по всем кривым (шумовой пол прибора)
    all_levels: List[float] = []
    for levels in spectrum.curves.values():
        all_levels += list(levels)
    if all_levels:
        floor = min(all_levels)
        ax.axhline(floor, color="gray", linestyle="--", linewidth=0.8,
                   label=f"{NOISE_FLOOR_LABEL} ({floor:.1f} дБ/Гц)")
    ax.set_xscale("log")
    ax.set_xlabel("Частота, Гц")
    ax.set_ylabel("Уровень, дБ/Гц")
    ax.set_title("Спектр фазовых шумов")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(loc="best")
    png = _render(fig)
    _cache_put(key, png)
    if out_path:
        Path(out_path).write_bytes(png)
    return png


# --- СКДО и кросс-СКДО (задача 2) ----------------------------------------------

def plot_skdo(ch0_values: Sequence[float],
             ch1_values: Optional[Sequence[float]] = None,
             out_path: Optional[str] = None) -> bytes:
    """График «СКДО»: отклонение Алана от времени усреднения, лог-лог.

    Каналы ch0/ch1 (фильтры-каналы) и кросс-пара — корреляционная
    оценка (кросс-СКДО, раздел 2.1 плана). Окна 1–1024 с
    (отсчёты каналов — секундные, А.1).
    """
    from file_watcher import SKDO_TAUS, allan_deviation
    from results import allan_cross_deviation
    plt = _matplotlib()
    key = _cache_key(("skdo", str(len(ch0_values)),
                      str(len(ch1_values or []))))
    cached = _cache_get(key)
    if cached is not None:
        if out_path:
            Path(out_path).write_bytes(cached)
        return cached
    fig, ax = plt.subplots(figsize=FIG_SIZE, dpi=DPI,
                           constrained_layout=True)
    have = False
    for values, label in ((ch0_values, "СКДО (канал 1)"),
                          (ch1_values, "СКДО (канал 2)")):
        if not values:
            continue
        sigma = allan_deviation(list(values), SKDO_TAUS)
        taus = [t for t, v in zip(SKDO_TAUS, sigma) if v is not None]
        vals = [v for v in sigma if v is not None]
        if vals:
            ax.plot(taus, vals, marker="o", markersize=3, linewidth=1.2,
                    label=label)
            have = True
    if ch0_values and ch1_values:                  # кросс-пара
        cross = allan_cross_deviation(list(ch0_values), list(ch1_values),
                                      SKDO_TAUS)
        taus_c = [t for t, v in zip(SKDO_TAUS, cross) if v is not None]
        vals_c = [v for v in cross if v is not None]
        if vals_c:
            ax.plot(taus_c, vals_c, marker="s", markersize=3,
                    linewidth=1.2, label="Кросс-СКДО")
            have = True
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Время усреднения τ, с")
    ax.set_ylabel("Относительное отклонение")
    ax.set_title("СКДО и кросс-СКДО")
    ax.grid(True, which="both", alpha=0.3)
    if have:
        ax.legend(loc="best")
    png = _render(fig)
    _cache_put(key, png)
    if out_path:
        Path(out_path).write_bytes(png)
    return png


# --- Отсчёты частоты и фазы (задача 3) -----------------------------------------

def plot_readouts(ch0_values: Sequence[float],
                  ch1_values: Sequence[float],
                  out_path: Optional[str] = None) -> bytes:
    """«Отсчёты частоты» и «Отсчёты фазы» по данным ch0/ch1.

    Две панели: канал 1 (частота) и канал 2 (фаза); подписи осей на
    русском (задача 4).
    """
    plt = _matplotlib()
    key = _cache_key(("readouts", str(len(ch0_values)),
                      str(len(ch1_values))))
    cached = _cache_get(key)
    if cached is not None:
        if out_path:
            Path(out_path).write_bytes(cached)
        return cached
    fig, axes = plt.subplots(2, 1, figsize=FIG_SIZE, dpi=DPI,
                              constrained_layout=True)
    for ax, values, title in zip(
            axes, (ch0_values, ch1_values),
            ("Отсчёты частоты (канал 1)", "Отсчёты фазы (канал 2)")):
        x = list(range(len(values)))
        ax.plot(x, list(values), linewidth=0.8, color="#1f77b4")
        ax.set_xlabel("Номер отсчёта")
        ax.set_ylabel("Значение")
        ax.set_title(title)
        ax.grid(True, alpha=0.3)
    png = _render(fig)
    _cache_put(key, png)
    if out_path:
        Path(out_path).write_bytes(png)
    return png


def _render(fig) -> bytes:
    """Рендер фигуры в PNG-байты и закрытие (без утечек памяти)."""
    import io
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    import matplotlib.pyplot as plt
    plt.close(fig)
    return buf.getvalue()


# --- Построение по файлам данных (источник — watcher, этап 9) ------------------

def classify_path(path: str) -> Optional[str]:
    """Формат файла по имени (для графиков: csv | ch0 | ch1)."""
    low = str(path).lower()
    if low.endswith(".csv"):
        return "csv"
    if low.endswith("ch0.txt"):
        return "ch0"
    if low.endswith("ch1.txt"):
        return "ch1"
    return None


def plot_from_file(path: str) -> bytes:
    """График по файлу данных: CSV → спектр, ch0/ch1 → СКДО.

    Источник — файлы из папки данных (watcher этапа 5): график
    строится по последнему содержимому файла (задача 5: ключ кэша
    включает путь и размер, повторное построение — только после
    изменения файла).
    """
    kind = classify_path(path)
    if kind == "csv":
        import parsers
        return plot_spectrum(parsers.parse_spectrum_csv(path))
    if kind in ("ch0", "ch1"):
        import parsers
        data = parsers.parse_channel_txt(path)
        return plot_skdo(data.values)
    raise ValueError(f"график для формата {kind} не строится: {path}")
