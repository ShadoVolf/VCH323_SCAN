"""Чтение и создание settings.cfg — конфигурация VCH325-WEB.

По образцу config_loader.py проекта TCH2200: файл settings.cfg лежит
рядом с исполняемым файлом и создаётся автоматически при первом
запуске со всеми ключами по умолчанию (раздел 6 плана разработки);
недостающие ключи дописываются при каждом старте, существующие
значения пользователя не изменяются.

Особенности реализации:
* ключи регистронезависимы (в файле может быть «HOST=» и «host=»);
* значения — строки; встроенные комментарии « # …» отбрасываются;
* неизвестные ключи пользователя сохраняются и попадают в словарь;
* запись атомарная (временный файл + os.replace);
* чтение utf-8 (в том числе с BOM) с запасным вариантом cp1251.
"""

from __future__ import annotations

import os
import re
import tempfile
from typing import Dict, List, Optional, Tuple

SETTINGS_FILE = "settings.cfg"

# --- Значения по умолчанию — раздел 6 плана разработки -------------------

# (ключ, значение по умолчанию, комментарий к ключу в файле или None)
_DEFAULTS: List[Tuple[str, str, Optional[str]]] = [
    # Подключение к MySQL (тот же сервер, что у TCH2200)
    ("host", "указать_хост", None),
    ("port", "3306", None),
    ("user", "указать_пользователя", None),
    ("password", "указать_пароль", None),
    ("database", "vch325", None),
    ("charset", "cp1251", None),
    # Локальная база SQLite (резерв результатов; перезапись в MySQL — по команде)
    ("sqlite_enabled", "1", None),
    ("sqlite_path", r".\vch325_local.db", None),
    ("sqlite_sync_batch", "500", "строк за пакет перезаписи в MySQL"),
    # Веб-интерфейс
    ("web_enabled", "1", None),
    ("web_host", "0.0.0.0", None),
    ("web_port", "18000",
     "8000 в Windows часто занят/зарезервирован (Hyper-V/WSL); при запуске "
     "без --port значение 8000 мигрирует на 18000"),
    # Штатная программа VCH325 (автоматизация окна)
    ("vch_window_title", "Программа компаратора-анализатора фазового", None),
    ("vch_btn_start", "Старт", None),
    ("vch_btn_stop", "Остановить", None),
    ("vch_click_pause_ms", "300", None),
    ("vch_state_poll_s", "2", None),
    # Пути
    ("data_dir", r"C:\VCH325\Data", None),
    ("dat_dir", "",
     "папка файлов .dat/.inf/.csv — пусто = data_dir (дат и txt в разных директориях)"),
    ("txt_dir", "",
     "папка файлов каналов ch0/ch1.txt — пусто = data_dir"),
    ("screens_dir", r".\screens", None),
    ("archive_dir", r".\archive", None),
    ("file_stable_s", "3", "дозревание: размер файла стабилен N секунд до разбора"),
    # Планировщик (умолчания; переопределяются кнопками веб-интерфейса)
    ("default_mode", "single", "single | cycle | continuous"),
    ("default_measure_s", "3600", None),
    ("default_pause_s", "0", None),
    ("snapshot_interval_s", "600", "фиксация результатов в непрерывном режиме"),
    ("scheduler_autostart", "0",
     "автозапуск режима при старте приложения (задача 5, этап 6); "
     "0 — выключен, 1 — запуск default_mode/default_measure_s/default_pause_s"),
    ("scheduler_tick_s", "0.2",
     "шаг опроса фаз (замер/пауза); меньше — быстрее реакция на «Стоп»"),
    ("screenshot_interval_s", "60", None),
    ("screenshot_ocr", "0", "OCR таблицы значений со скринов (по умолчанию выключено; значения — из CSV)"),
    ("measurement_interval_s", "300",
     "срез данных измерения (ch0/ch1 + статус окна) в таблицу "
     "vch325_measurement_snapshots каждые N секунд; 0 — выключено"),
    ("rotate_files_on_start", "1",
     "переименование файлов данных (суффикс времени) перед стартом замера: "
     "прибор дописывает в них при остановке/старте; 0 — выключено"),
    # Запись в базу данных
    ("full_spectra_to_db", "0", "полные кривые спектра (7 364 точки) в БД"),
    ("samples_to_db", "0", "сырые отсчёты каналов в БД"),
    ("cleanup_retention_days", "90", None),
    # Авторизация (как в TCH2200)
    ("auth_users_table", "пользователи", None),
    ("auth_roles_table", "users_roles_id", None),
    ("auth_admin_role", "Администратор", None),
    ("auth_operator_role", "Оператор", None),
    ("auth_session_hours", "12", None),
    ("auth_default_admin_password", "сменить_при_первом_входе", None),
]

DEFAULTS: Dict[str, str] = {key: value for key, value, _ in _DEFAULTS}

