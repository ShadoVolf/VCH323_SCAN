"""Тесты парсера INF и сопоставления сессий — этап 2, задача 4 (А.4, А.6).

Раскладка верифицирована по подлинному файлу (слияние веток):
маркер записи, даты на смещениях 4 и 310, int32-границы данных
сессии в .dat на смещениях 36 и 50 (таблица 29: 100 788 и 100 848).
Зафиксированные сессии: 25.12.2026 16:42:10–19:05:44 и 19:05:54–19:06:26.
"""
from datetime import datetime

import parsers


def test_inf_control_values(inf_file):
    """261225_01.inf: размер записи, число записей, границы данных (таблица 29)."""
    data = parsers.parse_inf(inf_file)
    assert data.errors == []
    assert data.warnings == []
    assert len(data.records) == 3
    assert parsers.INF_RECORD_SIZE == 346
    # записи 2–3 (1-based): int32-границы данных сессий в .dat
    assert data.records[1].dat_start_off == 0
    assert data.records[1].dat_end_off == 100788
    assert data.records[2].dat_start_off == 100788
    assert data.records[2].dat_end_off == 100848


def test_inf_header_record_flagged(inf_file):
    """А.5.3: первая запись (дата 00:00:00) — заголовок файла, не сессия."""
    data = parsers.parse_inf(inf_file)
    assert data.records[0].is_header is True
    assert data.records[0].start == datetime(2026, 12, 25, 0, 0, 0)
    assert all(rec.is_header is False for rec in data.records[1:])


def test_inf_session_datetimes_and_labels(inf_file):
    """А.4: даты сессий и подписи входов «DUT~10MHz», «Ref1~9.99894MHz»."""
    data = parsers.parse_inf(inf_file)
    first, second = data.records[1], data.records[2]
    assert first.start == datetime(2026, 12, 25, 16, 42, 10)
    assert first.end == datetime(2026, 12, 25, 19, 5, 44)
    assert second.start == datetime(2026, 12, 25, 19, 5, 54)
    assert second.end == datetime(2026, 12, 25, 19, 6, 26)
    for rec in data.records:
        assert rec.dut_label == "DUT~10MHz"
        assert rec.ref_label == "Ref1~9.99894MHz"


def test_inf_truncated_warns(inf_file):
    """Хвост не кратен 346 — предупреждение, целые записи разобраны."""
    raw = inf_file.read_bytes()
    cut = raw[: 2 * 346 + 40]                  # 2 записи + 40 лишних байт
    path = inf_file.with_name("cut.inf")
    path.write_bytes(cut)
    data = parsers.parse_inf(path)
    assert len(data.records) == 2
    assert any("не кратен" in w for w in data.warnings)


def test_sessions_mapped_to_dat_records(inf_file, dat_file):
    """Задача 4: границы сессий → записи .dat (А.3: 0–8398 и 8399–8403)."""
    inf = parsers.parse_inf(inf_file)
    dat = parsers.parse_dat(dat_file)
    mapped = parsers.map_sessions_to_dat(inf, dat)
    assert len(mapped) == 2                      # заголовок не сессия
    first, first_records = mapped[0]
    second, second_records = mapped[1]
    assert len(first_records) == 8399            # записи 0–8398
    assert len(second_records) == 5             # записи 8399–8403
    assert first_records[0][1] == 83.68307599079772   # запись 0 подлинного файла
    assert first_records[-1] is dat.records[8398]
    assert second_records[-1] is dat.records[8403]
    assert dat.warnings == []


def test_session_out_of_bounds_not_mapped(tmp_path):
    """Границы вне .dat — сессия пропущена с предупреждением."""
    import struct
    raw = bytearray()
    rec = bytearray(parsers.INF_RECORD_SIZE)
    struct.pack_into("<I", rec, 0, 0x55555550)          # маркер сессии
    rec[4:23] = b"25.12.2026 10:00:00"
    rec[310:329] = b"25.12.2026 11:00:00"
    struct.pack_into("<i", rec, 36, 0)
    struct.pack_into("<i", rec, 50, 10 ** 7)   # конец вне файла
    raw += bytes(rec)
    inf_path = tmp_path / "one.inf"
    inf_path.write_bytes(bytes(raw))
    dat_path = tmp_path / "small.dat"
    dat_path.write_bytes(b"".join(struct.pack("<id", i, float(i))
                                  for i in range(3)))
    inf = parsers.parse_inf(inf_path)
    dat = parsers.parse_dat(dat_path)
    mapped = parsers.map_sessions_to_dat(inf, dat)
    assert mapped == []
    assert any("вне файла" in w for w in dat.warnings)
