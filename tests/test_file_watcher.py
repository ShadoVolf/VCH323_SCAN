"""Тесты мониторинга папки данных — этап 5 (раздел 9.6, таблица 19).

Дозревание, разбор парсерами этапа 2, запись в резерв (keypoints, СКДО,
метаданные сессий), журнал vch325_files без дублей, архив и устойчивость
к частичной записи — на временных каталогах без Windows.
"""
import time
from pathlib import Path

import local_db
import file_watcher
import fixture_files


def _watcher(tmp_path: Path, local: local_db.LocalDB, **over) -> file_watcher.FileWatcher:
    settings = {"data_dir": str(tmp_path / "data"),
                "archive_dir": str(tmp_path / "archive"),
                "file_stable_s": "0",
                "samples_to_db": "0", "full_spectra_to_db": "0"}
    settings.update({k: str(v) for k, v in over.items()})
    return file_watcher.FileWatcher(settings, local=local, poll_s=0.05)


def _open_db(tmp_path: Path) -> local_db.LocalDB:
    return local_db.open_local_db(
        {"sqlite_enabled": "1", "sqlite_path": str(tmp_path / "local.db")})


# --- Классификация форматов (задача 1) ---------------------------------------

def test_classify_five_formats():
    assert file_watcher.classify("251226ch0.txt") == "ch0"
    assert file_watcher.classify("251226CH1.TXT") == "ch1"
    assert file_watcher.classify("25_12_26.csv") == "csv"
    assert file_watcher.classify("261225_01.dat") == "dat"
    assert file_watcher.classify("261225_01.inf") == "inf"
    assert file_watcher.classify("прочее.txt") is None
    assert file_watcher.classify("readme.md") is None


# --- Дозревание (задача 2) и устойчивость к частичной записи (задача 6) ------

def test_partial_write_waits_until_stable(tmp_path):
    """Файл дозревает только после стабилизации размера (задачи 2 и 6)."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local, file_stable_s=0.3)
    data_dir = watcher.data_dir
    data_dir.mkdir(parents=True)
    target = data_dir / "261225_01.inf"
    blob = bytearray(fixture_files.make_inf(tmp_path / "tmp.inf").read_bytes())
    # частичная запись: половина файла
    target.write_bytes(blob[:500])
    watcher._scan()
    watcher._matured()
    time.sleep(0.1)
    # файл «растёт» — размер меняется, дозревание сбрасывается
    target.write_bytes(blob[:900])
    watcher._scan()
    assert watcher._matured() == []
    # запись завершена и размер стабилен — дозрел
    target.write_bytes(bytes(blob))
    watcher._scan()
    result = []
    deadline = time.time() + 2.0
    while time.time() < deadline:
        result = watcher._matured()
        if result:
            break
        time.sleep(0.05)
    assert result == [str(target)]


def test_maturation_latency_within_5s(tmp_path):
    """Критерий приёмки: обработка не позднее 5 с после дозревания."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local, file_stable_s=0.2)
    watcher.data_dir.mkdir(parents=True)
    watcher.start()
    started = time.time()
    (watcher.data_dir / "261225_01.inf").write_bytes(
        fixture_files.make_inf(tmp_path / "tmp.inf").read_bytes())
    deadline = time.time() + 7.0
    while not watcher.processed and time.time() < deadline:
        time.sleep(0.05)
    watcher.stop()
    assert watcher.processed, "файл не обработан"
    elapsed = time.time() - started
    assert elapsed < 5.0 + watcher.stable_s + 1.0   # дозревание + такт + запас
    assert watcher.processed[0]["status"] == "ok"


# --- Разбор и запись (задача 3) ------------------------------------------------

