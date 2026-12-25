# -*- coding: utf-8 -*-
"""Юнит-тесты config_loader (Этап 1, задача 1)."""

from pathlib import Path

import pytest

from config_loader import DEFAULTS, get_bool, get_int, load_config


def test_first_run_creates_config(tmp_path: Path):
    """При первом запуске settings.cfg создаётся со всеми ключами раздела 6."""
    cfg_path = tmp_path / "settings.cfg"
    values = load_config(cfg_path)
    assert cfg_path.is_file(), "settings.cfg не создан при первом запуске"
    for key, default in DEFAULTS.items():
        assert values[key] == default, f"ключ {key} отсутствует/неверен"
    text = cfg_path.read_text(encoding="utf-8")
    assert f"database={DEFAULTS['database']}" in text
    assert "vch_window_title=" in text


def test_existing_values_preserved(tmp_path: Path):
    """Существующие значения пользователя не перезаписываются."""
    cfg_path = tmp_path / "settings.cfg"
    cfg_path.write_text("web_port=9000\ndata_dir=D:\\Data\n", encoding="utf-8")
    values = load_config(cfg_path)
    assert values["web_port"] == "9000"
    assert values["data_dir"] == "D:\\Data"
    # остальные ключи дописаны по умолчанию
    assert values["database"] == DEFAULTS["database"]


def test_missing_keys_appended(tmp_path: Path):
    """Недостающие ключи дописываются в существующий файл."""
    cfg_path = tmp_path / "settings.cfg"
    cfg_path.write_text("web_port=9000\n", encoding="utf-8")
    load_config(cfg_path)
    text = cfg_path.read_text(encoding="utf-8")
    assert "web_port=9000" in text, "пользовательское значение потеряно"
    assert "host=" in text, "недостающий ключ не дописан"
    assert "auth_session_hours=" in text


def test_get_int_and_bool():
    """Целые и булевы ключи читаются с откатом на умолчание."""
    values = {"web_port": "8000", "bad": "не число", "flag_on": "1", "flag_off": "0"}
    assert get_int(values, "web_port") == 8000
    assert get_int(values, "bad", default=7) == 7
    assert get_int({}, "absent", default=3) == 3
    assert get_bool(values, "flag_on") is True
    assert get_bool(values, "flag_off") is False
    assert get_bool({}, "absent", default=True) is True
