"""Тесты config_loader — этап 1, задача 1 (раздел 9.2 плана).

Не требуют MySQL, Windows и сети: все файлы создаются в tmp_path.
"""
import config_loader


def test_first_run_creates_file_with_all_keys(tmp_path):
    """При первом запуске settings.cfg создаётся со всеми ключами раздела 6."""
    path = tmp_path / "settings.cfg"
    cfg = config_loader.load_settings(str(path))
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert "# Подключение к MySQL" in text
    for key in config_loader.DEFAULTS:
        assert f"{key}=" in text, f"в файле нет ключа {key}"
        assert key in cfg
    assert len(config_loader.DEFAULTS) == 42  # раздел 6 (v1.1 + этапы 4–6 + dat/txt и срезы): + sqlite_*, screenshot_ocr, file_stable_s, scheduler_autostart, scheduler_tick_s, dat_dir, txt_dir, measurement_interval_s, rotate_files_on_start
    assert cfg["database"] == "vch325"
    assert cfg["vch_window_title"] == "Программа компаратора-анализатора фазового"
    assert cfg["data_dir"] == r"C:\VCH325\Data"
    assert cfg["sqlite_enabled"] == "1"
    assert cfg["sqlite_path"] == r".\vch325_local.db"
    assert cfg["sqlite_sync_batch"] == "500"
    assert "# Локальная база SQLite" in text


def test_file_contains_group_and_key_comments(tmp_path):
    path = tmp_path / "settings.cfg"
    config_loader.load_settings(str(path))
    text = path.read_text(encoding="utf-8")
    for comment in ("# Веб-интерфейс", "# Пути", "# Авторизация (как в TCH2200)"):
        assert comment in text
    assert "default_mode=single   # single | cycle | continuous" in text


def test_reads_existing_values_case_insensitive(tmp_path):
    path = tmp_path / "settings.cfg"
    path.write_text("HOST=MES1\nPort=3307\n", encoding="utf-8")
    cfg = config_loader.load_settings(str(path))
    assert cfg["host"] == "MES1"
    assert cfg["port"] == "3307"


def test_missing_keys_appended_user_data_kept(tmp_path):
    """Недостающие ключи дописываются, пользовательские не трогаются."""
    path = tmp_path / "settings.cfg"
    path.write_text("host=MES1\nmy_custom=42\n", encoding="utf-8")
    cfg = config_loader.load_settings(str(path))
    text = path.read_text(encoding="utf-8")
    assert "host=MES1" in text
    assert "my_custom=42" in text
    assert "port=3306" in text            # дописан из умолчаний
    assert cfg["my_custom"] == "42"       # неизвестный ключ доступен
    assert cfg["port"] == "3306"
    assert cfg["host"] == "MES1"


def test_inline_comments_stripped(tmp_path):
    path = tmp_path / "settings.cfg"
    path.write_text("default_mode=cycle        # single | cycle | continuous\n",
                    encoding="utf-8")
    cfg = config_loader.load_settings(str(path))
    assert cfg["default_mode"] == "cycle"


def test_value_with_hash_without_space_preserved(tmp_path):
    """«ab#c» — значение, а не комментарий (пробела перед # нет)."""
    path = tmp_path / "settings.cfg"
    path.write_text("password=ab#c\n", encoding="utf-8")
    cfg = config_loader.load_settings(str(path))
    assert cfg["password"] == "ab#c"


def test_complete_file_not_rewritten(tmp_path):
    """Полный файл при повторном запуске не переписывается."""
    path = tmp_path / "settings.cfg"
    config_loader.load_settings(str(path))
    before = path.read_text(encoding="utf-8")
    mtime = path.stat().st_mtime_ns
    cfg = config_loader.load_settings(str(path))
    assert path.read_text(encoding="utf-8") == before
    assert path.stat().st_mtime_ns == mtime
    assert cfg["web_port"] == "18000"  # прежний 8000 в Windows часто занят/резерв


def test_broken_lines_do_not_crash(tmp_path):
    """Испорченные строки пропускаются, разбор не падает."""
    path = tmp_path / "settings.cfg"
    path.write_text("строка без знака равенства\n\n# комментарий\n"
                    "; тоже комментарий\n", encoding="utf-8")
    cfg = config_loader.load_settings(str(path))
    assert isinstance(cfg, dict)
    assert cfg["host"] == config_loader.DEFAULTS["host"]


def test_get_int_tolerant_to_garbage():
    s = {"port": "abc", "web_port": " 8001 "}
    assert config_loader.get_int(s, "port", 3306) == 3306
    assert config_loader.get_int(s, "web_port") == 8001
    assert config_loader.get_int(s, "absent", 7) == 7


def test_get_bool_variants():
    s = {"a": "1", "b": "0", "c": "да", "d": "нет", "e": "мусор"}
    assert config_loader.get_bool(s, "a") is True
    assert config_loader.get_bool(s, "b") is False
    assert config_loader.get_bool(s, "c") is True
    assert config_loader.get_bool(s, "d") is False
    assert config_loader.get_bool(s, "e", default=True) is True
    assert config_loader.get_bool(s, "absent") is False


def test_is_placeholder_and_db_configured():
    assert config_loader.is_placeholder("указать_хост")
    assert config_loader.is_placeholder("сменить_при_первом_входе")
    assert config_loader.is_placeholder("")
    assert config_loader.is_placeholder(None)
    assert not config_loader.is_placeholder("MES1")

    s = dict(config_loader.DEFAULTS)
    assert config_loader.db_configured(s) is False
    s.update({"host": "MES1", "user": "u", "password": "p"})
    assert config_loader.db_configured(s) is True


def test_resolve_path_variants():
    """План v1.1: относительные пути — от каталога приложения; абсолютные как есть."""
    base = "/opt/vch325"
    assert config_loader.resolve_path(r".\vch325_local.db", base) == "/opt/vch325/vch325_local.db"
    assert config_loader.resolve_path("./screens", base) == "/opt/vch325/screens"
    assert config_loader.resolve_path("screens/x", base) == "/opt/vch325/screens/x"
    assert config_loader.resolve_path(r"C:\VCH325\Data", base) == r"C:\VCH325\Data"
    assert config_loader.resolve_path("\\\\server\\share", base) == "\\\\server\\share"
    assert config_loader.resolve_path("/etc/app", base) == "/etc/app"


def test_sqlite_path_helper():
    """План v1.1: путь к локальной базе из настроек, с умолчанием."""
    s = dict(config_loader.DEFAULTS)
    p = config_loader.sqlite_path(s, base_dir="/tmp/xyz")
    assert p.endswith("vch325_local.db")
    assert p.startswith("/tmp/xyz")
    assert config_loader.sqlite_path({"sqlite_path": "/data/reserve.db"}, "/tmp") == "/data/reserve.db"
