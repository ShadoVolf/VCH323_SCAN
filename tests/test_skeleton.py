# -*- coding: utf-8 -*-
"""Демонстрационный тест каркаса (Этап 0, задача 4).

Проверяет, что pytest развёрнут, окружение живое и структура репозитория
соответствует разделу 5.2 плана разработки. Заменяется реальными тестами
на последующих этапах.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Структура репозитория по разделу 5.2 плана
EXPECTED_FILES = [
    "webapp.py",
    "scheduler.py",
    "vch_control.py",
    "screen_grab.py",
    "file_watcher.py",
    "parsers.py",
    "plots.py",
    "db.py",
    "auth.py",
    "config_loader.py",
    "requirements.txt",
]

EXPECTED_DIRS = ["static", "templates", "tests", "tools", "docs"]


def test_repo_skeleton_matches_plan():
    """Структура репозитория совпадает с разделом 5.2 плана."""
    for name in EXPECTED_FILES:
        assert (REPO_ROOT / name).is_file(), f"отсутствует файл {name}"
    for name in EXPECTED_DIRS:
        assert (REPO_ROOT / name).is_dir(), f"отсутствует каталог {name}"


def test_environment_alive():
    """Окружение живое: арифметика и кодировка работают."""
    assert 2 + 2 == 4
    assert "СКДО".upper() == "СКДО"
