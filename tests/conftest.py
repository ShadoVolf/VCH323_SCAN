"""Каркас pytest: путь к модулям приложения.

Приложение — плоский набор модулей без пакета (раздел 5.2 плана),
поэтому корень репозитория добавляется в sys.path.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