def test_csv_written_as_keypoints(tmp_path):
    """CSV: keypoints 21 строка + ФШ 18 + полные данные (v1.2)."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    csv = watcher.data_dir / "25_12_26.csv"
    fixture_files.make_spectrum_csv(csv)
    result = watcher.process(csv)
    assert result["status"] == "ok"
    assert local.count("vch325_spectrum_keypoints") == 21
    assert local.count("vch325_spectrum_full") == 0     # по умолчанию выкл.
    # v1.2 — таблицы результатов: ФШ 3 кривые × 6 отстроек, полная
    # таблица: 3 кривые × 7 364 точки спектра
    assert local.count("vch325_fsh_results") == 18
    assert local.count("vch325_measurements") == 3 * 7364
    with local._conn() as conn:
        row = conn.execute("SELECT curve, f_hz, level_db FROM "
                           "vch325_spectrum_keypoints LIMIT 1").fetchone()
    assert row["curve"] in ("REF1-DUT", "REF2-DUT", "DUT")
    assert 0.1 <= row["f_hz"] <= 100000.0


def test_csv_full_curves_only_when_enabled(tmp_path):
    """full_spectra_to_db=1 — полные кривые (3 × 7364 строки) в резерве."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local, full_spectra_to_db=1)
    watcher.data_dir.mkdir(parents=True)
    csv = watcher.data_dir / "25_12_26.csv"
    fixture_files.make_spectrum_csv(csv)
    watcher.process(csv)
    assert local.count("vch325_spectrum_full") == 3 * 7364


def test_channel_written_as_skdo_points(tmp_path):
    """ch0: СКДО (отклонение Алана) — в vch325_skdo_points; отсчёты выкл."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    ch0 = watcher.data_dir / "251226ch0.txt"
    fixture_files.make_channel_txt(
        ch0, first=fixture_files.CH0["first"],
        sixth=fixture_files.CH0["sixth"], last=fixture_files.CH0["last"])
    result = watcher.process(ch0)
    assert result["status"] == "ok"
    points = local.count("vch325_skdo_points")
    assert points >= 15                       # лог-сетка окон
    assert local.count("vch325_samples") == 0  # samples_to_db=0 по умолчанию
    with local._conn() as conn:
        rows = conn.execute(
            "SELECT kind, curve, tau_s, value FROM vch325_skdo_points "
            "ORDER BY tau_s LIMIT 3").fetchall()
    assert all(r["kind"] == "skdo" and r["curve"] == "ch0" for r in rows)
    assert all(r["value"] is not None and r["value"] >= 0 for r in rows)
    assert rows[0]["tau_s"] == 1


def test_samples_written_when_enabled(tmp_path):
    """samples_to_db=1 — сырые отсчёты канала пишутся (25 975 строк)."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local, samples_to_db=1)
    watcher.data_dir.mkdir(parents=True)
    ch1 = watcher.data_dir / "251226ch1.txt"
    fixture_files.make_channel_txt(
        ch1, first=fixture_files.CH1["first"],
        sixth=fixture_files.CH1["sixth"], last=fixture_files.CH1["last"])
    watcher.process(ch1)
    assert local.count("vch325_samples") == 25975


def test_inf_written_as_sessions(tmp_path):
    """INF: две сессии — в vch325_sessions (метаданные, задача 3)."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    inf = watcher.data_dir / "261225_01.inf"
    fixture_files.make_inf(inf)
    result = watcher.process(inf)
    assert result["status"] == "ok"
    assert result["rows"] == 2
    with local._conn() as conn:
        rows = conn.execute(
            "SELECT started_at, stopped_at, note FROM vch325_sessions "
            "ORDER BY id").fetchall()
    assert len(rows) == 2
    assert rows[0]["started_at"].startswith("2026-12-25 16:42:10")
    assert rows[1]["stopped_at"].startswith("2026-12-25 19:06:26")
    assert "DUT~10MHz" in rows[0]["note"]


def test_dat_session_breaks_logged(tmp_path):
    """DAT: сбросы индекса (границы сессий) попадают в журнал событий."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    dat = watcher.data_dir / "261225_01.dat"
    fixture_files.make_dat(dat)
    watcher.process(dat)
    events = local.recent_events(20)
    assert any("сбросы индекса" in e["message"] for e in events)


# --- Журнал и дубли (задача 4) --------------------------------------------------

