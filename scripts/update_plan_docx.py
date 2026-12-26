# -*- coding: utf-8 -*-
"""Обновление отметок [ ] -> [x] в docx-плане (этапы 0–3).

Правки в word/document.xml: в таблицах задач этапов 0, 1, 2, 3 и в сводной
таблице 13 отметки меняются на [x]. Правка только ячеек «Отметка».
"""

import re
import shutil
import zipfile
from pathlib import Path

DOCX = Path(__file__).resolve().parent.parent / "docs" / "План_разработки_VCH325-WEB.docx"


def cell_pattern(label: str) -> str:
    """Ячейка «[ ]» рядом с текстом задачи/этапа в XML: <w:t>…label…</w:t> … <w:t>[ ]</w:t>.

    В document.xml ячейки таблицы идут последовательными <w:t>: текст задачи,
    затем отметка. Паттерн: текст задачи, потом (сквозь XML-теги) ближайший [ ].
    """
    return label, re.compile(re.escape(label) + r"(<[^>]+>|[^<]){0,400}?" + re.escape("[ ]"), re.DOTALL)


def main() -> int:
    z = zipfile.ZipFile(DOCX)
    doc = z.read("word/document.xml").decode("utf-8")

    # Точечные замены: задачи этапов 0–3 и сводная таблица 13
    targets = [
        # Этап 0 (таблица 14)
        "Создать репозиторий и ветку разработки, оформить .gitignore",
        "Зафиксировать requirements.txt с зависимостями из таблицы 8",
        "Создать пустые модули согласно дереву проекта",
        "Развернуть каркас pytest и пример-тест",
        "Настроить запуск тестов одной командой",
        # Этап 1 (таблица 15)
        "Реализовать config_loader.py: чтение settings.cfg",
        "Реализовать журналирование: консоль + файл с ротацией",
        "Создать webapp.py: FastAPI + uvicorn",
        "Обеспечить запуск без MySQL",
        "Добавить режим отладки --no-background",
        # Этап 2 (таблица 16)
        "Парсер ch0/ch1: строки «N значение»",
        "Парсер CSV: 6 строк через «;»",
        "Парсер DAT: записи int32 + float64 по 12 байт",
        "Парсер INF: 346-байтовые записи",
        "Объекты результатов (сессия, кривые, отсчёты)",
        "Юнит-тесты на приложенных файлах",
        # Этап 3 (таблица 17)
        "Поиск окна по части заголовка из settings.cfg",
        "Клик по кнопкам «Старт» и «Остановить» по подписи",
        "Чтение текста состояния «Измерение: запущено N с»",
        "Обработка состояний: окно свёрнуто, перекрыто",
        "Захват изображения окна как основа для screen_grab",
        "Протокол ручных испытаний на машине с ПО VCH325",
        # Сводная таблица 13
        "Каркас репозитория и среды|Структура проекта, pytest",
        "Каркас приложения и конфигурация|webapp.py + settings.cfg",
        "Парсеры пяти форматов данных|parsers.py + тесты",
        "Управление окном ПО VCH325|vch_control.py",
    ]

    replaced = 0
    missed = []
    for t in targets:
        if "|" in t:  # сводная таблица 13: Этап|артефакт
            left, right = t.split("|")
            pattern = re.compile(
                re.escape(left) + r"(<[^>]+>|[^<]){0,200}?" + re.escape(right)
                + r"(<[^>]+>|[^<]){0,200}?" + re.escape("[ ]"), re.DOTALL)
        else:
            pattern = re.compile(
                re.escape(t) + r"(<[^>]+>|[^<]){0,400}?" + re.escape("[ ]"), re.DOTALL)
        doc, n = pattern.subn(lambda m: m.group(0).replace("[ ]", "[x]"), doc, count=1)
        if n:
            replaced += 1
        else:
            missed.append(t)

    print(f"заменено: {replaced}/{len(targets)}")
    if missed:
        print("не найдено:", missed)

    # Перепаковать docx
    tmp = DOCX.with_suffix(".docx.tmp")
    with zipfile.ZipFile(DOCX) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "word/document.xml":
                data = doc.encode("utf-8")
            zout.writestr(item, data)
    shutil.move(tmp, DOCX)
    print(f"обновлён: {DOCX}")

    # Проверка
    z2 = zipfile.ZipFile(DOCX)
    text2 = re.sub(r"<[^>]+>", "", z2.read("word/document.xml").decode("utf-8"))
    print(f"[x] в тексте: {text2.count('[x]')} (ожидалось ~28), [ ] осталось: {text2.count('[ ]')}")
    return 0 if replaced == len(targets) else 1


if __name__ == "__main__":
    raise SystemExit(main())
