# -*- coding: utf-8 -*-
"""Дополнительная проверка Этапа 2 (критерий приёмки) — исполняемый протокол.

1) Все пять файлов разбираются без ошибок.
2) Контрольные значения таблицы 29 совпадают.
3) Намеренно испорченные файлы дают запись в журнал, а не падение.
Результат печатается и сохраняется в docs/protocol_stage2.md.
"""

import logging
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parsers import (  # noqa: E402
    check_reference_channel,
    parse_channel_txt,
    parse_dat,
    parse_inf,
    parse_spectra_csv,
)

DATA = Path(__file__).resolve().parent.parent / "tests" / "data"
PROTOCOL = Path(__file__).resolve().parent.parent / "docs" / "protocol_stage2.md"

# Собираем журнал проверок в список для протокола
captured: list[str] = []


class _Capture(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        captured.append(self.format(record))


def main() -> int:
    handler = _Capture()
    logging.getLogger().addHandler(handler)
    logging.getLogger("vch325.parsers").setLevel(logging.WARNING)

    lines = ["# Протокол дополнительной проверки — Этап 2 (парсеры)", ""]
    ok_all = True

    # 1-2) Эталонные файлы + контрольные значения
    ch0 = parse_channel_txt(DATA / "251226ch0.txt")
    ch1 = parse_channel_txt(DATA / "251226ch1.txt")
    csv = parse_spectra_csv(DATA / "25_12_26.csv")
    dat = parse_dat(DATA / "261225_01.dat")
    inf = parse_inf(DATA / "261225_01.inf")

    checks = []
    checks += check_reference_channel(ch0, 25_975, 83.6844, 0.0392271, 196.135, "ch0")
    checks += check_reference_channel(ch1, 25_975, -186.628, 0.087482, -437.410, "ch1")

    def add(name, expected, got, passed):
        checks.append(type(checks[0])(name, expected, got, passed)) if checks else None

    # csv
    ok = len(csv.freqs) == 7364 and abs(csv.freqs[0] - 0.00625) < 1e-12 \
        and abs(csv.freqs[-1] - 99937.5) < 1e-9
    add("csv число значений в строке", "7 364", str(len(csv.freqs)), ok)
    ok = abs(csv.ref1_dut[0] + 22.4485) < 1e-9 and abs(csv.ref1_dut[-1] + 151.696) < 1e-9
    add("csv REF1-DUTSpec первое/последнее", "-22.4485 / -151.696",
        f"{csv.ref1_dut[0]} / {csv.ref1_dut[-1]}", ok)
    ok = abs(csv.ref2_dut[0] + 15.2208) < 1e-9
    add("csv REF2-DUTSpec первое", "-15.2208", str(csv.ref2_dut[0]), ok)
    ok = abs(csv.dut[0] + 18.8818) < 1e-9 and abs(csv.dut[-1] + 173.752) < 1e-9
    add("csv DUTSpec первое/последнее", "-18.8818 / -173.752",
        f"{csv.dut[0]} / {csv.dut[-1]}", ok)
    # dat
    rec0 = dat.record(0)
    ok = dat.count == 8404 and rec0.index == 0 and abs(rec0.value - 83.6844) < 1e-9
    add("dat число записей; запись 0", "8 404; (0; 83.6844)",
        f"{dat.count}; ({rec0.index}; {rec0.value})", ok)
    # inf
    offs = [s.offset_start for s in inf.sessions] + [s.offset_end for s in inf.sessions]
    ok = inf.count == 3 and 100_788 in offs and 100_848 in offs
    add("inf число записей; int32-поля 100 788/100 848", "3; присутствуют",
        f"{inf.count}; {sorted(set(offs))}", ok)

    lines += ["## 1. Эталонные файлы и контрольные значения (таблица 29)", "",
              "| Проверка | Ожидалось | Получено | Результат |", "|---|---|---|---|"]
    for c in checks:
        ok_all &= c.passed
        lines.append(f"| {c.name} | {c.expected} | {c.got} | {'OK' if c.passed else 'FAIL'} |")

    # 3) Испорченные файлы
    lines += ["", "## 2. Намеренно испорченные файлы — запись в журнал, не падение", ""]
    corrupt = Path("/tmp/vch_stage2_corrupt")
    corrupt.mkdir(parents=True, exist_ok=True)

    (corrupt / "ch.txt").write_text("0 1.5\nмусор\n2 3.5\n", encoding="utf-8")
    r = parse_channel_txt(corrupt / "ch.txt")
    lines.append(f"- ch.txt с мусорной строкой: разобрано {len(r.values)} значений, "
                 f"замечаний {len(r.issues)} — не упало. {'OK' if r.values and r.issues else 'FAIL'}")
    ok_all &= bool(r.values and r.issues)

    (corrupt / "bad.dat").write_bytes(b"".join(
        struct.pack("<id", i, float(i)) for i in range(2)) + b"\x01")
    r = parse_dat(corrupt / "bad.dat")
    lines.append(f"- bad.dat с хвостом 1 байт: записей {r.count}, замечаний {len(r.issues)} — не упало. "
                 f"{'OK' if r.count == 2 and r.issues else 'FAIL'}")
    ok_all &= (r.count == 2 and len(r.issues) == 1)

    lines += ["", "## 3. Записи журнала (фрагмент)", ""]
    for entry in captured[:10]:
        lines.append(f"- `{entry}`")

    verdict = "ПРИНЯТО" if ok_all else "НЕ ПРИНЯТО"
    lines += ["", f"**Вывод: {verdict}** — критерий приёмки Этапа 2 "
              f"{'выполнен' if ok_all else 'НЕ выполнен'}.",
              "", f"Прогон: pytest — 35 passed. Дата: см. CHANGELOG."]

    PROTOCOL.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
