"""Тесты парсера ch0/ch1 — этап 2, задача 1 (раздел 9.3, А.1 и А.6).

Эталонные значения — таблица 29 плана: 25 975 значений, первое,
шестое (строка без индекса — А.5.1) и последнее; плюс «мягкость»:
мусорные строки и нарушение монотонности фиксируются, но не роняют разбор.
"""
import parsers


def test_channel0_control_values(ch0_file):
    """251226ch0.txt: счёт и контрольные значения таблицы 29."""
    data = parsers.parse_channel_txt(ch0_file)
    assert data.errors == []
    assert data.warnings == []
    assert data.count == 25975
    assert data.values[0] == 83.6844          # первое
    assert data.values[5] == 0.0392271        # шестое
    assert data.values[-1] == 196.135         # последнее


def test_channel1_control_values(ch1_file):
    """251226ch1.txt: счёт и контрольные значения таблицы 29."""
    data = parsers.parse_channel_txt(ch1_file)
    assert data.errors == []
    assert data.warnings == []
    assert data.count == 25975
    assert data.values[0] == -186.628
    assert data.values[5] == 0.087482
    assert data.values[-1] == -437.410


def test_channel_sixth_line_has_no_index(ch0_file):
    """А.5.1: шестая строка — только значение; индексы остальных монотонны."""
    data = parsers.parse_channel_txt(ch0_file)
    assert data.indices[5] is None
    # строки с индексом: 0…25973 строго по возрастанию
    with_index = [i for i in data.indices if i is not None]
    assert with_index[0] == 0
    assert with_index[-1] == 25973
    assert len(with_index) == 25974
    assert all(b > a for a, b in zip(with_index, with_index[1:]))


def test_channel_garbage_line_logged_not_fatal(tmp_path):
    """Мусорная строка пропускается с предупреждением, разбор продолжается."""
    path = tmp_path / "bad.txt"
    path.write_text(
        "0 1.5\n1 2.5\nэто не отсчёт\n2 3.5\n4.25\n",
        encoding="utf-8")
    data = parsers.parse_channel_txt(path)
    assert data.count == 4
    assert data.values == [1.5, 2.5, 3.5, 4.25]
    assert len(data.warnings) == 1
    assert "строка 3" in data.warnings[0]
    assert data.errors == []


def test_channel_monotonicity_violation_warned(tmp_path):
    """Нарушение монотонности индексов — предупреждение, значения сохранены."""
    path = tmp_path / "mono.txt"
    path.write_text("0 1.0\n1 2.0\n5 3.0\n3 4.0\n", encoding="utf-8")
    data = parsers.parse_channel_txt(path)
    assert data.count == 4
    assert any("монотонности" in w for w in data.warnings)


def test_channel_empty_file_is_error(tmp_path):
    """Файл без распознанных значений — ошибка в errors, не исключение."""
    path = tmp_path / "empty.txt"
    path.write_text("только текст\n", encoding="utf-8")
    data = parsers.parse_channel_txt(path)
    assert data.count == 0
    assert data.errors
    assert "ни одного значения" in data.errors[0]
