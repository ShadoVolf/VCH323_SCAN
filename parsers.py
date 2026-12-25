# -*- coding: utf-8 -*-
"""Парсеры пяти форматов файлов данных ПО VCH325 (Этап 2).

Форматы по Приложению А плана:
- ch0/ch1 .txt  — «N значение», шестая строка без индекса (25 975 строк);
- .csv          — 6 строк через «;», пустое поле в конце, F/Spec пары;
- .dat          — записи int32 + float64 по 12 байт;
- .inf          — записи по 346 байт: даты, подписи входов, int32-поля.

Все парсеры «мягкие»: нераспознанная строка не прерывает обработку,
а фиксируется в журнале и в списке issues результата. Возвращаете
объекты ChannelData / SpectraData / DatData / InfFile.
"""

from __future__ import annotations

import logging
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("vch325.parsers")

# Семь стандартных частот таблицы значений штатного ПО (раздел 2.2)
STANDARD_FREQS_HZ: Tuple[float, ...] = (0.1, 1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0)


@dataclass
class ParseResult:
    """Общий носитель результата разбора + журнал мягких ошибок."""

    issues: List[str] = field(default_factory=list)  # «мягкие» замечания разбора

    @property
    def ok(self) -> bool:
        return True  # переопределяется в наследниках при критичных ошибках


@dataclass
class ChannelData(ParseResult):
    """Отсчёты канала (ch0/ch1): пары (индекс, значение)."""

    name: str = ""
    indices: List[int] = field(default_factory=list)
    values: List[float] = field(default_factory=list)
    lines_without_index: List[int] = field(default_factory=list)  # номера строк без индекса

    def value(self, i: int) -> Optional[float]:
        return self.values[i] if 0 <= i < len(self.values) else None

    def first(self) -> Optional[float]:
        return self.values[0] if self.values else None

    def sixth(self) -> Optional[float]:
        return self.values[5] if len(self.values) > 5 else None

    def last(self) -> Optional[float]:
        return self.values[-1] if self.values else None

    @property
    def monotonic(self) -> bool:
        return all(a < b for a, b in zip(self.indices, self.indices[1:]))


@dataclass
class SpectraData(ParseResult):
    """Спектры из CSV: сетка частот + уровни трёх кривых в дБ."""

    freqs: List[float] = field(default_factory=list)
    ref1_dut: List[float] = field(default_factory=list)   # ОС1-ИС
    ref2_dut: List[float] = field(default_factory=list)   # ОС2-ИС
    dut: List[float] = field(default_factory=list)        # ИС
    noise_floor: Optional[float] = None                    # порог шума (если задан)
    curves: Dict[str, List[float]] = field(default_factory=dict)

    def keypoint(self, curve: str, f_hz: float) -> Optional[float]:
        """Ближайшее значение кривой к заданной частоте (таблица семи частот)."""
        series = self.curves.get(curve)
        if not series or not self.freqs:
            return None
        best_i, best_df = 0, float("inf")
        for i, f in enumerate(self.freqs):
            df = abs(f - f_hz)
            if df < best_df:
                best_df, best_i = df, i
        return series[best_i]


@dataclass
class DatRecord:
    index: int
    value: float


@dataclass
class DatData(ParseResult):
    """Двоичные канальные данные: записи int32 + float64."""

    records: List[DatRecord] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.records)

    def record(self, i: int) -> Optional[DatRecord]:
        return self.records[i] if 0 <= i < len(self.records) else None


@dataclass
class InfSession:
    start: str = ""
    dut_label: str = ""
    ref1_label: str = ""
    stop: str = ""
    offset_start: Optional[int] = None
    offset_end: Optional[int] = None


@dataclass
class InfFile(ParseResult):
    """Индекс сессий: записи по 346 байт."""

    header: Optional[InfSession] = None       # запись с датой 00:00:00 — заголовок
    sessions: List[InfSession] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.sessions) + (1 if self.header else 0)


def _warn(result: ParseResult, where: str, text: str) -> None:
    """Мягкая ошибка: в результат и в журнал, не прерывая разбор."""
    msg = f"{where}: {text}"
    result.issues.append(msg)
    logger.warning("Парсер %s", msg)


# --- ch0/ch1 ---

def parse_channel_txt(path: str | Path) -> ChannelData:
    """Разобрать текстовый файл канала: строки «N значение» и строки без индекса."""
    path = Path(path)
    result = ChannelData(name=path.name)
    text = path.read_text(encoding="utf-8", errors="replace")
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = line.replace(",", ".").split()
        if len(parts) >= 2 and parts[0].lstrip("-").isdigit():
            try:
                idx = int(parts[0])
                val = float(parts[1])
            except ValueError:
                _warn(result, path.name, f"строка {lineno}: не распознана «{line[:40]}»")
                continue
            result.indices.append(idx)
            result.values.append(val)
        else:
            # строка только со значением (шестая строка файлов) — принимается
            try:
                val = float(parts[0])
            except (ValueError, IndexError):
                _warn(result, path.name, f"строка {lineno}: не распознана «{line[:40]}»")
                continue
            result.lines_without_index.append(lineno)
            result.values.append(val)
            result.indices.append(len(result.values) - 1)  # позиционный индекс
    if not result.values:
        _warn(result, path.name, "файл не содержит ни одного значения")
    return result


# --- CSV спектров ---

