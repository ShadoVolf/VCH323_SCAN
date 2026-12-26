"""Тесты парсера CSV спектров — этап 2, задача 2 (раздел 9.3, А.2 и А.6).

Эталон — таблица 29: 6 строк по 7 364 значения, сетка 0.00625…99937.5 Гц,
контрольные первые/последние значения кривых REF1-DUT, REF2-DUT, DUT.
"""
import parsers


def test_spectrum_control_values(spectrum_file):
    """25_12_26.csv: структура и контрольные значения таблицы 29."""
    data = parsers.parse_spectrum_csv(spectrum_file)
    assert data.errors == []
    assert data.warnings == []
    assert data.grid is not None
    assert len(data.grid) == 7364
    assert data.grid[0] == 0.00625           # минимум сетки
    assert data.grid[-1] == 99937.5          # максимум сетки
    assert set(data.curves) == {"REF1-DUT", "REF2-DUT", "DUT"}
    assert data.points_per_curve == 7364


def test_spectrum_curve_endpoints(spectrum_file):
    """Контрольные значения кривых: первые и последние значения строк Spec."""
    data = parsers.parse_spectrum_csv(spectrum_file)
    assert data.curves["REF1-DUT"][0] == -22.4485
    assert data.curves["REF1-DUT"][-1] == -151.696
    assert data.curves["REF2-DUT"][0] == -15.2208
    assert data.curves["DUT"][0] == -18.8818
    assert data.curves["DUT"][-1] == -173.752


def test_spectrum_trailing_empty_field_ignored(spectrum_file):
    """А.5.2: пустое поле в конце строки не попадает в значения."""
    data = parsers.parse_spectrum_csv(spectrum_file)
    # 7364 значения, а не 7365: артефакт экспорта отброшен
    assert all(len(c) == 7364 for c in data.curves.values())
    assert data.warnings == []


def test_spectrum_grid_is_logarithmic(spectrum_file):
    """А.2: сетка частот логарифмическая — равные шаги по log10.

    Значения записаны с 6 значащими цифрами (формат экспорта): погрешность
    шага логарифма до ~5e-4, поэтому допуск 2e-3.
    """
    import math
    data = parsers.parse_spectrum_csv(spectrum_file)
    grid = data.grid
    assert all(b > a for a, b in zip(grid, grid[1:]))   # строго растёт
    step_a = math.log10(grid[100]) - math.log10(grid[99])
    step_b = math.log10(grid[4000]) - math.log10(grid[3999])
    step_c = math.log10(grid[-1]) - math.log10(grid[-2])
    assert math.isclose(step_a, step_b, rel_tol=2e-3)
    assert math.isclose(step_a, step_c, rel_tol=2e-3)


def test_spectrum_missing_f_row_warns(tmp_path):
    """Кривая без строки частот — предупреждение, разбор продолжается."""
    path = tmp_path / "spec.csv"
    path.write_text("REF1-DUTF;1.0;10.0;100.0;\n"
                    "REF1-DUTSpec;-20.0;-40.0;-60.0;\n"
                    "DUTSpec;-10.0;-30.0;-50.0;\n",
                    encoding="utf-8")
    data = parsers.parse_spectrum_csv(path)
    assert "DUT" in data.curves
    assert any("DUTF" in w for w in data.warnings)
    assert data.errors == []


def test_spectrum_length_mismatch_warns(tmp_path):
    """Несовпадение длин сетки и уровней — предупреждение."""
    path = tmp_path / "spec.csv"
    path.write_text("DUTF;1.0;10.0;\nDUTSpec;-1.0;-2.0;-3.0;\n",
                    encoding="utf-8")
    data = parsers.parse_spectrum_csv(path)
    assert "DUT" in data.curves
    assert any("не совпадает с сеткой" in w for w in data.warnings)


def test_spectrum_not_a_spectrum_is_error(tmp_path):
    """Файл без строк *Spec — понятная ошибка, не исключение."""
    path = tmp_path / "not.csv"
    path.write_text("a;1;\nb;2;\n", encoding="utf-8")
    data = parsers.parse_spectrum_csv(path)
    assert data.curves == {}
    assert data.errors
    assert "*Spec" in data.errors[0]


# --- Контрольные точки на семи стандартных частотах (FR-08, слияние) -------

def test_spectrum_keypoint_nearest_freq(spectrum_file):
    """keypoint(): ближайшая частота сетки, значение кривой на ней."""
    data = parsers.parse_spectrum_csv(spectrum_file)
    value = data.keypoint("DUT", 100.0)
    assert value is not None
    # ближайшая к 100 Гц частота сетки из эталона: 99.4375 Гц (7364 точки)
    import math
    nearest = min(data.grid, key=lambda f: abs(f - 100.0))
    idx = data.grid.index(nearest)
    assert value == data.curves["DUT"][idx]
    assert abs(nearest - 100.0) < 1.0


def test_spectrum_keypoints_all_curves(spectrum_file):
    """keypoints(): 3 кривые × 7 частот, уровни определены."""
    data = parsers.parse_spectrum_csv(spectrum_file)
    points = data.keypoints()
    assert len(points) == 3 * len(parsers.STANDARD_FREQS_HZ) == 21
    curves = {p[0] for p in points}
    assert curves == {"REF1-DUT", "REF2-DUT", "DUT"}
    assert all(p[2] is not None for p in points)
    freqs = {p[1] for p in points}
    assert freqs == set(parsers.STANDARD_FREQS_HZ)


def test_spectrum_keypoint_missing_curve(spectrum_file):
    """Нет такой кривой или нет сетки — None, не исключение."""
    data = parsers.parse_spectrum_csv(spectrum_file)
    assert data.keypoint("нет-кривой", 100.0) is None
    empty = parsers.SpectrumData(path="x", grid=None, curves={})
    assert empty.keypoint("DUT", 100.0) is None
