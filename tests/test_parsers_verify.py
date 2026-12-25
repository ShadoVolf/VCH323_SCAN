"""Тесты сверки с контрольными значениями — этап 2, задача 5 (А.6).

check_control_values сравнивает пять разобранных файлов с таблицей 29;
эталонные фикстуры должны давать пустой список расхождений, испорченные
значения — конкретные формулировки проблем.
"""
import parsers


def _parse_all(ch0_file, ch1_file, spectrum_file, dat_file, inf_file):
    return (parsers.parse_channel_txt(ch0_file),
            parsers.parse_channel_txt(ch1_file),
            parsers.parse_spectrum_csv(spectrum_file),
            parsers.parse_dat(dat_file),
            parsers.parse_inf(inf_file))


def test_etalon_files_match_control_values(
        ch0_file, ch1_file, spectrum_file, dat_file, inf_file):
    """Пять эталонных файлов — ни одного расхождения с таблицей 29."""
    problems = parsers.check_control_values(*_parse_all(
        ch0_file, ch1_file, spectrum_file, dat_file, inf_file))
    assert problems == []


def test_mismatched_value_reported(ch0_file, ch1_file, spectrum_file,
                                   dat_file, inf_file):
    """Испорченное значение канала попадает в список расхождений."""
    ch0 = parsers.parse_channel_txt(ch0_file)
    ch0.values[0] = 99.999                    # вместо 83.6844
    ch1 = parsers.parse_channel_txt(ch1_file)
    spec = parsers.parse_spectrum_csv(spectrum_file)
    dat = parsers.parse_dat(dat_file)
    inf = parsers.parse_inf(inf_file)
    problems = parsers.check_control_values(ch0, ch1, spec, dat, inf)
    assert len(problems) == 1
    assert "ch0" in problems[0]
    assert "83.6844" in problems[0]


def test_multiple_mismatches_all_reported(ch0_file, ch1_file,
                                          spectrum_file, dat_file, inf_file):
    """Каждое расхождение — отдельная строка с файлом и ожиданием."""
    ch0 = parsers.parse_channel_txt(ch0_file)
    ch0.values[-1] = 1.0                      # вместо 196.135
    ch1 = parsers.parse_channel_txt(ch1_file)
    ch1.values[5] = 2.0                       # вместо 0.087482
    spec = parsers.parse_spectrum_csv(spectrum_file)
    spec.curves["DUT"][0] = 3.0               # вместо -18.8818
    dat = parsers.parse_dat(dat_file)
    dat.records = dat.records[:-1]            # 8403 вместо 8404
    inf = parsers.parse_inf(inf_file)
    inf.records = inf.records[1:]             # 2 записи вместо 3
    problems = parsers.check_control_values(ch0, ch1, spec, dat, inf)
    assert len(problems) == 5                  # по одному на каждое искажение
    assert any("ch0" in p and "last" in p for p in problems)
    assert any("ch1" in p for p in problems)
    assert any("DUT" in p for p in problems)
    assert any("dat" in p for p in problems)
    assert any("inf" in p for p in problems)
