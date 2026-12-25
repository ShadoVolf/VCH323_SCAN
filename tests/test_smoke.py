"""Пример-тест каркаса pytest — этап 0, задача 4 (раздел 9.1 плана).

Проходит в пустом окружении: не требует MySQL, Windows и настроек —
проверяет только структуру репозитория по дереву раздела 5.2 и
таблицу 8 (стек зависимостей).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Модули из дерева раздела 5.2
MODULES = (
    "webapp", "scheduler", "vch_control", "screen_grab", "file_watcher",
    "parsers", "plots", "db", "auth", "config_loader",
)

# Каталоги из дерева раздела 5.2
DIRS = ("static", "templates", "tests", "tools", "docs")

# Стек из таблицы 8 плана
STACK = (
    "fastapi", "uvicorn", "jinja2", "pywinauto", "pillow", "watchdog",
    "matplotlib", "mysql-connector-python", "pyinstaller", "pytest",
)


def test_project_modules_exist():
    """Все модули дерева раздела 5.2 присутствуют."""
    for name in MODULES:
        assert (ROOT / f"{name}.py").is_file(), f"отсутствует {name}.py"


def test_project_dirs_exist():
    """Каталоги дерева раздела 5.2 присутствуют."""
    for name in DIRS:
        assert (ROOT / name).is_dir(), f"отсутствует каталог {name}/"


def test_pyinstaller_spec_exists():
    """Заготовка спецификации PyInstaller на месте (этап 10)."""
    assert (ROOT / "vch325_web.spec").is_file()


def test_requirements_cover_stack():
    """requirements.txt фиксирует стек из таблицы 8 плана."""
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for dep in STACK:
        assert dep in text, f"нет зависимости: {dep}"