# Группы ключей с комментариями — воспроизводят листинг раздела 6.
_GROUPS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Подключение к MySQL (тот же сервер, что у TCH2200)",
     ("host", "port", "user", "password", "database", "charset")),
    ("Локальная база SQLite (резерв результатов; перезапись в MySQL — по команде)",
     ("sqlite_enabled", "sqlite_path", "sqlite_sync_batch")),
    ("Веб-интерфейс", ("web_enabled", "web_host", "web_port")),
    ("Штатная программа VCH325 (автоматизация окна)",
     ("vch_window_title", "vch_btn_start", "vch_btn_stop",
      "vch_click_pause_ms", "vch_state_poll_s")),
    ("Пути", ("data_dir", "dat_dir", "txt_dir", "screens_dir", "archive_dir")),
    ("Планировщик (умолчания; переопределяются кнопками веб-интерфейса)",
     ("default_mode", "default_measure_s", "default_pause_s",
      "snapshot_interval_s", "screenshot_interval_s",
      "measurement_interval_s", "rotate_files_on_start")),
    ("Запись в базу данных",
     ("full_spectra_to_db", "samples_to_db", "cleanup_retention_days")),
    ("Авторизация (как в TCH2200)",
     ("auth_users_table", "auth_roles_table", "auth_admin_role",
      "auth_operator_role", "auth_session_hours", "auth_default_admin_password")),
]

_KEY_COMMENTS: Dict[str, str] = {
    key: comment for key, _, comment in _DEFAULTS if comment
}

_INLINE_COMMENT_RE = re.compile(r"\s+#.*$")


# --- Разбор текста ---------------------------------------------------------

def _strip_inline_comment(value: str) -> str:
    """Отбрасывает « # комментарий» в конце значения («ab#c» не трогает)."""
    return _INLINE_COMMENT_RE.sub("", value).strip()


def parse_settings_text(text: str) -> Dict[str, str]:
    """Разбирает текст settings.cfg в словарь (ключи — нижний регистр).

    Пустые строки, комментарии «#»/«;» и строки без «=» игнорируются —
    испорченная строка не прерывает обработку.
    """
    cfg: Dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line[0] in "#;" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        cfg[key.strip().lower()] = _strip_inline_comment(value)
    return cfg


# --- Запись файла ----------------------------------------------------------

def _render_file(cfg: Dict[str, str], keys_order) -> str:
    """Собирает текст settings.cfg: группы с комментариями, порядок 5.2/6."""
    lines = [
        "# Конфигурация VCH325-WEB — файл создан автоматически при первом запуске.",
        "# Назначение ключей — раздел 6 плана разработки (DEVELOPMENT_PLAN.md).",
        "",
    ]
    remaining = set(keys_order)
    for group_comment, group_keys in _GROUPS:
        present = [k for k in group_keys if k in remaining]
        if not present:
            continue
        lines.append(f"# {group_comment}")
        for key in present:
            value = cfg.get(key, DEFAULTS.get(key, ""))
            comment = _KEY_COMMENTS.get(key)
            suffix = f"   # {comment}" if comment else ""
            lines.append(f"{key}={value}{suffix}")
        lines.append("")
        remaining.difference_update(present)
    for key in sorted(remaining):  # ключи вне известных групп
        lines.append(f"{key}={cfg.get(key, '')}")
    return "\n".join(lines).rstrip("\n") + "\n"


