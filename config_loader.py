# -*- coding: utf-8 -*-
"""Чтение/создание settings.cfg и автодополнение недостающих ключей (Этап 1, задача 1).

Модуль повторяет поведение config_loader.py из TCH2200: файл лежит рядом с
исполняемым модулем; при первом запуске создаётся со всеми ключами и
значениями по умолчанию из раздела 6 плана, при последующих запусках
недостающие ключи дописываются, существующие значения не трогаются.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger("vch325.config")

CONFIG_PATH = Path(__file__).resolve().parent / "settings.cfg"

# Значения по умолчанию — раздел 6 плана (ключи и порядок совпадают).
DEFAULTS: Dict[str, str] = {
    # Подключение к MySQL
    "host": "указать_хост",
    "port": "3306",
    "user": "указать_пользователя",
    "password": "указать_пароль",
    "database": "vch325",
    "charset": "cp1251",
    # Веб-интерфейс
    "web_enabled": "1",
    "web_host": "0.0.0.0",
    "web_port": "8000",
    # Штатная программа VCH325 (автоматизация окна)
    "vch_window_title": "Программа компаратора-анализатора фазового",
    "vch_btn_start": "Старт",
    "vch_btn_stop": "Остановить",
    "vch_click_pause_ms": "300",
    "vch_state_poll_s": "2",
    # Пути
    "data_dir": r"C:\VCH325\Data",
    "screens_dir": r".\screens",
    "archive_dir": r".\archive",
    # Планировщик
    "default_mode": "single",
    "default_measure_s": "3600",
    "default_pause_s": "0",
    "snapshot_interval_s": "600",
    "screenshot_interval_s": "60",
    # Запись в базу данных
    "full_spectra_to_db": "0",
    "samples_to_db": "0",
    "cleanup_retention_days": "90",
    # Авторизация
    "auth_users_table": "пользователи",
    "auth_roles_table": "users_roles_id",
    "auth_admin_role": "Администратор",
    "auth_operator_role": "Оператор",
    "auth_session_hours": "12",
    "auth_default_admin_password": "сменить_при_первом_входе",
}

INT_KEYS = {
    "port", "web_enabled", "web_port", "vch_click_pause_ms", "vch_state_poll_s",
    "default_measure_s", "default_pause_s", "snapshot_interval_s",
    "screenshot_interval_s", "full_spectra_to_db", "samples_to_db",
    "cleanup_retention_days", "auth_session_hours",
}


def _parse_flat_file(path: Path) -> Dict[str, str]:
    """Разобрать плоский файл «ключ=значение» с комментариями «#» и пустыми строками."""
    values: Dict[str, str] = {}
    text = path.read_text(encoding="utf-8-sig")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def _write_config(path: Path, values: Dict[str, str]) -> None:
    """Записать полный settings.cfg в формате раздела 6 (плоский «ключ=значение»)."""
    lines = ["# Подключение к MySQL (тот же сервер, что у TCH2200)"]
    lines += [f"{k}={values.get(k, DEFAULTS[k])}" for k in
              ("host", "port", "user", "password", "database", "charset")]

    groups = [
        ("Веб-интерфейс", ("web_enabled", "web_host", "web_port")),
        ("Штатная программа VCH325 (автоматизация окна)",
         ("vch_window_title", "vch_btn_start", "vch_btn_stop",
          "vch_click_pause_ms", "vch_state_poll_s")),
        ("Пути", ("data_dir", "screens_dir", "archive_dir")),
        ("Планировщик (умолчания; переопределяются кнопками веб-интерфейса)",
         ("default_mode", "default_measure_s", "default_pause_s",
          "snapshot_interval_s", "screenshot_interval_s")),
        ("Запись в базу данных",
         ("full_spectra_to_db", "samples_to_db", "cleanup_retention_days")),
        ("Авторизация (как в TCH2200)",
         ("auth_users_table", "auth_roles_table", "auth_admin_role",
          "auth_operator_role", "auth_session_hours", "auth_default_admin_password")),
    ]
    covered = {"host", "port", "user", "password", "database", "charset"}
    body: list[str] = []
    for title, keys in groups:
        covered.update(keys)
        body.append(f"\n# {title}")
        body.extend(keys)
    body.extend(k for k in DEFAULTS if k not in covered)

    for key in body:
        if key.startswith("\n#"):
            lines.append(key)
        else:
            lines.append(f"{key}={values.get(key, DEFAULTS[key])}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_config(path: str | Path = CONFIG_PATH, *, write_missing: bool = True) -> Dict[str, str]:
    """Прочитать settings.cfg; создать файл при отсутствии и дописать недостающие ключи.

    Возвращает словарь «ключ -> значение» (значения строками, как в файле).
    Существующие значения пользователя не перезаписываются.
    """
    path = Path(path)
    existed = path.is_file()
    stored: Dict[str, str] = {}
    if existed:
        stored = _parse_flat_file(path)
    values: Dict[str, str] = dict(DEFAULTS)
    values.update(stored)

    missing = [k for k in DEFAULTS if k not in stored]
    if write_missing and (not existed or missing):
        _write_config(path, values)
        if not existed:
            logger.info("Создан settings.cfg со всеми ключами по умолчанию: %s", path)
        else:
            logger.info("В settings.cfg дописаны недостающие ключи: %s", ", ".join(missing))
    return values


def get_int(values: Dict[str, str], key: str, *, default: int = 0) -> int:
    """Безопасно прочитать целый ключ конфигурации с откатом на default."""
    try:
        return int(str(values.get(key, default)).strip())
    except (TypeError, ValueError):
        logger.warning("Ключ %s=%r не является целым — использую %s", key, values.get(key), default)
        return default


def get_bool(values: Dict[str, str], key: str, *, default: bool = False) -> bool:
    """Прочитать ключ-переключатель (1/0, true/false, да/нет)."""
    raw = str(values.get(key, "")).strip().lower()
    if raw in {"1", "true", "да", "yes", "on"}:
        return True
    if raw in {"0", "false", "нет", "no", "off"}:
        return False
    return default


def as_typed(values: Dict[str, str]) -> Dict[str, Any]:
    """Типизированное представление конфигурации для приложения."""
    result: Dict[str, Any] = dict(values)
    for key in INT_KEYS:
        if key in result:
            result[key] = get_int(values, key, default=int(DEFAULTS.get(key, "0")))
    return result


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config()
    print(f"settings.cfg: {CONFIG_PATH}")
    for k, v in cfg.items():
        print(f"{k}={v}")