def parse_spectra_csv(path: str | Path) -> SpectraData:
    """Разобрать CSV спектров: 6 строк «имя;v1;v2;...;», пустое поле в конце игнорируется."""
    path = Path(path)
    result = SpectraData()
    rows: Dict[str, List[float]] = {}
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        fields = [f.strip() for f in line.split(";")]
        name = fields[0]
        if not name:
            _warn(result, path.name, f"строка {lineno}: пустое имя")
            continue
        # пустое поле в конце строки — артефакт экспорта, отбрасывается
        values: List[float] = []
        for f in fields[1:]:
            if f == "":
                continue
            try:
                values.append(float(f.replace(",", ".")))
            except ValueError:
                _warn(result, path.name, f"строка {lineno}, поле «{f[:20]}»: не число")
        if name in rows:
            _warn(result, path.name, f"строка {lineno}: повтор имени {name}")
        rows[name] = values

    result.freqs = rows.get("REF1-DUTF", [])
    if not result.freqs and "DUTF" in rows:
        result.freqs = rows.get("DUTF", [])
    result.ref1_dut = rows.get("REF1-DUTSpec", [])
    result.ref2_dut = rows.get("REF2-DUTSpec", [])
    result.dut = rows.get("DUTSpec", [])
    result.curves = {
        "ОС1-ИС": result.ref1_dut,
        "ОС2-ИС": result.ref2_dut,
        "ИС": result.dut,
    }
    n = len(result.freqs)
    for cname, series in result.curves.items():
        if series and len(series) != n:
            _warn(result, path.name,
                  f"кривая {cname}: {len(series)} значений против сетки {n}")
    if not result.freqs:
        _warn(result, path.name, "сетка частот не найдена (строка REF1-DUTF)")
    return result


# --- DAT ---

DAT_RECORD = struct.Struct("<id")  # int32 + float64, little-endian, 12 байт


def parse_dat(path: str | Path) -> DatData:
    """Разобрать двоичный .dat: записи int32+float64, контроль кратности 12 байтам."""
    path = Path(path)
    result = DatData()
    size = path.stat().st_size
    if size % DAT_RECORD.size != 0:
        _warn(result, path.name,
              f"размер {size} не кратен {DAT_RECORD.size} байтам — хвост {size % DAT_RECORD.size} байт отброшен")
    data = path.read_bytes()
    for off in range(0, len(data) - len(data) % DAT_RECORD.size, DAT_RECORD.size):
        idx, val = DAT_RECORD.unpack_from(data, off)
        result.records.append(DatRecord(index=idx, value=val))
    if not result.records:
        _warn(result, path.name, "нет корректных записей")
    return result


# --- INF ---

INF_RECORD_SIZE = 346


def _read_str(buf: bytes, start: int, end: int) -> str:
    """Строка фиксированного поля: до первого NUL, cp1251/utf-8 с откатом."""
    chunk = buf[start:end]
    chunk = chunk.split(b"\x00", 1)[0]
    for enc in ("utf-8", "cp1251"):
        try:
            return chunk.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return chunk.decode("utf-8", errors="replace").strip()


def parse_inf(path: str | Path) -> InfFile:
    """Разобрать .inf: записи по 346 байт — даты, подписи входов (128+128), int32-поля."""
    path = Path(path)
    result = InfFile()
    data = path.read_bytes()
    if len(data) % INF_RECORD_SIZE != 0:
        _warn(result, path.name,
              f"размер {len(data)} не кратен {INF_RECORD_SIZE} — хвост игнорируется")
    for off in range(0, len(data) - len(data) % INF_RECORD_SIZE, INF_RECORD_SIZE):
        rec = data[off:off + INF_RECORD_SIZE]
        session = InfSession()
        # Разметка записи по фактическим файлам (Приложение А.4):
        # [0:19] дата-время начала; [19:147] подпись DUT (128 байт);
        # [147:275] подпись Ref1 (128 байт); [275:294] дата-время окончания;
        # хвост записи — int32-поля (смещения в .dat).
        session.start = _read_str(rec, 0, 19)
        session.dut_label = _read_str(rec, 19, 147)
        session.ref1_label = _read_str(rec, 147, 275)
        session.stop = _read_str(rec, 275, 294)
        if len(rec) >= INF_RECORD_SIZE:
            tail = rec[INF_RECORD_SIZE - 8:INF_RECORD_SIZE]
            v1, v2 = struct.unpack("<ii", tail)
            session.offset_start, session.offset_end = v1, v2
        if "00:00:00" in session.start:
            # запись-заголовок файла, а не сессия измерения (ловушка А.5.3)
            result.header = session
        else:
            result.sessions.append(session)
    if result.count == 0:
        _warn(result, path.name, "нет записей")
    return result


# --- Сверка контрольных значений (таблица 29) ---

@dataclass
class CheckReport:
    """Результат сверки с контрольными значениями таблицы 29."""

    name: str
    expected: str
    got: str
    passed: bool


def check_reference_channel(data: ChannelData,
                            count: int, first: float, sixth: float, last: float,
                            name: str = "") -> List[CheckReport]:
    """Сверить данные канала с контрольными значениями таблицы 29."""
    reports = []
    reports.append(CheckReport(f"{name} число значений", str(count), str(len(data.values)),
                               len(data.values) == count))
    for label, got, exp in (("первое", data.first(), first),
                            ("шестое", data.sixth(), sixth),
                            ("последнее", data.last(), last)):
        ok = got is not None and abs(got - exp) < 1e-9
        reports.append(CheckReport(f"{name} {label} значение", str(exp),
                                   "—" if got is None else f"{got}", ok))
    return reports


def main(path: str | Path) -> ParseResult:
    """Разобрать файл по расширению и вернуть результат подходящего парсера."""
    path = Path(path)
    suffix = path.suffix.lower()
    name = path.name.lower()
    if suffix == ".txt":
        return parse_channel_txt(path)
    if suffix == ".csv":
        return parse_spectra_csv(path)
    if suffix == ".dat":
        return parse_dat(path)
    if suffix == ".inf":
        return parse_inf(path)
    raise ValueError(f"неизвестный формат файла: {path}")
