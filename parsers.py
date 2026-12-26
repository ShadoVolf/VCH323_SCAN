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
    "dat": {"records": 8404, "rec0_index": 0,
            "rec0_value": 83.68307599079772},
    "inf": {"records": 3, "record_size": 346,
            "dat_end_offsets_23": [100788, 100848]},
}

# Семь стандартных частот таблицы значений штатного ПО (раздел 2.2 плана):
# значения спектра на них — контрольные точки vch325_spectrum_keypoints (FR-08)
STANDARD_FREQS_HZ: Tuple[float, ...] = (0.1, 1.0, 10.0, 100.0,
                                         1000.0, 10000.0, 100000.0)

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

    def keypoint(self, curve: str, f_hz: float) -> Optional[float]:
        """Значение кривой на ближайшей к f_hz частоте сетки (FR-08).

        Таблица значений штатного ПО выводится на семи стандартных
        частотах STANDARD_FREQS_HZ; сетка CSV своя, поэтому берётся
        ближайшая частота сетки (из main-ветки, слияние веток).
        """
        series = self.curves.get(curve)
        if not series or not self.grid:
            return None
        best_i, best_df = 0, float("inf")
        for i, f in enumerate(self.grid):
            if i >= len(series):
                break
            df = abs(f - f_hz)
            if df < best_df:
                best_df, best_i = df, i
        return series[best_i]

    def keypoints(self) -> List[Tuple[str, float, Optional[float]]]:
        """Контрольные точки всех кривых на семи стандартных частотах.

        Формат: (кривая, частота, уровень дБ) — запись в таблицу
        vch325_spectrum_keypoints (этап 5, задача 3).
        """
        return [(curve, f_hz, self.keypoint(curve, f_hz))
                for curve in self.curves for f_hz in STANDARD_FREQS_HZ]


@dataclass
class DatData:
    """Записи канальных отсчётов из 261225_01.dat (раздел А.3).

    records: (индекс int32, значение float64) — 12 байт на запись.
    session_breaks — номера записей (0-based), где индекс сбрасывается
    в меньшее значение (обычно в 0): начало новой сессии измерения
    (подлинный файл — сброс на записи 8399, верифицировано).
    """

    path: str
    records: List[Tuple[int, float]] = field(default_factory=list)
    session_breaks: List[int] = field(default_factory=list)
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
    """Запись из 261225_01.inf (раздел А.4, 346 байт).

    Раскладка верифицирована по подлинному файлу (слияние веток):
    маркер записи (0–3): 0x55555551 — заголовок файла, 0x55555550 —
    сессия; дата-время начала (4, текст 19 байт + пробелы до 36);
    dat_start_off — int32 (36): байтовая граница НАЧАЛА данных
    сессии в .dat (у сессии 1 и заголовка — 0); малые флаги (40–49,
    семантика не расшифрована); dat_end_off — int32 (50): байтовая
    граница КОНЦА данных сессии; подпись DUT (54, 128,
    пробелы-заполнение); подпись REF (182, 128); дата-время
    окончания (310, 19 байт + пробелы); маркер конца записи (342,
    0xAAAAAAA0). Запись с датой начала 00:00:00 — заголовок файла,
    а не сессия (А.5.3).
    """

    index: int                      # номер записи, 0-based
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    dut_label: str = ""
    ref_label: str = ""
    dat_start_off: Optional[int] = None
    dat_end_off: Optional[int] = None
    is_header: bool = False


@dataclass
class InfData:
    """Индекс сессий: записи по 346 байт (раздел А.4)."""

    path: str
    records: List[InfRecord] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


# --- Вспомогательные операции ----------------------------------------------

_DATETIME_RE = re.compile(rb"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}")
_DT_FORMAT = "%d.%m.%Y %H:%M:%S"

RECORD_DAT = struct.Struct("<id")   # int32 индекс + float64 значение = 12 байт
INF_RECORD_SIZE = 346               # раздел А.4

# Раскладка записи .inf по подлинному файлу 261225_01.inf (А.4,
# верифицировано при слиянии веток): маркер записи (0–3), дата-время
# начала (4, 26 байт с пробелами), int32 начала данных сессии в .dat
# (36), малые флаги (40–49, не расшифрованы), int32 конца данных
# сессии в .dat (50), подпись DUT (54, 128, пробелы-заполнение),
# подпись REF (182, 128), дата-время окончания (310, 26 байт с
# пробелами), маркер конца записи (342–345).
_INF_MARKER_HEADER = 0x55555551    # «QUUU» — запись-заголовок файла
_INF_MARKER_SESSION = 0x55555550   # «PUUU» — запись сессии
_INF_OFF_START = 4
_INF_OFF_DAT_START = 36
_INF_OFF_DAT_END = 50
_INF_OFF_DUT = 54
_INF_OFF_REF = 182
_INF_OFF_END = 310
_INF_OFF_TAIL = 342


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
    нием и игнорируется. Сброс индекса в меньшее значение — граница
    сессии (session_breaks, без предупреждения — подлинный файл);
    пропуск вперёд (индекс > предыдущего + 1) — предупреждение одним
    сообщением, разбор продолжается.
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
    session_breaks: List[int] = []
    jumps = 0
    previous: Optional[int] = None
    for pos, (index, value) in enumerate(
            RECORD_DAT.iter_unpack(data[:n_complete * RECORD_DAT.size])):
        records.append((index, value))
        if previous is not None:
            if index <= previous:
                session_breaks.append(pos)      # сброс — новая сессия
            elif index > previous + 1:
                jumps += 1                       # пропуск вперёд — аномалия
        previous = index

    if jumps:
        warnings.append(
            f"последовательность индексов прерывается в {jumps} записях — "
            f"ожидалось монотонное следование +1 (А.3)")
    if not records:
        errors.append("файл не содержит записей по 12 байт")
    return DatData(str(path), records, session_breaks, warnings, errors)


