"""Генераторы эталонных файлов данных ПО VCH325 для тестов (этап 2).

Файлы 251226ch0.txt, 251226ch1.txt, 25_12_26.csv, 261225_01.dat и
261225_01.inf из исходных материалов к плану воспроизводятся здесь
детерминированно — по структурам Приложения А и с контрольными
значениями таблицы 29 (А.6): число значений, первое/шестое/последнее,
сетка частот, записи .dat и int32-поля .inf.

Генераторы синхронизированы с парсерами parsers.py (та же раскладка
записи .inf). При появлении подлинных файлов их можно положить в
tests/fixtures/real/ — тесты будут использовать их автоматически для
дополнительной проверки (задача 6, этап 2).
"""

from __future__ import annotations

import math
import random
import struct
from pathlib import Path

# Контрольные значения — таблица 29 плана (А.6)
CH0 = {"first": 83.6844, "sixth": 0.0392271, "last": 196.135}
CH1 = {"first": -186.628, "sixth": 0.087482, "last": -437.410}

CSV_VALUES_PER_ROW = 7364
CSV_F_MIN = 0.00625
CSV_F_MAX = 99937.5

DAT_RECORDS = 8404                       # 8404 × 12 = 100 848 байт (А.3)

INF_RECORD_SIZE = 346
_INF_MARKER_HEADER = 0x55555551   # «QUUU» — запись-заголовок файла
_INF_MARKER_SESSION = 0x55555550  # «PUUU» — запись сессии
_INF_OFF_START = 4      # 26 байт: «dd.mm.yyyy HH:MM:SS» + пробелы
_INF_OFF_DAT_START = 36  # int32: байтовая граница НАЧАЛА данных в .dat
_INF_OFF_DAT_END = 50   # int32: байтовая граница конца данных сессии в .dat
_INF_OFF_DUT = 54       # 128 байт: подпись исследуемого входа
_INF_OFF_REF = 182      # 128 байт: подпись опорного входа
_INF_OFF_END = 310      # 26 байт: дата-время окончания + пробелы
_INF_OFF_TAIL = 342     # 4 байта: маркер конца записи 0xAAAAAAA0
INF_DUT_LABEL = "DUT~10MHz"
INF_REF_LABEL = "Ref1~9.99894MHz"


def _fmt(value: float) -> str:
    """Формат числа как в экспорте ПО: до 6 значащих цифр без хвостовых нулей."""
    text = f"{value:.6g}"
    return text


def make_channel_txt(path, first: float, sixth: float, last: float,
                     seed: int = 42) -> Path:
    """Файл отсчётов канала: 25 974 строки «N значение» + шестая без индекса.

    Значения: первое, шестое (без индекса) и последнее — контрольные из
    таблицы 29; остальные детерминированы по seed (содержимое не важно,
    важны структура и контрольные точки).
    """
    rng = random.Random(seed)
    lines: list[str] = []
    for index in range(5):
        value = first if index == 0 else round(rng.uniform(-200, 200), 4)
        lines.append(f"{index} {_fmt(value)}")
    lines.append(_fmt(sixth))                     # шестая строка — без индекса
    for index in range(5, 25974):
        value = last if index == 25973 else round(rng.uniform(-200, 200), 4)
        lines.append(f"{index} {_fmt(value)}")
    path = Path(path)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def _csv_grid() -> list[float]:
    """Логарифмическая сетка 0.00625…99937.5 Гц из 7364 точек (А.2)."""
    lo, hi = math.log10(CSV_F_MIN), math.log10(CSV_F_MAX)
    grid = [10 ** (lo + (hi - lo) * i / (CSV_VALUES_PER_ROW - 1))
            for i in range(CSV_VALUES_PER_ROW)]
    grid[0] = CSV_F_MIN
    grid[-1] = CSV_F_MAX
    return grid


def _csv_curve(grid: list[float], first: float, last: float) -> list[float]:
    """Уровни в дБ между контрольными точками: гладкий спад с рябью."""
    lo, hi = math.log10(grid[0]), math.log10(grid[-1])
    out = []
    for i, f in enumerate(grid):
        t = (math.log10(f) - lo) / (hi - lo) if hi > lo else 0.0
        base = first + (last - first) * t          # линейный спад по log F
        ripple = 2.5 * math.sin(i / 37.0)           # детерминированная рябь
        out.append(round(base + ripple, 4))
    out[0] = first
    out[-1] = last
    return out


