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
_INF_OFF_START = 0      # 26 байт: «dd.mm.yyyy HH:MM:SS»
_INF_OFF_DUT = 26       # 128 байт: подпись исследуемого входа
_INF_OFF_REF = 154      # 128 байт: подпись опорного входа
_INF_OFF_END = 282      # 26 байт: дата-время окончания
_INF_OFF_INTS = 308     # 2 × int32: байтовые границы в .dat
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

    Запись 0 — (0; 83.6844) — совпадает с первой строкой ch0.txt (А.3).
    """
    rng = random.Random(seed)
    blob = bytearray()
    blob += struct.pack("<id", 0, 83.6844)
    for index in range(1, DAT_RECORDS):
        value = round(rng.uniform(-200, 200), 4)
        blob += struct.pack("<id", index, value)
    path = Path(path)
    path.write_bytes(bytes(blob))
    assert len(blob) == DAT_RECORDS * 12
    return path


def _inf_record(start: str, end: str, dut: str, ref: str,
                ints: tuple[int, int]) -> bytes:
    rec = bytearray(INF_RECORD_SIZE)
    rec[_INF_OFF_START:_INF_OFF_START + 26] = start.encode("ascii").ljust(26, b"\x00")
    rec[_INF_OFF_DUT:_INF_OFF_DUT + 128] = dut.encode("ascii").ljust(128, b"\x00")
    rec[_INF_OFF_REF:_INF_OFF_REF + 128] = ref.encode("ascii").ljust(128, b"\x00")
    rec[_INF_OFF_END:_INF_OFF_END + 26] = end.encode("ascii").ljust(26, b"\x00")
    struct.pack_into("<2i", rec, _INF_OFF_INTS, ints[0], ints[1])
    return bytes(rec)


def make_inf(path) -> Path:
    """Индексный файл: 3 записи по 346 байт = 1038 байт (А.4).

    Запись 1 — заголовок файла (дата 00:00:00, А.5.3), записи 2–3 —
    сессии 25.12.2026 с int32-полями 100 788 и 100 848 (байтовые границы
    в .dat, А.3): сессия 1 — записи 0–8398, сессия 2 — записи 8399–8403.
    """
    blob = bytearray()
    blob += _inf_record("25.12.2026 00:00:00", "", INF_DUT_LABEL,
                        INF_REF_LABEL, (0, 0))
    blob += _inf_record("25.12.2026 16:42:10", "25.12.2026 19:05:44",
                        INF_DUT_LABEL, INF_REF_LABEL, (0, 100788))
    blob += _inf_record("25.12.2026 19:05:54", "25.12.2026 19:06:26",
                        INF_DUT_LABEL, INF_REF_LABEL, (100788, 100848))
    path = Path(path)
    path.write_bytes(bytes(blob))
    assert len(blob) == 3 * INF_RECORD_SIZE
    return path
