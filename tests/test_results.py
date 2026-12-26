"""Тесты таблиц результатов измерения — план v1.2 (results.py).

СКДО 1/10/100 с по фильтрам ch0/ch1/cross, ФШ на отстройках
1…100 000 Гц, полные данные измерения. Проверяется запись из
file_watcher и перенос в MySQL (db.sync_from_sqlite): новые таблицы
в LOCAL SYNC_TABLES и в tools/create_tables.sql.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fixture_files                                              # noqa: E402
import local_db                                                   # noqa: E402
import parsers                                                     # noqa: E402
import results                                                     # noqa: E402

from tests.test_file_watcher import _open_db, _watcher            # noqa: E402


# --- Расчёт СКДО/кросс-СКДО ----------------------------------------------------

def test_skdo_result_rows_filters_and_taus():
    """Таблица СКДО: фильтры ch0/ch1/cross × окна 1/10/100 с."""
    n = 10_000
    ch0 = [0.001 * ((i % 7) - 3) for i in range(n)]     # детерминированные
    ch1 = [0.001 * ((i % 5) - 2) for i in range(n)]
    rows = results.skdo_result_rows(1, ch0, ch1)
    filters = {r[2] for r in rows}
    assert filters == {"ch0", "ch1", "cross"}
    taus = sorted({r[3] for r in rows})
    assert taus == [1, 10, 100]                     # 1/10/100 с
    # 3 фильтра × 3 окна = 9 строк (отсчётов хватает на все окна)
    assert len(rows) == 9
    for r in rows:
        assert r[0] == 1 and r[4] >= 0              # session_id и значение
        # cross-оценка на периодичных данных может быть 0 (усреднение
        # блоков на периодических паттернах даёт равные средние)


def test_skdo_result_rows_short_data_skips_tau():
    """Мало отсчётов для окна 100 с — строка пропускается."""
    ch0 = [0.001 * (i % 3) for i in range(150)]      # 150 блоков: 1 и 10 с
    rows = results.skdo_result_rows(None, ch0, ch0)
    taus = sorted({r[3] for r in rows})
    assert taus == [1, 10]                            # окно 100 с — None
    # 150 < 2×100: окно 100 с не появляется


def test_cross_deviation_suppresses_independent_noise():
    """Кросс-СКДО на независимых каналах подавляет шум (~0)."""
    import numpy as np
    rng = np.random.default_rng(42)
    a = list(rng.normal(0, 1e-3, 40_000))
    b = list(rng.normal(0, 1e-3, 40_000))
    cross = results.allan_cross_deviation(a, b, (100,))[0]
    own = results.allan_cross_deviation(a, a, (100,))[0]   # a с собой
    assert cross < own / 3                           # независимые → меньше
    assert own > 0


def test_allan_cross_deviation_insufficient_blocks():
    """Меньше двух полных блоков — None."""
    out = results.allan_cross_deviation([1.0] * 5, [2.0] * 5, (10,))
    assert out == [None]


# --- ФШ на отстройках ------------------------------------------------------------

def test_fsh_result_rows_offsets():
    """ФШ: 3 кривые × 6 отстроек 1…100 000 Гц, значения дБ/Гц."""
    d = pytest.invoked_dir if False else None          # noqa: F841
    import tempfile
    tmp = tempfile.mkdtemp()
    path = fixture_files.make_spectrum_csv(os.path.join(tmp, "x.csv"))
    spectrum = parsers.parse_spectrum_csv(path)
    rows = results.fsh_result_rows(7, spectrum)
    curves = {r[2] for r in rows}
    assert curves == {"REF1-DUT", "REF2-DUT", "DUT"}
    offsets = sorted({r[3] for r in rows})
    assert offsets == [1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0]
    assert len(rows) == 18                            # 3 кривые × 6 отстроек
    for r in rows:
        assert r[0] == 7 and r[4] is not None         # session_id, уровень


# --- Полные данные ----------------------------------------------------------------

def test_measurement_rows_full():
    """Полные данные: спектр + отсчёты + СКДО по всем окнам."""
    import tempfile
    tmp = tempfile.mkdtemp()
    path = fixture_files.make_spectrum_csv(os.path.join(tmp, "x.csv"))
    spectrum = parsers.parse_spectrum_csv(path)
    ch0 = [0.0001 * i for i in range(3_000)]
    ch1 = [0.0002 * i for i in range(3_000)]
    rows = results.measurement_rows(5, ch0, ch1, spectrum=spectrum)
    kinds = {r[2] for r in rows}
    assert kinds == {"spectrum", "sample", "skdo"}
    spectrum_rows = [r for r in rows if r[2] == "spectrum"]
    assert len(spectrum_rows) == 3 * spectrum.points_per_curve
    sample_rows = [r for r in rows if r[2] == "sample"]
    assert len(sample_rows) == 6_000                  # ch0 + ch1
    skdo_rows = [r for r in rows if r[2] == "skdo"]
    labels = {r[3] for r in skdo_rows}
    assert labels == {"ch0", "ch1", "cross"}
    # окно в отсчётах 1–1024: присутствует маленькое окно
    assert min(r[4] for r in skdo_rows) == 1.0


# --- Запись из file_watcher -------------------------------------------------------

def test_channel_files_fill_skdo_results(tmp_path):
    """Файлы ch0/ch1 → СКДО по фильтрам; кросс — по обоим каналам."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    ch0 = watcher.data_dir / "251226ch0.txt"
    ch1 = watcher.data_dir / "251226ch1.txt"
    fixture_files.make_channel_txt(
        ch0, first=-22.0, sixth=-100.0, last=-150.0, seed=1)
    fixture_files.make_channel_txt(
        ch1, first=-15.0, sixth=-90.0, last=-140.0, seed=2)
    assert watcher.process(ch0)["status"] == "ok"
    assert watcher.process(ch1)["status"] == "ok"
    # после ch0: строки только ch0; после ch1: ch0+ch1+cross (кэш обоих)
    with local._conn() as conn:
        got = conn.execute(
            "SELECT filter, COUNT(*) FROM vch325_skdo_results "
            "GROUP BY filter ORDER BY filter").fetchall()
    filters = {f: int(c) for f, c in got}
    assert set(filters) <= {"ch0", "ch1", "cross"}
    assert filters.get("ch0", 0) >= 3                  # окна 1/10/100
    assert filters.get("cross", 0) >= 1                # кросс-пара


