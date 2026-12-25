"""Парсеры пяти форматов файлов данных ПО VCH325.

Форматы описаны в Приложении А плана разработки, контрольные значения —
в таблице 29 (А.6); они же продублированы в CONTROL_VALUES ниже и
проверяются эталонными тестами tests/test_parsers_control.py.

Принципы «мягкого» разбора (А.5): нераспознанная строка или запись не
прерывает обработку, а фиксируется в warnings результата; исключения
возможны только для принципиально пустого или не того файла (errors).
Вызывающий код (file_watcher — этап 5) пишет warnings в журнал событий.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# --- Контрольные значения — таблица 29 плана (А.6) -------------------------

CONTROL_VALUES: Dict[str, object] = {
    "ch0": {"count": 25975, "first": 83.6844, "sixth": 0.0392271,
            "last": 196.135},
    "ch1": {"count": 25975, "first": -186.628, "sixth": 0.087482,
            "last": -437.410},
    "csv": {"rows": 6, "values_per_row": 7364, "f_min": 0.00625,
            "f_max": 99937.5,
            "REF1-DUT": {"first": -22.4485, "last": -151.696},
            "REF2-DUT": {"first": -15.2208},
            "DUT": {"first": -18.8818, "last": -173.752}},
    "dat": {"records": 8404, "rec0_index": 0, "rec0_value": 83.6844},
    "inf": {"records": 3, "record_size": 346,
            "int32_fields_23": [100788, 100848]},
}

# --- Общие результаты разбора ----------------------------------------------


@dataclass
class ChannelData:
    """Отсчёты канала из 251226ch0.txt / 251226ch1.txt (раздел А.1).

    values — все распознанные значения по порядку следования в файле
    (хронология); indices — индекс «N» каждой строки или None для строк
    без индекса (шестая строка файлов — особенность записи ПО, А.5.1).
    """

    path: str
    values: List[float] = field(default_factory=list)
    indices: List[Optional[int]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.values)


@dataclass
class SpectrumData:
    """Спектры из 25_12_26.csv (раздел А.2): сетка частот и три кривые.

    curves: 'REF1-DUT' (ОС1-ИС), 'REF2-DUT' (ОС2-ИС), 'DUT' (ИС) —
    уровни в дБ, привязанные к сетке частот строки *F.
    """

    path: str
    grid: Optional[List[float]] = None
    curves: Dict[str, List[float]] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def points_per_curve(self) -> int:
        first = next(iter(self.curves.values()), None)
        return len(first) if first else 0


@dataclass
class DatData:
    """Записи канальных отсчётов из 261225_01.dat (раздел А.3).

    records: (индекс int32, значение float64) — 12 байт на запись.
    """

    path: str
    records: List[Tuple[int, float]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def n_records(self) -> int:
        return len(self.records)

    @property
    def size_bytes(self) -> int:
        return len(self.records) * RECORD_DAT.size


@dataclass
class InfRecord:
    """Запись сессии из 261225_01.inf (раздел А.4, 346 байт).

    int_fields — пара int32 (байтовые границы сессии в связном .dat,
    предварительная интерпретация А.4: верифицируется на расширенной
    выборке). Запись с временем начала 00:00:00 — заголовок файла,
    а не сессия (А.5.3).
    """

    index: int                      # номер записи, 0-based
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    dut_label: str = ""
    ref_label: str = ""
    int_fields: List[int] = field(default_factory=list)
    is_header: bool = False


@dataclass
class InfData:
    """Индекс сессий: записи по 346 байт (раздел А.4)."""

    path: str
    records: List[InfRecord] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


# --- Вспомогательные операции ----------------------------------------------

_DATETIME_RE = re.compile(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}")
_DT_FORMAT = "%d.%m.%Y %H:%M:%S"

RECORD_DAT = struct.Struct("<id")   # int32 индекс + float64 значение = 12 байт
INF_RECORD_SIZE = 346               # раздел А.4

# Предварительная раскладка записи .inf (А.4): текст даты начала (26 байт),
# подпись DUT (128), подпись REF (128), текст даты окончания (26),
# два int32 (308 и 312), резерв (316–345). Поля строки завершаются «\0».
_INF_OFF_START = 0
_INF_OFF_DUT = 26
_INF_OFF_REF = 154
_INF_OFF_END = 282
_INF_OFF_INTS = 308


def read_text(path) -> Tuple[str, List[str]]:
    """Читает текстовый файл: utf-8 (с BOM) → cp1251 → замена потерь.

    Возвращает (текст, предупреждения). Числа в файлах — ASCII, поэтому
    проблемы декодирования не прерывают разбор, а фиксируются.
    """
    warnings: List[str] = []
    data = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding), warnings
        except UnicodeDecodeError:
            continue
    warnings.append(f"{Path(path).name}: не удалось декодировать как utf-8 "
                    f"или cp1251, потерянные символы заменены")
    return data.decode("utf-8", errors="replace"), warnings


# --- Парсер ch0/ch1 (задача 1, этап 2) --------------------------------------

def parse_channel_txt(path) -> ChannelData:
    """Разбирает отсчёты канала: строки «N значение» и строки без индекса.

    Формат — А.1: в файле 25 974 строки с монотонным индексом 0–25 973 и
    одна строка (шестая) только со значением. Поддерживаются оба вида
    строк (А.5.1); сбой монотонности и мусорные строки фиксируются в
    warnings, разбор продолжается.
    """
    text, warnings = read_text(path)
    values: List[float] = []
    indices: List[Optional[int]] = []
    errors: List[str] = []

    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) == 1:
            try:
                values.append(float(parts[0]))
                indices.append(None)       # строка без индекса (А.5.1)
            except ValueError:
                warnings.append(f"строка {lineno}: значение не распознано: "
                                f"{line[:40]!r}")
            continue
        if len(parts) == 2:
            try:
                index = int(parts[0])
                value = float(parts[1])
            except ValueError:
                warnings.append(f"строка {lineno}: строка не распознана: "
                                f"{line[:40]!r}")
                continue
            values.append(value)
            indices.append(index)
            continue
        warnings.append(f"строка {lineno}: неожиданный формат "
                        f"({len(parts)} полей): {line[:40]!r}")

    # Контроль монотонности присутствующих индексов (задача 1, этап 2)
    previous: Optional[int] = None
    for position, index in enumerate(indices):
        if index is None:
            continue
        if previous is not None and index <= previous:
            warnings.append(
                f"позиция {position + 1}: индекс {index} не возрастает "
                f"после {previous} — нарушение монотонности (А.1)")
        previous = index

    if not values:
        errors.append("не распознано ни одного значения отсчёта")
    return ChannelData(str(path), values, indices, warnings, errors)


# --- Парсер CSV спектров (задача 2, этап 2) ----------------------------------

def parse_spectrum_csv(path) -> SpectrumData:
    """Разбирает 25_12_26.csv: 6 строк «имя;значение;…;» через «;» (А.2).

    Строки *F — сетки частот, строки *Spec — уровни в дБ; кривая REF1-DUT
    связывается со строкой REF1-DUTF и т. д. Пустое поле в конце строки —
    артефакт экспорта и игнорируется (А.5.2); несовпадение длин сетки и
    уровней фиксируется предупреждением, разбор продолжается.
    """
    text, warnings = read_text(path)
    rows: Dict[str, List[float]] = {}
    order: List[str] = []
    errors: List[str] = []

    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        fields = line.split(";")
        name = fields[0].strip()
        if not name:
            warnings.append(f"строка {lineno}: пустое имя строки")
            continue
        values: List[float] = []
        for field in fields[1:]:
            field = field.strip()
            if not field:
                continue                      # пустое поле в конце — А.5.2
            try:
                values.append(float(field))
            except ValueError:
                warnings.append(f"строка {lineno} ({name}): значение "
                                f"не распознано: {field[:24]!r}")
        if name in rows:
            warnings.append(f"строка {lineno}: повтор имени строки {name}")
        rows[name] = values
        order.append(name)

    curves: Dict[str, List[float]] = {}
    grid: Optional[List[float]] = None
    for name in order:
        if not name.endswith("Spec"):
            continue
        base = name[:-len("Spec")]            # REF1-DUTSpec → REF1-DUT
        f_row = rows.get(base + "F")
        if f_row is None:
            warnings.append(f"кривая {base}: не найдена строка частот "
                            f"{base}F — сетка не привязана")
        elif len(f_row) != len(rows[name]):
            warnings.append(
                f"кривая {base}: число значений ({len(rows[name])}) "
                f"не совпадает с сеткой ({len(f_row)})")
        curves[base] = rows[name]
        if grid is None and f_row:
            grid = f_row

    if not curves:
        errors.append("строки *Spec не найдены — это не файл спектров")
    return SpectrumData(str(path), grid, curves, warnings, errors)


# --- Парсер DAT (задача 3, этап 2) -------------------------------------------

def parse_dat(path) -> DatData:
    """Разбирает 261225_01.dat: записи int32 + float64 по 12 байт (А.3).

    Размер файла должен быть кратен 12; остаток фиксируется предупрежде-
    нием и игнорируется. Однородность контролируется по индексам: разрыв
    нумерации — предупреждение (одним сообщением), разбор продолжается.
    """
    data = Path(path).read_bytes()
    warnings: List[str] = []
    errors: List[str] = []

    n_complete = len(data) // RECORD_DAT.size
    if len(data) % RECORD_DAT.size:
        warnings.append(
            f"размер файла {len(data)} байт не кратен {RECORD_DAT.size} — "
            f"лишние {len(data) % RECORD_DAT.size} байт игнорируются")

    records: List[Tuple[int, float]] = []
    breaks = 0
    previous: Optional[int] = None
    for index, value in RECORD_DAT.iter_unpack(data[:n_complete * RECORD_DAT.size]):
        records.append((index, value))
        if previous is not None and index != previous + 1:
            breaks += 1
        previous = index

    if breaks:
        warnings.append(
            f"последовательность индексов прерывается в {breaks} записях — "
            f"ожидалось монотонное следование +1 (А.3)")
    if not records:
        errors.append("файл не содержит записей по 12 байт")
    return DatData(str(path), records, warnings, errors)
