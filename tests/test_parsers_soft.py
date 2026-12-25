# -*- coding: utf-8 -*-
"""Мягкие парсеры: намеренно испорченные файлы дают запись в журнал, а не падение.

Критерий приёмки Этапа 2: «намеренно испорченные файлы дают запись в журнал,
а не падение».
"""

import struct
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


def test_channel_txt_with_garbage(tmp_path: Path):
    """Нераспознанные строки фиксируются в issues; корректные строки разбираются."""
    p = tmp_path / "bad_ch0.txt"
    p.write_text(
        "0 1.5\n"
        "мусорная строка\n"
        "2 3.5\n"
        "N значение\n"
        "4 5.5\n",
        encoding="utf-8")
    result = parse_channel_txt(p)
    assert result.values == [1.5, 3.5, 5.5]
    assert len(result.issues) >= 2
    assert any("мусорная" in i for i in result.issues)


def test_channel_txt_empty_file(tmp_path: Path):
    """Пустой файл не валит парсер — фиксируется замечание."""
    p = tmp_path / "empty.txt"
    p.write_text("", encoding="utf-8")
    result = parse_channel_txt(p)
    assert result.values == []
    assert result.issues


def test_csv_with_broken_fields(tmp_path: Path):
    """Не-числа в CSV дают записи issues, числа разбираются."""
    p = tmp_path / "bad.csv"
    p.write_text(
        "REF1-DUTF;0.1;abc;10;;\n"
        "REF1-DUTSpec;-5.5;;-7.5;;\n",
        encoding="utf-8")
    result = parse_spectra_csv(p)
    assert result.freqs == [0.1, 10.0]
    assert result.ref1_dut == [-5.5, -7.5]
    assert any("не число" in i for i in result.issues)


def test_csv_missing_grid(tmp_path: Path):
    """Отсутствие сетки частот — мягкое замечание, не исключение."""
    p = tmp_path / "nogrid.csv"
    p.write_text("DUTSpec;-1.5;-2.5;\n", encoding="utf-8")
    result = parse_spectra_csv(p)
    assert result.dut == [-1.5, -2.5]
    assert any("сетка" in i for i in result.issues)


def test_dat_bad_tail(tmp_path: Path):
    """Хвост некратного размера отбрасывается с замечанием; записи разбираются."""
    p = tmp_path / "bad.dat"
    payload = b"".join(struct.pack("<id", i, float(i)) for i in range(3))
    p.write_bytes(payload + b"\x01\x02")  # 2 байта хвоста
    result = parse_dat(p)
    assert result.count == 3
    assert any("не кратен" in i for i in result.issues)


def test_dat_empty(tmp_path: Path):
    p = tmp_path / "empty.dat"
    p.write_bytes(b"")
    result = parse_dat(p)
    assert result.count == 0
    assert result.issues


def test_inf_truncated(tmp_path: Path):
    """Обрезанный .inf: записи разбираются кратные части, хвост игнорируется."""
    src = (DATA / "261225_01.inf").read_bytes()
    p = tmp_path / "cut.inf"
    p.write_bytes(src[:-100])  # 938 байт — 2 полных записи + 246 байт
    result = parse_inf(p)
    assert result.count >= 2
    assert any("не кратен" in i for i in result.issues)


def test_inf_garbage_labels(tmp_path: Path):
    """Нечитаемые подписи не рушат разбор: даты и int32-поля остаются.

    Записи: №1 — заголовок (00:00:00), №2 и №3 — сессии. Портим подпись DUT
    записи №2 (смещение 346+19) — это sessions[0].
    """
    src = bytearray((DATA / "261225_01.inf").read_bytes())
    src[346 + 19:346 + 19 + 16] = b"\xff" * 16  # невалидный utf-8 в подписи
    p = tmp_path / "garbage.inf"
    p.write_bytes(bytes(src))
    result = parse_inf(p)
    assert len(result.sessions) == 2
    # порченная подпись декодируется с заменой и не рушит разбор
    assert result.sessions[0].dut_label != "DUT~10MHz"
    assert result.sessions[0].dut_label != ""
    assert result.sessions[0].start == "25.12.2026 16:42:10"
    assert result.sessions[0].offset_start == 100_788
    # неп тронутая запись разбирается как обычно
    assert result.sessions[1].dut_label == "DUT~10MHz"
    assert result.sessions[1].offset_start == 100_798


def test_reference_files_have_no_issues():
    """Эталонные файлы разбираются без замечаний."""
    ch0 = parse_channel_txt(DATA / "251226ch0.txt")
    spectra = parse_spectra_csv(DATA / "25_12_26.csv")
    dat = parse_dat(DATA / "261225_01.dat")
    inf = parse_inf(DATA / "261225_01.inf")
    assert ch0.issues == []
    assert dat.issues == []
    assert inf.issues == []
    assert spectra.issues == []
