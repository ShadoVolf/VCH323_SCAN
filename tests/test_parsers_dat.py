"""Тесты парсера DAT — этап 2, задача 3 (раздел 9.3, А.3 и А.6).

Эталон — таблица 29 и подлинный файл (верифицировано при слиянии веток):
8404 записи по 12 байт (100 848 байт), запись 0 — (0; 83.6831),
индекс сбрасывается в 0 на записи 8399 — граница сессий.
"""
import struct

import pytest

import parsers


def test_dat_control_values(dat_file):
    """261225_01.dat: размер, число записей и запись 0 из таблицы 29."""
    data = parsers.parse_dat(dat_file)
    assert data.errors == []
    assert data.warnings == []
    assert data.n_records == 8404
    assert data.size_bytes == 100848
    assert data.records[0][0] == 0
    assert data.records[0][1] == 83.68307599079772
    # индексы: сессия 1 — 0..8398, сброс, сессия 2 — 0..4
    assert data.records[1][0] == 1
    assert data.records[8398][0] == 8398
    assert data.records[8399][0] == 0
    assert data.records[-1][0] == 4
    assert data.session_breaks == [8399]


def test_dat_first_record_near_channel(dat_file, ch0_file):
    """А.3: первая запись .dat близка к первой строке ch0.txt.

    По подлинному файлу (верифицировано): запись 0 .dat = 83.6831,
    первая строка ch0.txt = 83.6844 — значение первой записи второй
    сессии .dat; расхождение в пределах сотых — тот же канал.
    """
    dat = parsers.parse_dat(dat_file)
    ch = parsers.parse_channel_txt(ch0_file)
    assert abs(dat.records[0][1] - ch.values[0]) < 0.01
    assert dat.records[8399][1] == pytest.approx(ch.values[0], abs=1e-4)


def test_dat_session_break_recorded(tmp_path):
    """Сброс индекса в 0 — граница сессии (session_breaks), без предупреждения."""
    blob = (struct.pack("<id", 0, 1.0) + struct.pack("<id", 1, 2.0)
            + struct.pack("<id", 0, 3.0) + struct.pack("<id", 1, 4.0))
    path = tmp_path / "reset.dat"
    path.write_bytes(blob)
    data = parsers.parse_dat(path)
    assert data.n_records == 4
    assert data.session_breaks == [2]
    assert data.warnings == []


def test_dat_truncated_tail_warns(tmp_path):
    """Хвост не кратен 12 байтам — предупреждение, целые записи разобраны."""
    blob = b"".join(struct.pack("<id", i, float(i)) for i in range(5))
    path = tmp_path / "cut.dat"
    path.write_bytes(blob + b"\x01\x02")     # +2 лишних байта
    data = parsers.parse_dat(path)
    assert data.n_records == 5
    assert len(data.warnings) == 1
    assert "не кратен" in data.warnings[0]
    assert data.errors == []


def test_dat_index_break_counted(tmp_path):
    """Разрыв нумерации индексов — одно предупреждение, записи сохранены."""
    blob = (struct.pack("<id", 0, 1.0) + struct.pack("<id", 5, 2.0)
            + struct.pack("<id", 9, 3.0))
    path = tmp_path / "breaks.dat"
    path.write_bytes(blob)
    data = parsers.parse_dat(path)
    assert data.n_records == 3
    assert any("прерывается" in w for w in data.warnings)


def test_dat_empty_file_is_error(tmp_path):
    path = tmp_path / "empty.dat"
    path.write_bytes(b"")
    data = parsers.parse_dat(path)
    assert data.n_records == 0
    assert data.errors
    assert "не содержит записей" in data.errors[0]