# --- Парсер INF и сопоставление сессий (задача 4, этап 2) --------------------

def _parse_datetime(raw: bytes) -> Optional[datetime]:
    """«25.12.2026 16:42:10» → datetime; не найдено/не разобрано → None."""
    match = _DATETIME_RE.search(raw)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(0).decode("ascii"), _DT_FORMAT)
    except ValueError:
        return None


def _cstring(record: bytes, offset: int, size: int) -> str:
    """Строка из записи .inf: до «\0», хвостовые пробелы отбрасываются.

    Подписи входов в подлинном файле дополнены пробелами до ширины
    поля (не «\0»), поэтому пробелы в конце значения игнорируются.
    """
    raw = record[offset:offset + size].split(b"\x00")[0].rstrip(b" ")
    try:
        return raw.decode("cp1251")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


def parse_inf(path) -> InfData:
    """Разбирает 261225_01.inf: записи по 346 байт (А.4).

    Раскладка — по подлинному файлу (константы _INF_OFF_* выше); даты
    ищутся сначала по стандартным смещениям, затем терпимым поиском по
    всей записи (другие версии ПО могут отличаться). Запись с датой
    начала 00:00:00 или маркером-заголовком 0x55555551 — заголовок
    файла, а не сессия (А.5.3).
    """
    data = Path(path).read_bytes()
    warnings: List[str] = []
    errors: List[str] = []

    n_records = len(data) // INF_RECORD_SIZE
    if len(data) % INF_RECORD_SIZE:
        warnings.append(
            f"размер файла {len(data)} байт не кратен {INF_RECORD_SIZE} — "
            f"лишние {len(data) % INF_RECORD_SIZE} байт игнорируются")

    records: List[InfRecord] = []
    for i in range(n_records):
        rec = data[i * INF_RECORD_SIZE:(i + 1) * INF_RECORD_SIZE]
        start = _parse_datetime(rec[_INF_OFF_START:_INF_OFF_START + 26])
        end = _parse_datetime(rec[_INF_OFF_END:_INF_OFF_END + 26])
        if start is None or end is None:
            # терпимый поиск: даты могут лежать на других смещениях
            # (другие версии ПО; таблица 28, риск 2)
            hits = list(_DATETIME_RE.finditer(rec))
            if start is None and hits:
                start = _parse_datetime(hits[0].group(0))
            if end is None and len(hits) > 1:
                end = _parse_datetime(hits[-1].group(0))
            warnings.append(
                f"запись {i + 1}: дата не найдена по стандартному "
                f"смещению — применён поиск по всей записи")
        # отсутствие даты окончания допустимо: запись-заголовок (А.5.3)
        # или незавершённая сессия измерения
        dut = _cstring(rec, _INF_OFF_DUT, 128)
        ref = _cstring(rec, _INF_OFF_REF, 128)
        dat_start_off = dat_end_off = None
        if len(rec) >= _INF_OFF_DAT_END + 4:
            dat_start_off = struct.unpack_from("<i", rec, _INF_OFF_DAT_START)[0]
            dat_end_off = struct.unpack_from("<i", rec, _INF_OFF_DAT_END)[0]
        marker = struct.unpack_from("<I", rec, 0)[0] if len(rec) >= 4 else 0
        is_header = bool(
            (start is not None and start.hour == 0 and start.minute == 0
             and start.second == 0)
            or marker == _INF_MARKER_HEADER)
        records.append(InfRecord(i, start, end, dut, ref,
                                 dat_start_off, dat_end_off, is_header))

    if not records:
        errors.append("файл не содержит записей по 346 байт")
    return InfData(str(path), records, warnings, errors)


