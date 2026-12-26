"""Таблицы результатов измерения VCH-325 — СКДО, ФШ, полные данные.

Запрошенные оператором срезы результатов (план v1.2, поверх схемы
этапа 5, таблица 19 плана):

1) vch325_skdo_results — таблица результатов СКДО: окна осреднения
   1, 10, 100 с (tau) по каналам-фильтрам ch0/ch1 и кросс-паре.
   СКДО вычисляется отклонением Алана по отсчётам каналов
   (file_watcher.allan_deviation, FR-08); кросс-СКДО — корреляционная
   оценка той же величины по двум каналам (раздел 2.1 плана:
   «кросс-СКДО — оценка того же параметра корреляционной обработкой
   двух каналов, подавляющая собственный шум каналов прибора»).
   Окно tau_s в секундах: отсчёты каналов идут с шагом 1 с (файлы
   251226ch0/ch1.txt — секундные отсчёты разности частот, А.1),
   поэтому tau_s = tau в отсчётах.

2) vch325_fsh_results — таблица фазовых шумов: уровни дБ/Гц трёх
   кривых спектра (ОС1-ИС, ОС2-ИС, ИС) на отстройках 1, 10, 100,
   1 000, 10 000, 100 000 Гц (частотный диапазон ФШ прибора —
   от 1 Гц до 100 кГц, таблица 2 плана). Значение на отстройке —
   ближайшая частота сетки CSV (SpectrumData.keypoint, FR-08).

3) vch325_measurements — полные данные измерения: полные кривые
   спектра (вся сетка частот CSV), сырые отсчёты каналов и точки
   СКДО/кросс-СКДО по всем окнам 1–1024 с одним измерением.
   Пишется всегда (не ключами full_spectra_to_db/samples_to_db,
   как vch325_spectrum_full/samples из этапа 5 — те остаются
   внутренними таблицами переноса).

Все три таблицы — в локальном резерве SQLite (NFR-03: MySQL недоступен
— данные не теряются) и переносятся в MySQL перезаписью db_sync.py /
POST /api/db/sync (INSERT IGNORE — без дублей, REPLACE — полная).
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import config_loader

logger = logging.getLogger("vch325.results")

# Срез СКДО (таблица результатов): окна осреднения 1, 10, 100 с
SKDO_RESULT_TAUS_S: Tuple[int, ...] = (1, 10, 100)

# Отстройки ФШ: 1 Гц … 100 кГц (таблица 2 плана — диапазон ФШ прибора)
FSH_OFFSETS_HZ: Tuple[float, ...] = (1.0, 10.0, 100.0, 1_000.0,
                                     10_000.0, 100_000.0)

# Все окна СКДО полной таблицы (как SKDO_TAUS file_watcher: 1, 2, 3,
# 4, 6, 8, … 1024 отсчёта — единая лог-сетка)
ALL_TAUS_S: Tuple[int, ...] = tuple(dict.fromkeys(
    max(1, int(round(2 ** (x / 2)))) for x in range(0, 21)))


def _ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def allan_cross_deviation(values_a: List[float],
                          values_b: List[float],
                          taus: Tuple[int, ...]) -> List[Optional[float]]:
    """Кросс-СКДО: корреляционная оценка по двум каналам (раздел 2.1).

    Классический cross-Allan: по средним блоков обоих каналов
    sigma_cross(tau) = sqrt( | mean((dA_i * dB_i))| / 2 ), где dA, dB —
    разности соседних средних блоков. На независимых каналах шум
    подавляется (~ к нулю), на коррелированных — совпадает с обычной
    СКДО. Возвращает None для окон с меньше двумя полными блоками.
    """
    import numpy as np
    a = np.asarray(values_a, dtype=float)
    b = np.asarray(values_b, dtype=float)
    n = min(len(a), len(b))
    result: List[Optional[float]] = []
    for tau in taus:
        blocks = n // tau
        if blocks < 2:
            result.append(None)
            continue
        ma = a[: blocks * tau].reshape(blocks, tau).mean(axis=1)
        mb = b[: blocks * tau].reshape(blocks, tau).mean(axis=1)
        da = ma[1:] - ma[:-1]
        db = mb[1:] - mb[:-1]
        cross = float((da * db).mean()) / 2.0
        result.append(float(abs(cross) ** 0.5))
    return result


# --- Строки таблиц результатов ------------------------------------------------

def skdo_result_rows(session_id: Optional[int], ch0: List[float],
                     ch1: List[float],
                     taus: Tuple[int, ...] = SKDO_RESULT_TAUS_S
                     ) -> List[Tuple]:
    """Строки vch325_skdo_results: СКДО и кросс-СКДО по фильтрам.

    Фильтры-каналы: ch0, ch1 (каждый — свой вход, таблица значений
    штатного ПО), cross — кросс-пара каналов (кросс-СКДО). Окна
    осреднения 1/10/100 с; None (мало отсчётов) пропускается.
    """
    from file_watcher import allan_deviation
    ts = _ts()
    rows: List[Tuple] = []
    for name, values in (("ch0", ch0), ("ch1", ch1)):
        sigma = allan_deviation(values, taus)
        rows += [(session_id, ts, name, tau, v)
                 for tau, v in zip(taus, sigma) if v is not None]
    cross = allan_cross_deviation(ch0, ch1, taus)
    rows += [(session_id, ts, "cross", tau, v)
             for tau, v in zip(taus, cross) if v is not None]
    return rows


def fsh_result_rows(session_id: Optional[int],
                    spectrum) -> List[Tuple]:
    """Строки vch325_fsh_results: ФШ дБ/Гц на шести отстройках.

    spectrum — SpectrumData (parsers): значение кривой на отстройке —
    ближайшая частота сетки CSV (keypoint, FR-08); кривые REF1-DUT
    (ОС1-ИС), REF2-DUT (ОС2-ИС), DUT (ИС).
    """
    ts = _ts()
    rows: List[Tuple] = []
    for curve in spectrum.curves:
        for offset in FSH_OFFSETS_HZ:
            level = spectrum.keypoint(curve, offset)
            if level is not None:
                rows.append((session_id, ts, curve, offset, level))
    return rows


def measurement_rows(session_id: Optional[int], ch0: List[float],
                     ch1: List[float], spectrum=None,
                     taus: Tuple[int, ...] = ALL_TAUS_S
                     ) -> List[Tuple[Optional[int], str, str, float, float]]:
    """Строки vch325_measurements: полные данные измерения.

    Каждый ряд — точка (kind, label, x, y): spectrum — полная кривая
    спектра (вся сетка CSV, дБ/Гц); sample — сырой отсчёт канала
    (x — индекс, y — значение); skdo — СКДО/кросс-СКДО по всем окнам
    (x — окно с, y — отклонение). Пишется всегда: таблица полной
    записи поверх ключей full_spectra_to_db/samples_to_db этапа 5.
    """
    from file_watcher import allan_deviation
    ts = _ts()
    rows: List[Tuple[Optional[int], str, str, float, float]] = []
    if spectrum is not None and spectrum.grid:
        for curve, levels in spectrum.curves.items():
            for f, v in zip(spectrum.grid, levels):
                rows.append((session_id, ts, "spectrum", curve,
                             float(f), float(v)))
    for name, values in (("ch0", ch0), ("ch1", ch1)):
        for i, v in enumerate(values):
            rows.append((session_id, ts, "sample", name, float(i),
                         float(v)))
    sigma0 = allan_deviation(ch0, taus)
    rows += [(session_id, ts, "skdo", "ch0", float(t), v)
             for t, v in zip(taus, sigma0) if v is not None]
    sigma1 = allan_deviation(ch1, taus)
    rows += [(session_id, ts, "skdo", "ch1", float(t), v)
             for t, v in zip(taus, sigma1) if v is not None]
    cross = allan_cross_deviation(ch0, ch1, taus)
    rows += [(session_id, ts, "skdo", "cross", float(t), v)
             for t, v in zip(taus, cross) if v is not None]
    return rows
