"""Авторизация веб-интерфейса по таблице пользователей MySQL (этап 7).

Как в TCH2200: таблицы «пользователи» и «users_roles_id» (tools/
create_tables.sql, задача 1 этапа 7), роли «Администратор» и «Оператор»,
вход по паре логин/пароль, сессия в HttpOnly-cookie на auth_session_hours
(по умолчанию 12 ч), ограничение числа попыток входа (задача 4,
таблица 21).

Первый старт (задача 5): создаются обе роли и пользователь admin с
паролем из ключа auth_default_admin_password (подлежит смене при
первом входе — раздел 7 плана).

Пароли хранятся как SHA-256 с солью (login + «:» + соль): столбец
Password VARCHAR(255) вмещает «sha256:<hex-соль>:<hex-хэш>». Пароль
подключения к MySQL — единственный секрет в settings.cfg (NFR-06).

Отказ MySQL не блокирует измерения (NFR-03): login() возвращает
AuthUnavailableError, панель показывает состояние, а REST API
планировщика продолжает работать (раздел 4.5 плана).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from typing import Dict, Optional, Tuple

import config_loader

logger = logging.getLogger("vch325.auth")

# Лимит попыток входа (задача 4): 5 подряд — минутная пауза
MAX_ATTEMPTS = 5
LOCKOUT_S = 60


class AuthError(RuntimeError):
    """Неверный логин или пароль."""


class AuthUnavailableError(RuntimeError):
    """MySQL недоступна: вход невозможен, измерения не затрагиваются."""


class TooManyAttemptsError(AuthError):
    """Слишком много неудачных попыток — вход временно заблокирован."""


def hash_password(password: str, salt: Optional[str] = None) -> str:
    """Хэш для столбца Password: «sha256:<соль>:<hex-хэш>».

    Соль — hex без «:»; одна и та же пара (пароль, соль) даёт один
    хэш (проверка), новая соль — новый хэш (при создании/смене).
    """
    salt = salt or secrets.token_hex(8)
    digest = hashlib.sha256(
        f"{salt}:{password}".encode("utf-8")).hexdigest()
    return f"sha256:{salt}:{digest}"


def verify_password(password: str, stored: str) -> bool:
    """Сверка пароля с хранением «sha256:<соль>:<хэш>»."""
    try:
        _scheme, salt, _digest = stored.split(":", 2)
        return hmac.compare_digest(hash_password(password, salt), stored)
    except (ValueError, AttributeError):
        return False


# --- Словарь сессий (cookie-сессии на auth_session_hours) ------------------

_sessions: Dict[str, Dict[str, object]] = {}
# Неудачные попытки по логину: {login: (count, first_ts)}
_attempts: Dict[str, Tuple[int, float]] = {}
_store_lock = __import__("threading").Lock()


def _cleanup_sessions(now: float) -> None:
    """Просроченные сессии удаляются при каждом входе (их немного)."""
    expired = [sid for sid, s in _sessions.items()
               if float(s["expires_at"]) < now]
    for sid in expired:
        _sessions.pop(sid, None)


class Authenticator:
    """Вход по таблице «пользователи» MySQL (задача 4, таблица 21).

    Один Authenticator на процесс; connect — функция, возвращающая
    готовое db.MySQL (в webapp подключение создаётся на время входа,
    поэтому клики и записи независимы). В тестах таблицы подменяются
    словарём — SQLite-проверки не нужны, вся логика одинакова.
    """

    def __init__(self, settings: Dict[str, str], connect=None):
        """settings — словарь из config_loader; connect() -> объект с
        cursor()/commit()/rollback()/close() (db.MySQL на стенде)."""
        self._settings = dict(settings)
        self._connect = connect

    # --- База ----------------------------------------------------------------

    def _conn(self):
        if self._connect is None:
            raise AuthUnavailableError(
                "MySQL не настроена: заполните host, user и password "
                "в settings.cfg (раздел 6 плана)")
        try:
            return self._connect()
        except Exception as exc:                   # noqa: BLE001
            # сообщение db.MySQLUnavailableError уже начинается с
            # «MySQL недоступна …» — префикс не дублируется
            text = str(exc)
            if not text.startswith("MySQL недоступна"):
                text = f"MySQL недоступна: {text}"
            raise AuthUnavailableError(text) from exc

    def ensure_roles_and_admin(self) -> Dict[str, int]:
        """Задача 5: роли и admin при первом старте (идемпотентно).

        Создаёт строки ролей «Администратор»/«Оператор» и admin с ролью
        Администратор и паролем auth_default_admin_password. Повторный
        запуск ничего не меняет (INSERT IGNORE). Возвращает {роли, admin}.
        """
        s = self._settings
        role_admin = s.get("auth_admin_role", "Администратор")
        role_operator = s.get("auth_operator_role", "Оператор")
        password = s.get("auth_default_admin_password",
                         "сменить_при_первом_входе")
        users_table = s.get("auth_users_table", "пользователи")
        roles_table = s.get("auth_roles_table", "users_roles_id")
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                for role in (role_admin, role_operator):
                    cur.execute(
                        f"INSERT IGNORE INTO `{roles_table}` (Name) "
                        "VALUES (%s)", (role,))
                cur.execute(
                    f"SELECT ID, Name FROM `{roles_table}`")
                roles = {name: int(i) for i, name in cur.fetchall()}
                admin_role_id = roles.get(role_admin)
                cur.execute(
                    f"INSERT IGNORE INTO `{users_table}` "
                    "(Login, Password, Role, FullName) "
                    "VALUES (%s, %s, %s, %s)",
                    ("admin", hash_password(password), admin_role_id,
                     "Администратор по умолчанию"))
                cur.execute(
                    f"SELECT COUNT(*) FROM `{users_table}`")
                users = int(cur.fetchone()[0])
                conn.commit()
                return {"roles": len(roles), "admin_created": 1,
                        "users": users}
            finally:
                cur.close()
        except AuthUnavailableError:
            raise
        except Exception as exc:                   # noqa: BLE001
            raise AuthUnavailableError(
                f"роли/администратор не созданы: {exc}") from exc
        finally:
            conn.close()

    # --- Вход (задача 4) ------------------------------------------------------

    def login(self, login_name: str, password: str,
              now: Optional[float] = None) -> Dict[str, object]:
        """Вход: проверка пароля, сессия-cookie на auth_session_hours.

        Возвращает {session_id, login, full_name, role, expires_at,
        expires_s} — cookie vch325_session и данные для панели. Ошибки:
        AuthError (неверный пароль), TooManyAttemptsError (лимит),
        AuthUnavailableError (MySQL нет)."""
        now = now if now is not None else time.time()
        self._check_attempts(login_name, now)
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                cur.execute(
                    f"SELECT ID, Password, Role, FullName FROM "
                    f"`{self._settings.get('auth_users_table', 'пользователи')}`"
                    " WHERE Login = %s", (login_name,))
                row = cur.fetchone()
            finally:
                cur.close()
        except AuthUnavailableError:
            raise
        except Exception as exc:                   # noqa: BLE001
            raise AuthUnavailableError(
                f"запрос пользователей не выполнен: {exc}") from exc
        finally:
            conn.close()
        if row is None or not verify_password(password, str(row[1])):
            self._register_failure(login_name, now)
            raise AuthError("неверный логин или пароль")
        self._clear_attempts(login_name)
        user_id, role_id, full_name = int(row[0]), int(row[2]), row[3]
        role_name = self._role_name(conn_role=role_id)
        session_id = secrets.token_hex(16)
        hours = config_loader.get_float(
            self._settings, "auth_session_hours", 12.0)
        expires_at = now + hours * 3600.0
        with _store_lock:
            _cleanup_sessions(now)
            _sessions[session_id] = {
                "user_id": user_id, "login": login_name,
                "full_name": full_name, "role_id": role_id,
                "role": role_name, "expires_at": expires_at}
        logger.info("Вход: %s (%s)", login_name, role_name)
        return {"session_id": session_id, "login": login_name,
                "full_name": full_name, "role": role_name,
                "expires_at": expires_at,
                "expires_s": int(hours * 3600)}

    def _role_name(self, conn_role: int) -> str:
        """Имя роли по id — из таблицы ролей (второй заход в БД)."""
        roles_table = self._settings.get("auth_roles_table", "users_roles_id")
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                cur.execute(
                    f"SELECT Name FROM `{roles_table}` WHERE ID = %s",
                    (conn_role,))
                row = cur.fetchone()
                return str(row[0]) if row else "?"
            finally:
                cur.close()
        except AuthUnavailableError:
            return "?"
        except Exception:                          # noqa: BLE001
            return "?"
        finally:
            conn.close()

    # --- Сессии (задача 4: cookie на 12 ч) ------------------------------------

    def session(self, session_id: Optional[str],
                now: Optional[float] = None) -> Optional[Dict[str, object]]:
        """Данные сессии по cookie; None — нет или истекла."""
        if not session_id:
            return None
        now = now if now is not None else time.time()
        with _store_lock:
            data = _sessions.get(session_id)
            if data is None:
                return None
            if float(data["expires_at"]) < now:
                _sessions.pop(session_id, None)
                return None
            return dict(data)

    def logout(self, session_id: Optional[str]) -> None:
        """Выход: сессия удаляется."""
        if session_id:
            with _store_lock:
                _sessions.pop(session_id, None)

    # --- Лимит попыток (задача 4) ---------------------------------------------

    def _check_attempts(self, login_name: str, now: float) -> None:
        with _store_lock:
            record = _attempts.get(login_name)
            if record is None:
                return
            count, first_ts = record
            if now - first_ts > LOCKOUT_S:
                _attempts.pop(login_name, None)
                return
            if count >= MAX_ATTEMPTS:
                raise TooManyAttemptsError(
                    f"превышен лимит попыток входа ({MAX_ATTEMPTS} за "
                    f"{LOCKOUT_S} с) — повторите через "
                    f"{int(LOCKOUT_S - (now - first_ts))} с")

    def _register_failure(self, login_name: str, now: float) -> None:
        with _store_lock:
            count, first_ts = _attempts.get(login_name, (0, now))
            if now - first_ts > LOCKOUT_S:
                count, first_ts = 0, now
            _attempts[login_name] = (count + 1, first_ts)

    def _clear_attempts(self, login_name: str) -> None:
        with _store_lock:
            _attempts.pop(login_name, None)
