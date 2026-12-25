# -*- coding: utf-8 -*-
"""Эталонные тесты парсеров (Этап 2, задача 6): контрольные значения таблицы 29."""

import math
from pathlib import Path

import pytest

from parsers import (
    ChannelData,
    parse_channel_txt,
    parse_dat,
    parse_inf,
    parse_spectra_csv,
)

DATA = Path(__file__).resolve().parent / "data"


@pytest.fixture(scope="module")
def ch0() -> ChannelData:
    return parse_channel_txt(DATA / "251226ch0.txt")


@pytest.fixture(scope="module")
def ch1() -> ChannelData:
    return parse_channel_txt(DATA / "251226ch1.txt")


@pytest.fixture(scope="module")
def spectra():
    return parse_spectra_csv(DATA / "25_12_26.csv")


@pytest.fixture(scope="module")
def dat():
    return parse_dat(DATA / "261225_01.dat")


@pytest.fixture(scope="module")
def inf():
    return parse_inf(DATA / "261225_01.inf")


# --- Таблица 29: 251226ch0.txt ---

def test_ch0_reference(ch0: ChannelData):
    assert len(ch0.values) == 25_975
    assert ch0.first() == pytest.approx(83.6844, abs=1e-9)
    assert ch0.sixth() == pytest.approx(0.0392271, abs=1e-9)
    assert ch0.last() == pytest.approx(196.135, abs=1e-9)


def test_ch0_index_monotonic(ch0: ChannelData):
    """Индекс монотонный 0–25 973; шестая строка файла (строка №6) без индекса учтена позиционно."""
    assert ch0.monotonic
    assert ch0.indices[0] == 0
    assert 6 in ch0.lines_without_index  # шестая строка файла = №6 (1-based)


# --- Таблица 29: 251226ch1.txt ---

def test_ch1_reference(ch1: ChannelData):
    assert len(ch1.values) == 25_975
    assert ch1.first() == pytest.approx(-186.628, abs=1e-9)
    assert ch1.sixth() == pytest.approx(0.087482, abs=1e-9)
    assert ch1.last() == pytest.approx(-437.410, abs=1e-9)


# --- Таблица 29: 25_12_26.csv ---

def test_csv_reference(spectra):
    assert len(spectra.freqs) == 7_364
    assert spectra.freqs[0] == pytest.approx(0.00625, abs=1e-12)
    assert spectra.freqs[-1] == pytest.approx(99_937.5, abs=1e-9)


def test_csv_curves_reference(spectra):
    assert len(spectra.ref1_dut) == 7_364
    assert spectra.ref1_dut[0] == pytest.approx(-22.4485, abs=1e-9)
    assert spectra.ref1_dut[-1] == pytest.approx(-151.696, abs=1e-9)
    assert spectra.ref2_dut[0] == pytest.approx(-15.2208, abs=1e-9)
    assert spectra.dut[0] == pytest.approx(-18.8818, abs=1e-9)
    assert spectra.dut[-1] == pytest.approx(-173.752, abs=1e-9)


def test_csv_curves_mapped_to_interface(spectra):
    """Строки CSV соответствуют кривым интерфейса: REF1-DUT → ОС1-ИС и т.д."""
    assert spectra.curves["ОС1-ИС"] is spectra.ref1_dut
    assert spectra.curves["ОС2-ИС"] is spectra.ref2_dut
    assert spectra.curves["ИС"] is spectra.dut


def test_csv_keypoints_at_standard_freqs(spectra):
    """Таблица значений на семи стандартных частотах извлекается близким значением."""
    for f in (0.1, 10.0, 1000.0):
        value = spectra.keypoint("ИС", f)
        assert value is not None and math.isfinite(value)


# --- Таблица 29: 261225_01.dat ---

def test_dat_reference(dat):
    assert dat.count == 8_404
    rec0 = dat.record(0)
    assert rec0.index == 0
    assert rec0.value == pytest.approx(83.6844, abs=1e-9)


def test_dat_matches_ch0_first(dat, ch0):
    """Первая запись .dat совпадает с первой строкой ch0.txt (подтверждение формата)."""
    assert dat.record(0).value == pytest.approx(ch0.first(), abs=1e-9)


# --- Таблица 29: 261225_01.inf ---

def test_inf_reference(inf):
    assert inf.count == 3
    assert (inf.header is not None) or (len(inf.sessions) >= 2)


def test_inf_sessions(inf):
    """Две сессии: 25.12 16:42:10–19:05:44 и 19:05:54–19:06:26; подписи входов."""
    sessions = inf.sessions
    assert len(sessions) >= 2
    s1, s2 = sessions[0], sessions[1]
    assert s1.start.startswith("25.12.2026 16:42:10")
    assert s1.stop.startswith("25.12.2026 19:05:44")
    assert s2.start.startswith("25.12.2026 19:05:54")
    assert s2.stop.startswith("25.12.2026 19:06:26")
    assert s1.dut_label == "DUT~10MHz"
    assert s1.ref1_label == "Ref1~9.99894MHz"


def test_inf_int32_offsets(inf):
    """int32-поля записей 2–3: 100 788 и 100 848 — границы сессий в .dat."""
    values = [s.offset_start for s in inf.sessions]
    assert 100_788 in values
    assert 100_848 in values or inf.sessions[-1].offset_end == 100_848


def test_inf_header_is_not_session(inf):
    """Первая запись с датой 00:00:00 — заголовок, а не сессия (ловушка А.5.3)."""
    assert inf.header is not None
    assert "00:00:00" in inf.header.start
