"""Тесты собственных графиков — этап 9 (таблица 23).

Графики строятся по эталонным файлам (fixture_files): PNG не пустой,
сигнатура настоящая, кэш возвращает те же байты без перестроения
(задача 5), заголовки и подписи на русском (задача 4).
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fixture_files                                     # noqa: E402
import parsers                                            # noqa: E402
import plots                                              # noqa: E402


@pytest.fixture(scope="module")
def spec_path():
    tmp = tempfile.mkdtemp()
    return fixture_files.make_spectrum_csv(
        os.path.join(tmp, "25_12_26.csv"))


def _valid_png(data: bytes) -> bool:
    return data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 5000


# --- Задача 1: спектр -----------------------------------------------------------

def test_spectrum_png(spec_path):
    """Спектр: три кривые + порог шума, лог-оси — корректный PNG."""
    spectrum = parsers.parse_spectrum_csv(spec_path)
    png = plots.plot_spectrum(spectrum)
    assert _valid_png(png)
    # сохранение в файл (экспорт)
    out = tempfile.mkdtemp() + "/spectrum.png"
    plots.plot_spectrum(spectrum, out_path=out)
    assert Path(out).read_bytes() == png


# --- Задача 2: СКДО и кросс-СКДО --------------------------------------------------

def test_skdo_png_with_channels():
    ch0 = [1e-3 * ((i % 7) - 3) + 1e-6 * i for i in range(4_000)]
    ch1 = [1e-3 * ((i % 5) - 2) for i in range(4_000)]
    png = plots.plot_skdo(ch0, ch1)
    assert _valid_png(png)


def test_skdo_png_single_channel():
    ch0 = [1e-3 * ((i % 7) - 3) for i in range(500)]
    assert _valid_png(plots.plot_skdo(ch0))


def test_skdo_png_empty_inputs():
    """Пустые каналы: график всё равно рендерится (без данных)."""
    assert _valid_png(plots.plot_skdo([], []))


# --- Задача 3: отсчёты ------------------------------------------------------------

def test_readouts_png():
    ch0 = [1e-3 * ((i % 7) - 3) for i in range(300)]
    ch1 = [1e-3 * ((i % 5) - 2) for i in range(300)]
    assert _valid_png(plots.plot_readouts(ch0, ch1))


# --- Задача 4: единый вид ----------------------------------------------------------

def test_style_constants():
    """Стилистические константы: цвета, подписи на русском."""
    assert plots.CURVE_LABELS == {"REF1-DUT": "ОС1-ИС",
                                  "REF2-DUT": "ОС2-ИС", "DUT": "ИС"}
    assert "Порог шума" in plots.NOISE_FLOOR_LABEL
    assert plots.FIG_SIZE == (10.0, 6.0) and plots.DPI == 120


# --- Задача 5: кэш PNG --------------------------------------------------------------

def test_cache_hit_same_bytes(spec_path):
    """Повторное построение — те же байты из кэша (не перестраивает)."""
    spectrum = parsers.parse_spectrum_csv(spec_path)
    first = plots.plot_spectrum(spectrum)
    second = plots.plot_spectrum(spectrum)
    assert first is second                    # объект из кэша
    assert plots.cache_size() >= 1


def test_cache_size_bounded():
    """Кэш не растёт бесконечно: максимум _cache_max фигур."""
    for i in range(plots._cache_max + 5):
        ch = [float(i)] * 50
        plots.plot_skdo(ch)                    # разные ключи по длине
    assert plots.cache_size() <= plots._cache_max


# --- plot_from_file ----------------------------------------------------------------

def test_plot_from_file_csv(spec_path):
    png = plots.plot_from_file(str(spec_path))
    assert _valid_png(png)


def test_plot_from_file_channel(tmp_path):
    ch0 = tmp_path / "251226ch0.txt"
    fixture_files.make_channel_txt(
        ch0, first=-22.0, sixth=-100.0, last=-150.0, seed=11)
    assert _valid_png(plots.plot_from_file(str(ch0)))


def test_plot_from_file_unknown_format():
    with pytest.raises(ValueError):
        plots.plot_from_file("/tmp/nothing.dat")