def test_journal_and_no_duplicates(tmp_path):
    """vch325_files: строка журнала; повтор — дубль, без новых строк."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    csv = watcher.data_dir / "25_12_26.csv"
    fixture_files.make_spectrum_csv(csv)
    first = watcher.process(csv)
    assert first["status"] == "ok"
    assert local.count("vch325_files") == 1
    assert local.count("vch325_spectrum_keypoints") == 21
    # повторная обработка того же файла — дубль
    second = watcher.process(csv)
    assert second["status"] == "duplicate"
    assert local.count("vch325_files") == 1
    assert local.count("vch325_spectrum_keypoints") == 21


def test_dedup_survives_restart(tmp_path):
    """Перезапуск: журнал из базы — файл не обрабатывается повторно."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    csv = watcher.data_dir / "25_12_26.csv"
    fixture_files.make_spectrum_csv(csv)
    watcher.process(csv)
    # «перезапуск» — новый экземпляр с той же базой
    watcher2 = _watcher(tmp_path, local)
    result = watcher2.process(csv)
    assert result["status"] == "duplicate"
    assert local.count("vch325_files") == 1


# --- Архив (задача 5) -----------------------------------------------------------

def test_archived_copy_keeps_structure(tmp_path):
    """Разобранный файл копируется в archive_dir; оригинал остаётся."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    sub = watcher.data_dir / "2026-12" / "25_12_26.csv"
    sub.parent.mkdir(parents=True)
    fixture_files.make_spectrum_csv(sub)
    result = watcher.process(sub)
    archived = Path(str(result["archived"]))
    assert archived.is_file()
    assert archived.parent == watcher.archive_dir / "2026-12"
    assert sub.is_file()                              # оригинал не удаляется


# --- Устойчивость (задача 6) ------------------------------------------------------

def test_garbage_file_recorded_not_raised(tmp_path):
    """Мусорный файл: статус error, события в журнале, мониторинг жив."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local)
    watcher.data_dir.mkdir(parents=True)
    bad = watcher.data_dir / "25_12_26.csv"
    bad.write_text("мусор не csv", encoding="utf-8")
    result = watcher.process(bad)
    assert result["status"] == "error"
    assert watcher.errors == 1
    assert local.count("vch325_files") == 1
    events = local.recent_events(10)
    assert any(e["level"] == "ERROR" for e in events)


# --- СКДО: математика отклонения Алана --------------------------------------------

def test_allan_deviation_known_series():
    """Чередующиеся +1/-1: sigma(1) = sqrt(2); нули — sigma = 0."""
    values = [1.0, -1.0] * 100
    skdo = file_watcher.allan_deviation(values, (1, 2, 4))
    assert abs(skdo[0] - 2 ** 0.5) < 1e-9            # классический результат
    assert skdo[1] is not None and skdo[1] < skdo[0]  # осреднение сглаживает
    zeros = file_watcher.allan_deviation([0.0] * 100, (1, 10))
    assert zeros[0] == 0.0
    assert file_watcher.allan_deviation([1.0], (1,))[0] is None


# --- Наблюдение watchdog (задача 1, интеграционно) ---------------------------------

def test_watchdog_observer_detects_new_file(tmp_path):
    """watchdog замечает созданный файл; цикл обрабатывает его (задача 1)."""
    local = _open_db(tmp_path)
    watcher = _watcher(tmp_path, local, file_stable_s=0.1)
    watcher.data_dir.mkdir(parents=True)
    watcher.start()
    try:
        (watcher.data_dir / "25_12_26.csv").write_text(
            "x;1;\n", encoding="utf-8")          # любое содержимое
        deadline = time.time() + 6.0
        while not watcher.processed and time.time() < deadline:
            time.sleep(0.05)
        assert watcher.processed, "watchdog/цикл не увидели файл"
    finally:
        watcher.stop()


# --- Папки наблюдения: .dat и .txt в разных директориях -----------------------