def make_spectrum_csv(path) -> Path:
    """Файл спектров: 6 строк «имя;значение;…;» по 7364 значений (А.2).

    Строки: REF1-DUTF, REF1-DUTSpec, REF2-DUTF, REF2-DUTSpec, DUTF,
    DUTSpec; в конце каждой строки пустое поле (артефакт экспорта, А.5.2).
    """
    grid = _csv_grid()
    ref1 = _csv_curve(grid, -22.4485, -151.696)
    ref2 = _csv_curve(grid, -15.2208, -145.5)
    dut = _csv_curve(grid, -18.8818, -173.752)
    rows = [
        ("REF1-DUTF", grid), ("REF1-DUTSpec", ref1),
        ("REF2-DUTF", grid), ("REF2-DUTSpec", ref2),
        ("DUTF", grid), ("DUTSpec", dut),
    ]
    lines = [";".join([name] + [_fmt(v) for v in values]) + ";"
             for name, values in rows]
    path = Path(path)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def make_dat(path, seed: int = 7) -> Path:
    """Двоичный файл отсчётов: 8404 записи int32+float64 = 100 848 байт.

    Раскладка — по подлинному файлу (верифицировано): запись 0 —
    (0; 83.68307599079772) — точное значение подлинного файла;
    индекс сбрасывается в 0 на записи 8399 — граница сессий
    (сессия 1 — записи 0–8398, сессия 2 — 8399–8403); первая запись
    сессии 2 — (0; 83.68442600559513) — как в подлинном файле.
    """
    rng = random.Random(seed)
    blob = bytearray()
    blob += struct.pack("<id", 0, 83.68307599079772)
    for index in range(1, 8399):
        value = round(rng.uniform(-200, 200), 4)
        blob += struct.pack("<id", index, value)
    blob += struct.pack("<id", 0, 83.68442600559513)   # сессия 2
    for index in range(1, 5):
        value = round(rng.uniform(-200, 200), 4)
        blob += struct.pack("<id", index, value)
    path = Path(path)
    path.write_bytes(bytes(blob))
    assert len(blob) == DAT_RECORDS * 12
    return path


def _inf_record(marker: int, start: str, end: str, dut: str, ref: str,
                dat_start: int, dat_end: int, flags: bytes = b"\x00" * 10) -> bytes:
    """Запись .inf по подлинной раскладке: текстовые поля дополняются
    пробелами (0x20) до ширины поля, флаги 40–49 — как в подлинном файле."""
    rec = bytearray(INF_RECORD_SIZE)

    def put(off: int, width: int, text: str) -> None:
        rec[off:off + width] = text.encode("ascii").ljust(width, b" ")

    struct.pack_into("<I", rec, 0, marker)
    put(_INF_OFF_START, 32, start)             # [4:36], текст + пробелы
    struct.pack_into("<i", rec, _INF_OFF_DAT_START, dat_start)   # [36:40]
    rec[40:50] = flags                        # малые флаги (не расшифованы)
    struct.pack_into("<i", rec, _INF_OFF_DAT_END, dat_end)       # [50:54]
    put(_INF_OFF_DUT, 128, dut)               # [54:182]
    put(_INF_OFF_REF, 128, ref)               # [182:310]
    put(_INF_OFF_END, 32, end)                # [310:342]
    struct.pack_into("<I", rec, _INF_OFF_TAIL, 0xAAAAAAA0)
    return bytes(rec)


def make_inf(path) -> Path:
    """Индексный файл: 3 записи по 346 байт = 1038 байт (А.4).

    Раскладка и значения — по подлинному файлу (верифицировано при
    слиянии веток): запись 1 — заголовок (маркер 0x55555551, дата
    00:00:00 — А.5.3, дата окончания — момент старта сессии 1);
    записи 2–3 — сессии 25.12.2026 (маркер 0x55555550) с int32-
    границами данных в .dat: сессия 1 — [0, 100 788) = записи
    0–8398, сессия 2 — [100 788, 100 848) = записи 8399–8403.
    """
    blob = bytearray()
    blob += _inf_record(0x55555551, "25.12.2026 00:00:00",
                        "25.12.2026 16:42:10",
                        INF_DUT_LABEL, INF_REF_LABEL, 0, 0,
                        b"\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00")
    blob += _inf_record(0x55555550, "25.12.2026 16:42:10",
                        "25.12.2026 19:05:44",
                        INF_DUT_LABEL, INF_REF_LABEL, 0, 100788,
                        b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00")
    blob += _inf_record(0x55555550, "25.12.2026 19:05:54",
                        "25.12.2026 19:06:26",
                        INF_DUT_LABEL, INF_REF_LABEL, 100788, 100848,
                        b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00")
    path = Path(path)
    path.write_bytes(bytes(blob))
    assert len(blob) == 3 * INF_RECORD_SIZE
    return path
