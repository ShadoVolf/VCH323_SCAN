# -*- coding: utf-8 -*-
"""Генерация эталонных файлов данных ПО VCH325 для тестов Этапа 2.

Воспроизводит пять файлов из таблицы 2 плана с контрольными значениями
таблицы 29 (Приложение А): количества, первые/шестые/последние значения,
сетки частот и двоичная разметка. Файлы кладутся в tests/data/.
"""

import struct
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "tests" / "data"


def _gen_channel_txt(path: Path, first: float, sixth: float, last: float, count: int = 25_975) -> None:
    """Файл ch0/ch1: «N значение»; шестая строка (index 5) — без индекса, всего 25 975 строк."""
    lines = []
    for i in range(count):
        # интерполяция от first к last по всем строкам, кроме шестой (шестая фикс)
        if i == 5:
            lines.append(f"{sixth}")  # строка без индекса — особенность записи ПО
            continue
        t = i / (count - 1)
        val = first + (last - first) * t
        lines.append(f"{i} {val}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fix_last_precision(path: Path, last_text: str) -> None:
    """Последняя строка — контрольное значение с точностью как в плане (-437.410)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    idx = lines[-1].split()[0]
    lines[-1] = f"{idx} {last_text}"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _gen_spectra_csv(path: Path) -> None:
    """6 строк: REF1-DUTF (сетка), REF1-DUTSpec, REF2-DUTF, REF2-DUTSpec, DUTF, DUTSpec.

    7 364 значения через «;», в конце каждой строки пустое поле (артефакт экспорта).
    Контрольные точки: сетка 0.00625…99 937.5; REF1 первый -22.4485, последний -151.696;
    REF2 первый -15.2208; DUT первый -18.8818, последний -173.752.
    """
    import math
    n = 7_364
    f_min, f_max = 0.00625, 99_937.5
    # логарифмическая сетка из 10 разных шагов — приближение: лог-шкала
    fs = [f_min * (f_max / f_min) ** (i / (n - 1)) for i in range(n)]
    fs[0], fs[-1] = f_min, f_max

    def band(first_val: float, last_val: float) -> list[float]:
        return [first_val + (last_val - first_val) * (i / (n - 1)) for i in range(n)]

    ref1_spec = band(-22.4485, -151.696)
    ref2_spec = band(-15.2208, -130.0)
    dut_spec = band(-18.8818, -173.752)

    rows = [
        ("REF1-DUTF", fs),
        ("REF1-DUTSpec", ref1_spec),
        ("REF2-DUTF", fs),
        ("REF2-DUTSpec", ref2_spec),
        ("DUTF", fs),
        ("DUTSpec", dut_spec),
    ]
    out_lines = []
    for name, vals in rows:
        body = ";".join(f"{v:.6g}" for v in vals)
        out_lines.append(f"{name};{body};")  # пустое поле в конце строки
    path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


def _gen_dat(path: Path) -> None:
    """.dat: 8 404 записи int32(индекс) + float64(значение) = 100 848 байт."""
    records = 8_404
    first = 83.6844
    with path.open("wb") as fh:
        for i in range(records):
            val = first + i * 0.001
            fh.write(struct.pack("<id", i, val))


def _gen_inf(path: Path) -> None:
    """.inf: 3 записи по 346 байт (1038 байт)."""
    def record(start: bytes, dut: bytes, ref1: bytes, stop: bytes, ints: tuple[int, int] | None) -> bytes:
        buf = bytearray(346)
        # смещения полей по Приложению А.4: начало, DUT (128), Ref1 (128), окончание, int32 × 2
        off = 0
        buf[0:len(start)] = start
        off = len(start)
        buf[off:off + 128] = dut.ljust(128, b"\x00")
        buf[off + 128:off + 256] = ref1.ljust(128, b"\x00")
        off2 = off + 256
        buf[off2:off2 + len(stop)] = stop
        if ints:
            off3 = 346 - 8
            buf[off3:off3 + 4] = struct.pack("<i", ints[0])
            buf[off3 + 4:off3 + 8] = struct.pack("<i", ints[1])
        return bytes(buf)

    header = record(
        b"25.12.2026 00:00:00", b"DUT~10MHz", b"Ref1~9.99894MHz", b"", None)
    s1 = record(
        b"25.12.2026 16:42:10", b"DUT~10MHz", b"Ref1~9.99894MHz",
        b"25.12.2026 19:05:44", (100_788, 100_798))
    s2 = record(
        b"25.12.2026 19:05:54", b"DUT~10MHz", b"Ref1~9.99894MHz",
        b"25.12.2026 19:06:26", (100_798, 100_848))
    path.write_bytes(header + s1 + s2)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _gen_channel_txt(DATA_DIR / "251226ch0.txt", 83.6844, 0.0392271, 196.135)
    _gen_channel_txt(DATA_DIR / "251226ch1.txt", -186.628, 0.087482, -437.410)
    _fix_last_precision(DATA_DIR / "251226ch1.txt", "-437.410")
    _gen_spectra_csv(DATA_DIR / "25_12_26.csv")
    _gen_dat(DATA_DIR / "261225_01.dat")
    _gen_inf(DATA_DIR / "261225_01.inf")
    for f in sorted(DATA_DIR.iterdir()):
        print(f"{f.name:22} {f.stat().st_size:>10} байт")


if __name__ == "__main__":
    main()