def test_effective_watch_dirs_separate_and_fallback():
    """dat_dir и txt_dir заданы — две папки; пустые — общая data_dir."""
    settings = {"data_dir": r"C:\VCH325\Data",
                 "dat_dir": r"D:\DAT", "txt_dir": r"E:\TXT"}
    dirs = file_watcher.effective_watch_dirs(settings)
    assert [label for label, _ in dirs] == ["dat", "txt"]
    # пустые ключи — обе директории склеиваются в data_dir («data»)
    legacy = file_watcher.effective_watch_dirs(
        {"data_dir": r"C:\VCH325\Data"})
    assert len(legacy) == 1
    assert legacy[0][0] == "data"
    # один ключ задан: data_dir для .dat, txt_dir для каналов
    mixed = file_watcher.effective_watch_dirs(
        {"data_dir": r"C:\VCH325\Data", "txt_dir": r"E:\TXT"})
    assert {label for label, _ in mixed} == {"data", "txt"}


def test_watcher_scans_dat_and_txt_dirs(tmp_path):
    """Файлы из обеих директорий отслеживаются сканированием (задача 1)."""
    dat_dir = tmp_path / "dat"
    txt_dir = tmp_path / "txt"
    dat_dir.mkdir()
    txt_dir.mkdir()
    (dat_dir / "261225_01.dat").write_bytes(b"\x00" * 24)
    (txt_dir / "251226ch0.txt").write_text("1 1.0\n")
    watcher = file_watcher.FileWatcher(
        {"data_dir": str(tmp_path / "data"), "dat_dir": str(dat_dir),
         "txt_dir": str(txt_dir), "archive_dir": str(tmp_path / "archive"),
         "file_stable_s": "0"}, local=None)
    assert {label for label, _ in watcher.watch_dirs} == {"dat", "txt"}
    watcher._scan()
    tracked_names = {Path(p).name for p in watcher._tracked}
    assert "261225_01.dat" in tracked_names
    assert "251226ch0.txt" in tracked_names


def test_archive_keeps_dir_labels(tmp_path):
    """Архив: файлы из dat_dir/txt_dir лежат в подпапках dat/ и txt/."""
    dat_dir = tmp_path / "dat"
    txt_dir = tmp_path / "txt"
    dat_dir.mkdir()
    txt_dir.mkdir()
    dat_file = dat_dir / "261225_01.dat"
    dat_file.write_bytes(b"\x00" * 24)
    txt_file = txt_dir / "251226ch0.txt"
    txt_file.write_text("0 1.0\n2 2.0\n")
    watcher = file_watcher.FileWatcher(
        {"data_dir": str(tmp_path / "data"), "dat_dir": str(dat_dir),
         "txt_dir": str(txt_dir), "archive_dir": str(tmp_path / "archive"),
         "file_stable_s": "0"}, local=_open_db(tmp_path))
    watcher.process(dat_file)
    watcher.process(txt_file)
    archived_dat = tmp_path / "archive" / "dat" / "261225_01.dat"
    archived_txt = tmp_path / "archive" / "txt" / "251226ch0.txt"
    assert archived_dat.is_file()
    assert archived_txt.is_file()


# --- Переименование файлов перед стартом замера (rotate_files_on_start) ------

def test_rotate_data_files_renames_with_time_suffix(tmp_path):
    """Файлы данных переименовываются с суффиксом времени; формат узнаваем."""
    dat_dir = tmp_path / "dat"
    txt_dir = tmp_path / "txt"
    dat_dir.mkdir()
    txt_dir.mkdir()
    (dat_dir / "261225_01.dat").write_bytes(b"\x00" * 24)
    (dat_dir / "261225_01.inf").write_text("header\n")
    (dat_dir / "25_12_26.csv").write_text("x;1;\n")
    (txt_dir / "251226ch0.txt").write_text("1 1.0\n")
    (txt_dir / "прочее.txt").write_text("не файл данных\n")   # не переименуется
    from datetime import datetime
    renamed = file_watcher.rotate_data_files(
        {"data_dir": str(tmp_path / "data"), "dat_dir": str(dat_dir),
         "txt_dir": str(txt_dir)},
        now=datetime(2026, 12, 27, 15, 30, 4))
    assert len(renamed) == 4
    new_names = {item["name"] for item in renamed}
    assert "261225_01_20261227_153004.dat" in new_names
    assert "251226ch0_20261227_153004.txt" in new_names
    # прежние имена исчезли, новые существуют
    assert not (dat_dir / "261225_01.dat").exists()
    assert (dat_dir / "261225_01_20261227_153004.dat").is_file()
    # посторонний файл не тронут
    assert (txt_dir / "прочее.txt").is_file()
    # формат переименованных файлов по-прежнему распознаётся (classify)
    for item in renamed:
        assert file_watcher.classify(item["name"]) is not None


