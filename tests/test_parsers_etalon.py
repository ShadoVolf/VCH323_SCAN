"""Эталонные испытания пяти парсеров — этап 2, задача 6 (приёмка этапа).

Критерии приёмки раздела 9.3:
1. Все пять файлов разбираются без ошибок; контрольные значения
   таблицы 29 совпадают (check_control_values).
2. Производительность NFR-04: разбор CSV (6 строк по 7 364 значения) —
   не более 5 с.
3. Намеренно испорченные файлы дают запись в warnings/errors,
   а не исключение (А.5 — «мягкие» парсеры).
"""
import struct
import time

import parsers


def test_all_five_files_parse_clean(ch0_file, ch1_file, spectrum_file,
                                    dat_file, inf_file):
    """Пять файлов — без ошибок, без предупреждений, контроль совпадает."""
    ch0 = parsers.parse_channel_txt(ch0_file)
    ch1 = parsers.parse_channel_txt(ch1_file)
    spec = parsers.parse_spectrum_csv(spectrum_file)
    dat = parsers.parse_dat(dat_file)
    inf = parsers.parse_inf(inf_file)
    for parsed in (ch0, ch1, spec, dat, inf):
        assert parsed.errors == []
        assert parsed.warnings == []
    assert parsers.check_control_values(ch0, ch1, spec, dat, inf) == []


def test_csv_parse_time_nfr04(spectrum_file):
    """NFR-04: разбор CSV (6 × 7364 значений) укладывается в 5 секунд."""
    started = time.perf_counter()
    data = parsers.parse_spectrum_csv(spectrum_file)
    elapsed = time.perf_counter() - started
    assert data.points_per_curve == 7364
    assert elapsed < 5.0


def test_channel_parse_time_nfr04(ch0_file, ch1_file):
    """Отсчёты каналов (по 25 975 строк) разбираются заметно быстрее 5 с."""
    started = time.perf_counter()
    for path in (ch0_file, ch1_file):
        data = parsers.parse_channel_txt(path)
        assert data.count == 25975
    assert (time.perf_counter() - started) < 5.0


# --- Намеренно испорченные файлы: журнал, а не падение -----------------------

def _parse_all_parsers(path):
    """Все пять парсеров на одном и том же мусорном файле — без исключений."""
    return (parsers.parse_channel_txt(path),
            parsers.parse_spectrum_csv(path),
            parsers.parse_dat(path),
            parsers.parse_inf(path))


def test_garbage_text_file(tmp_path):
    """Текстовый мусор: каждый парсер отвечает диагностикой, не падением."""
    path = tmp_path / "garbage.txt"
    path.write_text("не отсчёт\n;;;\nмусор\n", encoding="utf-8")
    ch, spec, dat, inf = _parse_all_parsers(path)
    assert ch.errors                       # txt-парсер: значений нет
    assert spec.errors                     # csv-парсер: строк *Spec нет
    # dat-парсер терпимо берёт целые 12-байтовые записи из мусора
    assert dat.n_records == 2
    assert dat.warnings
    assert inf.errors                      # inf-парсер: записей нет


def test_random_binary_garbage(tmp_path):
    """Двоичный мусор: разбор не бросает исключений ни одним парсером."""
    blob = bytes(range(256)) * 5            # 1280 байт псевдослучайного мусора
    path = tmp_path / "garbage.dat"
    path.write_bytes(blob)
    ch, spec, dat, inf = _parse_all_parsers(path)
    # dat: 1280 байт = 106 записей + 8 лишних байт — работает с предупреждением
    assert dat.n_records == 106
    assert dat.warnings
    # inf: 1280 / 346 = 3 записи — терпимый разбор мусора
    assert len(inf.records) == 3


def test_empty_files(tmp_path):
    """Пустые файлы: ошибка в errors, исключений нет."""
    for name, parser in (("ch0.txt", parsers.parse_channel_txt),
                         ("spec.csv", parsers.parse_spectrum_csv),
                         ("data.dat", parsers.parse_dat),
                         ("data.inf", parsers.parse_inf)):
        path = tmp_path / name
        path.write_bytes(b"")
        data = parser(path)
        assert data.errors, f"{name}: ожидалась ошибка для пустого файла"


def test_txt_with_undecodable_bytes(tmp_path):
    """Потерянная кодировка: замена символов с предупреждением, не падение."""
    path = tmp_path / "bad-encoding.txt"
    path.write_bytes(b"0 1.5\n\xff\xfe\x81\x40 2.5\n2 3.5\n")
    data = parsers.parse_channel_txt(path)
    assert data.count >= 2                  # распознанные строки сохранены
    assert data.warnings                    # есть запись о декодировании


def test_dat_with_stray_tail_and_bad_index(tmp_path):
    """Хвост + разрыв индексов: два предупреждения, записи целы."""
    blob = b"".join(struct.pack("<id", i, float(i))
                    for i in (0, 1, 2, 7, 8)) + b"\x99"
    path = tmp_path / "mixed.dat"
    path.write_bytes(blob)
    data = parsers.parse_dat(path)
    assert data.n_records == 5
    assert any("не кратен" in w for w in data.warnings)
    assert any("прерывается" in w for w in data.warnings)