def _render_missing(missing_keys) -> str:
    """Блок дописываемых ключей (для существующего файла пользователя)."""
    lines = ["", "# --- Ключи, дописанные автоматически (раздел 6 плана) ---"]
    remaining = set(missing_keys)
    for group_comment, group_keys in _GROUPS:
        present = [k for k in group_keys if k in remaining]
        if not present:
            continue
        lines.append(f"# {group_comment}")
        for key in present:
            comment = _KEY_COMMENTS.get(key)
            suffix = f"   # {comment}" if comment else ""
            lines.append(f"{key}={DEFAULTS[key]}{suffix}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def _atomic_write(path: str, content: str) -> None:
    """Атомарная запись: временный файл + os.replace."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_text(path: str) -> str:
    """Читает файл: utf-8 (в том числе с BOM), при ошибке — cp1251."""
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            with open(path, "r", encoding=encoding, newline="") as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            return ""
    return ""


# --- Основной интерфейс ------------------------------------------------------

def load_settings(path: Optional[str] = None) -> Dict[str, str]:
    """Читает settings.cfg; при отсутствии создаёт, дописывает недостающие.

    Возвращает словарь «ключ → значение»: сначала умолчания из раздела 6,
    поверх — значения из файла (включая неизвестные ключи пользователя).
    Если файл не существует — создаётся полный файл с комментариями;
    если каких-то ключей не хватает — они дописываются в конец, данные
    пользователя не изменяются; полный файл не переписывается зря.
    """
    path = os.fspath(path or SETTINGS_FILE)
    exists = os.path.exists(path)
    text = _read_text(path) if exists else ""
    existing = parse_settings_text(text) if text else {}
    missing = [k for k in DEFAULTS if k not in existing]
    if not exists:
        _atomic_write(path, _render_file(DEFAULTS, DEFAULTS.keys()))
    elif missing:
        base = text if text.endswith("\n") else text + "\n"
        block = _render_missing(missing)
        if "\r\n" in text:  # сохраняем стиль конца строк пользователя
            block = block.replace("\n", "\r\n")
        _atomic_write(path, base + block)
    merged = dict(DEFAULTS)
    merged.update(existing)
    return merged


# --- Типизированные получатели ----------------------------------------------

def get_int(settings: Dict[str, str], key: str, default: int = 0) -> int:
    """Целое значение ключа; мусор в файле не роняет приложение."""
    try:
        return int(str(settings.get(key, default)).strip())
    except (TypeError, ValueError):
        return default


def get_float(settings: Dict[str, str], key: str, default: float = 0.0) -> float:
    try:
        return float(str(settings.get(key, default)).strip())
    except (TypeError, ValueError):
        return default


def get_bool(settings: Dict[str, str], key: str, default: bool = False) -> bool:
    """«1/true/да/yes/on» — истина, «0/false/нет/no/off» — ложь, иначе default."""
    raw = str(settings.get(key, "")).strip().lower()
    if raw in ("1", "true", "да", "yes", "on"):
        return True
    if raw in ("0", "false", "нет", "no", "off"):
        return False
    return default


def is_placeholder(value) -> bool:
    """Значение-заглушка из раздела 6 (параметр не заполнен оператором)."""
    text = str(value if value is not None else "").strip()
    return (not text
            or text.startswith("указать_")
            or text == "сменить_при_первом_входе")


def db_configured(settings: Dict[str, str]) -> bool:
    """Заполнены ли параметры подключения к MySQL (host, user, password)."""
    return all(not is_placeholder(settings.get(k)) for k in ("host", "user", "password"))


# --- Пути из настроек (план v1.1) -------------------------------------------

def resolve_path(value: str, base_dir: Optional[str] = None) -> str:
    """Абсолютный путь из значения настроек (sqlite_path, screens_dir и др.).

    Относительные пути — в том числе в стиле Windows «.\\vch325_local.db» —
    разрешаются относительно каталога приложения (рядом с исполняемым
    файлом, раздел 6 плана). Абсолютные пути Windows («C:\\…», «\\\\сервер»)
    и POSIX возвращаются без изменений, поэтому конфиг с машины стенда
    переносится без правок.
    """
    text = str(value).strip()
    if (os.path.isabs(text)
            or re.match(r"^[A-Za-z]:[\\/]", text)
            or text.startswith("\\\\")
            or text.startswith("//")):
        return text
    base = base_dir or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, text.lstrip("./\\"))


def sqlite_path(settings: Dict[str, str], base_dir: Optional[str] = None) -> str:
    """Путь к файлу локальной базы SQLite (ключ sqlite_path, план v1.1)."""
    return resolve_path(settings.get("sqlite_path", r".\vch325_local.db"),
                        base_dir)


def effective_dir(settings: Dict[str, str], key: str,
                  base_dir: Optional[str] = None) -> str:
    """Папка формата данных (dat_dir / txt_dir) с запасным вариантом data_dir.

    Файлы .dat и .txt лежат в разных директориях: ключи dat_dir (файлы
    .dat/.inf/.csv) и txt_dir (файлы каналов ch0/ch1.txt) задаёт оператор
    (страница /settings). Пустое значение — общая папка data_dir, поэтому
    конфигурация «все форматы в одной папке» продолжает работать.
    """
    value = str(settings.get(key, "")).strip()
    if not value:
        value = str(settings.get("data_dir", r"C:\VCH325\Data")).strip()
    return resolve_path(value, base_dir) if value else ""


# --- Сохранение изменений из веб-интерфейса ----------------------------------

def save_settings(path, updates: Dict[str, str]) -> Dict[str, str]:
    """Применяет изменения к settings.cfg и возвращает объединённые настройки.

    Вызывается страницей /settings: существующий файл читается, значения
    из updates подставляются поверх, файл переписывается целиком
    каноническим видом (группы с комментариями как при первом запуске;
    неизвестные ключи пользователя сохраняются). Запись атомарная.
    """
    path = os.fspath(path)
    existing = parse_settings_text(_read_text(path)) \
        if os.path.exists(path) else {}
    merged = dict(DEFAULTS)
    merged.update(existing)
    merged.update({k: str(v) for k, v in updates.items()})
    _atomic_write(path, _render_file(merged, DEFAULTS.keys()))
    return merged
