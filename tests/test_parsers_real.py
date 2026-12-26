"""Эталонные испытания на подлинных файлах ПО VCH325 (слияние веток).

Подлинные файлы из материалов проекта — tests/fixtures/real/ (записаны
штатной программой VCH325 25.12.2026). Проверяются те же контрольные
значения таблицы 29, что и на синтетических эталонах
tests/fixture_files.py, плюс ключевые точки спектра на семи стандартных
частотах. Файлы в репозитории — если их убрать, тесты пропускаются
(pytest.mark.skipif), синтетические эталоны остаются основой прогона.
"""
from pathlib import Path

import pytest

import parsers

REAL_DIR = Path(__file__).resolve().parent / "fixtures" / "real"

_REAL_FILES = {
    "ch0": REAL_DIR / "251226ch0.txt",
    "ch1": REAL_DIR / "251226ch1.txt",
    "csv": REAL_DIR / "25_12_26.csv",
    "dat": REAL_DIR / "261225_01.dat",
    "inf": REAL_DIR / "261225_01.inf",
}

# Все пять файлов на месте — прогон на подлинных данных
_real_available = all(p.is_file() for p in _REAL_FILES.values())


@pytest.mark.skipif(not _real_available,
                    reason="подлинные файлы не положены в tests/fixtures/real/")
@pytest.mark.parametrize("name", ["ch0", "ch1"])
def test_real_channel_files(name):
    ch0 = parsers.parse_channel_txt(_REAL_FILES["ch0"])
    ch1 = parsers.parse_channel_txt(_REAL_FILES["ch1"])
    assert ch0.errors == [] and ch1.errors == []
    channel = {"ch0": ch0, "ch1": ch1}[name]
    expected = parsers.CONTROL_VALUES[name]
    assert channel.count == expected["count"]
    assert channel.values[0] == pytest.approx(expected["first"])
    assert channel.values[5] == pytest.approx(expected["sixth"])
    assert channel.values[-1] == pytest.approx(expected["last"])


@pytest.mark.skipif(not _real_available,
                    reason="подлинные файлы не положены в tests/fixtures/real/")
def test_real_all_five_control_values():
    """Таблица 29 целиком на подлинных файлах всех пяти форматов."""
    ch0 = parsers.parse_channel_txt(_REAL_FILES["ch0"])
    ch1 = parsers.parse_channel_txt(_REAL_FILES["ch1"])
    spec = parsers.parse_spectrum_csv(_REAL_FILES["csv"])
    dat = parsers.parse_dat(_REAL_FILES["dat"])
    inf = parsers.parse_inf(_REAL_FILES["inf"])
    assert parsers.check_control_values(ch0, ch1, spec, dat, inf) == []


@pytest.mark.skipif(not _real_available,
                    reason="подлинные файлы не положены в tests/fixtures/real/")
def test_real_spectrum_keypoints_seven_freqs():
    """FR-08: контрольные точки на семи стандартных частотах из CSV."""
    spec = parsers.parse_spectrum_csv(_REAL_FILES["csv"])
    points = spec.keypoints()
    assert len(points) == 3 * len(parsers.STANDARD_FREQS_HZ)
    for curve, f_hz, level in points:
        assert curve in ("REF1-DUT", "REF2-DUT", "DUT")
        assert f_hz in parsers.STANDARD_FREQS_HZ
        assert level is not None
    # ближайшая к 100 Гц частота сетки даёт значение кривой DUT
    assert spec.keypoint("DUT", 100.0) is not None