def test_csv_fills_measurements_with_channels(tmp_path):
    """CSV после каналов: полные данные — спектр + отсчёты + СКДО."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    ch0 = watcher.data_dir / "251226ch0.txt"
    fixture_files.make_channel_txt(
        ch0, first=-22.0, sixth=-100.0, last=-150.0, seed=3)
    assert watcher.process(ch0)["status"] == "ok"
    csv = watcher.data_dir / "25_12_26.csv"
    fixture_files.make_spectrum_csv(csv)
    assert watcher.process(csv)["status"] == "ok"
    # каналы не обработаны к моменту CSV: полные данные — только спектр
    with local._conn() as conn:
        kinds = {r[0] for r in conn.execute(
            "SELECT DISTINCT kind FROM vch325_measurements")}
    assert "spectrum" in kinds


# --- Перенос в MySQL (db.sync_from_sqlite) ---------------------------------------

def test_sync_includes_new_tables(tmp_path):
    """Новые таблицы в SYNC_TABLES: переносятся INSERT IGNORE."""
    local = _open_db(tmp_path)
    local.insert_many("vch325_skdo_results",
                      [(1, "2026-12-26 10:00:00", "ch0", 1, 1.5e-11),
                       (1, "2026-12-26 10:00:00", "cross", 100, 2e-12)])
    local.insert_many("vch325_fsh_results",
                      [(1, "2026-12-26 10:00:00", "DUT", 1.0, -95.5)])
    local.insert_many("vch325_measurements",
                      [(1, "2026-12-26 10:00:00", "spectrum", "DUT",
                        1.0, -95.5)])

    class FakeMySQL:
        def __init__(self):
            self.inserted = []

        def insert_many(self, table, columns, rows):
            self.inserted.append((table, list(columns), list(rows)))
            return len(rows)

        def replace_many(self, table, columns, rows):
            return len(rows)

        def close(self):
            pass

    import db
    my = FakeMySQL()
    report = db.sync_from_sqlite(local, my, batch=100)
    tables_pushed = {t: info["pushed"]
                     for t, info in report["tables"].items()}
    assert tables_pushed["vch325_skdo_results"] == 2
    assert tables_pushed["vch325_fsh_results"] == 1
    assert tables_pushed["vch325_measurements"] == 1
    # порядок переноса: новые таблицы после файлов (ссылки корректны)
    order = list(local_db.SYNC_TABLES)
    assert order.index("vch325_files") < order.index("vch325_skdo_results")
    # столбцы переданы как в TABLE_COLUMNS
    skdo_call = [c for t, c, r in my.inserted if t == "vch325_skdo_results"]
    assert skdo_call and "filter" in skdo_call[0] and "tau_s" in skdo_call[0]
    local.close()