def map_sessions_to_dat(inf: InfData, dat: DatData
                        ) -> List[Tuple[InfRecord, List[Tuple[int, float]]]]:
    """Сопоставляет сессии .inf с записями .dat (задача 4, этап 2).

    По подлинному файлу (верифицировано): пара int32 записи сессии —
    байтовые границы [dat_start_off, dat_end_off) её данных в .dat
    (сессия 1 — [0, 100 788) = записи 0–8398, сессия 2 — [100 788,
    100 848) = записи 8399–8403). Границы подтверждаются сбросом
    индексов записей .dat (сброс на записи 8399). Если прямые границы
    недостоверны, сессии идут цепочкой: начало N = конец N-1
    (первая — с нуля). Заголовок файла и сессии с границами вне .dat
    пропускаются с предупреждением в dat.warnings.
    """
    result: List[Tuple[InfRecord, List[Tuple[int, float]]]] = []
    total_bytes = len(dat.records) * RECORD_DAT.size
    begin = 0
    for record in inf.records:
        if record.is_header:
            continue                            # заголовок файла — А.5.3
        if record.dat_end_off is None:
            continue
        start_off = record.dat_start_off
        # прямые границы, если они достоверны (кратны 12, внутри файла)
        if (start_off is not None and 0 <= start_off < record.dat_end_off
                and start_off % 12 == 0
                and record.dat_end_off <= total_bytes):
            begin = start_off
        end = record.dat_end_off - record.dat_end_off % RECORD_DAT.size
        if not (0 <= begin < end <= total_bytes):
            dat.warnings.append(
                f"сессия {record.index + 1}: границы [{begin}, {end}) вне "
                f"файла .dat ({total_bytes} байт) — сессия не сопоставлена")
            continue
        result.append((record, dat.records[begin // 12:end // 12]))
        begin = end
    return result


# --- Сверка с контрольными значениями (задача 5, этап 2) --------------------

def check_control_values(ch0: ChannelData, ch1: ChannelData,
                         spec: SpectrumData, dat: DatData,
                         inf: InfData) -> List[str]:
    """Сверяет пять разобранных файлов с контрольными значениями (А.6).

    Возвращает список расхождений (пустой список — полное совпадение с
    таблицей 29). Используется эталонными тестами и пригодится при вводе в
    эксплуатацию для проверки новых файлов ПО VCH325.
    """
    problems: List[str] = []

    for channel, expected, name in ((ch0, CONTROL_VALUES["ch0"], "ch0"),
                                    (ch1, CONTROL_VALUES["ch1"], "ch1")):
        if channel.count != expected["count"]:
            problems.append(f"{name}: число значений {channel.count}, "
                            f"ожидалось {expected['count']}")
        for position, key in ((0, "first"), (5, "sixth"), (-1, "last")):
            if channel.values[position] != expected[key]:
                problems.append(f"{name}: {key} значение "
                                f"{channel.values[position]}, ожидалось "
                                f"{expected[key]}")

    csv = CONTROL_VALUES["csv"]
    if spec.grid is None:
        problems.append("csv: сетка частот отсутствует")
    else:
        if len(spec.grid) != csv["values_per_row"]:
            problems.append(f"csv: точек в сетке {len(spec.grid)}, "
                            f"ожидалось {csv['values_per_row']}")
        if spec.grid[0] != csv["f_min"]:
            problems.append(f"csv: минимум сетки {spec.grid[0]}, ожидался "
                            f"{csv['f_min']}")
        if spec.grid[-1] != csv["f_max"]:
            problems.append(f"csv: максимум сетки {spec.grid[-1]}, ожидался "
                            f"{csv['f_max']}")
    if len(spec.curves) != 3:
        problems.append(f"csv: кривых {len(spec.curves)}, ожидалось 3")
    for curve, checks in (("REF1-DUT", ("first", "last")),
                          ("REF2-DUT", ("first",)),
                          ("DUT", ("first", "last"))):
        values = spec.curves.get(curve)
        if values is None:
            problems.append(f"csv: кривая {curve} отсутствует")
            continue
        for position, key in ((0, "first"), (-1, "last")):
            if key in checks and values[position] != CONTROL_VALUES["csv"][curve][key]:
                problems.append(
                    f"csv: {curve} {key} = {values[position]}, ожидалось "
                    f"{CONTROL_VALUES['csv'][curve][key]}")

    dat_expected = CONTROL_VALUES["dat"]
    if dat.n_records != dat_expected["records"]:
        problems.append(f"dat: записей {dat.n_records}, ожидалось "
                        f"{dat_expected['records']}")
    if (not dat.records or dat.records[0][0] != dat_expected["rec0_index"]
            or dat.records[0][1] != dat_expected["rec0_value"]):
        problems.append(f"dat: запись 0 не совпадает с таблицей 29 "
                        f"(ожидалось (0; {dat_expected['rec0_value']}))")

    inf_expected = CONTROL_VALUES["inf"]
    if len(inf.records) != inf_expected["records"]:
        problems.append(f"inf: записей {len(inf.records)}, ожидалось "
                        f"{inf_expected['records']}")
    else:
        ends = [r.dat_end_off for r in inf.records[1:3]
                if r.dat_end_off is not None]
        for value in inf_expected["dat_end_offsets_23"]:
            if value not in ends:
                problems.append(f"inf: граница данных {value} не найдена "
                                f"в записях 2–3")

    return problems