def test_rotate_data_files_collision_gets_counter(tmp_path):
    """Коллизия имён — счётчик _1 в суффиксе."""
    dat_dir = tmp_path / "dat"
    dat_dir.mkdir()
    (dat_dir / "261225_01.dat").write_bytes(b"\x00" * 24)
    (dat_dir / "261225_01_20261227_153004.dat").write_bytes(b"\x00" * 24)
    from datetime import datetime
    renamed = file_watcher.rotate_data_files(
        {"data_dir": str(dat_dir)},
        now=datetime(2026, 12, 27, 15, 30, 4))
    # оба файла ротируются; коллизия у первого уходит в счётчик _1
    names = {item["name"] for item in renamed}
    assert "261225_01_20261227_153004_1.dat" in names
    assert (dat_dir / "261225_01_20261227_153004_1.dat").is_file()
    assert not (dat_dir / "261225_01.dat").exists()


def test_rotate_data_files_missing_dirs_do_not_raise(tmp_path):
    """Несуществующие папки — пустой результат без исключения (NFR-03)."""
    settings = {"data_dir": str(tmp_path / "nope"),
                "dat_dir": str(tmp_path / "dat-missing")}
    assert file_watcher.rotate_data_files(settings) == []


def test_rotate_data_files_twice_gives_new_names(tmp_path):
    """Повторная ротация переименовывает снова — данные не смешиваются."""
    dat_dir = tmp_path / "dat"
    dat_dir.mkdir()
    (dat_dir / "261225_01.dat").write_bytes(b"\x00" * 24)
    from datetime import datetime
    first = file_watcher.rotate_data_files(
        {"data_dir": str(dat_dir)}, now=datetime(2026, 12, 27, 15, 30, 0))
    second = file_watcher.rotate_data_files(
        {"data_dir": str(dat_dir)}, now=datetime(2026, 12, 27, 15, 31, 0))
    assert first[0]["name"] != second[0]["name"]
    # остаётся один файл с последним (свежим) именем
    files = list(dat_dir.glob("*.dat"))
    assert len(files) == 1
    assert files[0].name == second[0]["name"]


def test_matured_channels_before_csv(tmp_path):
    """Порядок дозревших: каналы ch0/ch1 раньше CSV (кэши для таблиц v1.2)."""
    watcher = _watcher(tmp_path, _open_db(tmp_path))
    watcher.data_dir.mkdir(parents=True)
    for name in ("25_12_26.csv", "251226ch1.txt", "251226ch0.txt",
                 "261225_01.dat"):
        (watcher.data_dir / name).write_text("x\n")
    for name in ("25_12_26.csv", "251226ch1.txt", "251226ch0.txt",
                 "261225_01.dat"):
        watcher.note_event(str(watcher.data_dir / name))
    watcher._tracked = {str(watcher.data_dir / n): (2, 0.0, 0.0)
                         for n in ("25_12_26.csv", "251226ch1.txt",
                                   "251226ch0.txt", "261225_01.dat")}
    ready = watcher._matured()
    names = [Path(p).name for p in ready]
    assert names.index("251226ch0.txt") < names.index("25_12_26.csv")
    assert names.index("251226ch1.txt") < names.index("25_12_26.csv")
    assert names.index("25_12_26.csv") < names.index("261225_01.dat")
