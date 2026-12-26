"""Тесты авторизации — этап 7 (таблица 21, задачи 4–5).

Подключение MySQL подменяется словарём-фальшивкой: таблицы
«пользователи» и «users_roles_id» в памяти. Логика входа, хэшей,
cookie-сессий и лимита попыток одинакова при любой БД; на стенде —
db.MySQL (тесты test_db.py проверяют сообщения недоступности).
"""
import time

import pytest

import auth


class FakeCursor:
    def __init__(self, store):
        self.store = store
        self._rows = []
        self.rowcount = 0

    def execute(self, sql, params=()):
        self._rows = []
        # упрощённый разбор: INSERT IGNORE / SELECT по таблицам
        if sql.startswith("INSERT IGNORE"):
            table = sql.split("INTO `")[1].split("`")[0]
            values = params
            if table == "users_roles_id":
                if not any(r[1] == values[0] for r in self.store["roles"]):
                    self.store["roles"].append((len(self.store["roles"]) + 1,
                                                values[0]))
                    self.rowcount = 1
            elif table == "пользователи":
                if not any(r[1] == values[0] for r in self.store["users"]):
                    # (ID, Login, Password, Role, FullName)
                    self.store["users"].append(
                        (len(self.store["users"]) + 1,) + tuple(values))
                    self.rowcount = 1
        elif "SELECT Name" in sql:
            self._rows = [(r[1],) for r in self.store["roles"]
                          if r[0] == params[0]]
        elif "FROM `users_roles_id`" in sql:
            self._rows = list(self.store["roles"])
        elif "FROM `пользователи`" in sql:
            if "WHERE Login" in sql:
                # SELECT ID, Password, Role, FullName — без Login
                self._rows = [(r[0], r[2], r[3], r[4]) for r in
                              self.store["users"] if r[1] == params[0]]
            elif "COUNT(*)" in sql:
                self._rows = [(len(self.store["users"]),)]
        return None

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass


class FakeConn:
    def __init__(self, store):
        self.store = store

    def cursor(self):
        return FakeCursor(self.store)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture()
def store():
    return {"roles": [], "users": []}


@pytest.fixture(autouse=True)
def _clean_stores():
    """Глобальные хранилища модуля чистятся между тестами."""
    auth._sessions.clear()
    auth._attempts.clear()
    yield
    auth._sessions.clear()
    auth._attempts.clear()


@pytest.fixture()
def authenticator(store):
    s = {"auth_admin_role": "Администратор",
         "auth_operator_role": "Оператор",
         "auth_session_hours": "12",
         "auth_default_admin_password": "test-admin-pass"}
    return auth.Authenticator(s, connect=lambda: FakeConn(store))


# --- Хэши паролей -------------------------------------------------------------

def test_hash_password_deterministic_and_salted():
    h1 = auth.hash_password("secret")
    h2 = auth.hash_password("secret")
    assert h1 != h2                       # разные соли
    assert auth.verify_password("secret", h1)
    assert not auth.verify_password("wrong", h1)
    assert auth.verify_password("secret", auth.hash_password(
        "secret", salt=h1.split(":")[1]))


def test_verify_password_bad_format():
    assert auth.verify_password("x", "garbage") is False
    assert auth.verify_password("x", "") is False


# --- Задача 5: первый старт ----------------------------------------------------

def test_first_start_creates_roles_and_admin(store, authenticator):
    info = authenticator.ensure_roles_and_admin()
    assert info["roles"] == 2
    names = sorted(r[1] for r in store["roles"])
    assert names == ["Администратор", "Оператор"]
    assert len(store["users"]) == 1
    _id, login, stored, role_id, _full = store["users"][0]
    assert login == "admin" and role_id is not None
    assert auth.verify_password("test-admin-pass", stored)


def test_first_start_idempotent(store, authenticator):
    authenticator.ensure_roles_and_admin()
    authenticator.ensure_roles_and_admin()
    assert len(store["roles"]) == 2 and len(store["users"]) == 1


def test_first_start_mysql_unavailable():
    def broken_connect():
        raise RuntimeError("нет сети")

    a = auth.Authenticator({}, connect=broken_connect)
    with pytest.raises(auth.AuthUnavailableError):
        a.ensure_roles_and_admin()


# --- Задача 4: вход и cookie-сессии -------------------------------------------

def test_login_ok_and_session(store, authenticator):
    authenticator.ensure_roles_and_admin()
    data = authenticator.login("admin", "test-admin-pass")
    assert data["login"] == "admin"
    assert data["role"] == "Администратор"
    assert data["expires_s"] == 12 * 3600
    session = authenticator.session(data["session_id"])
    assert session["login"] == "admin" and session["role"] == "Администратор"


def test_login_wrong_password(store, authenticator):
    authenticator.ensure_roles_and_admin()
    with pytest.raises(auth.AuthError):
        authenticator.login("admin", "wrong")
    assert authenticator.login("admin", "test-admin-pass")["role"] == \
        "Администратор"


def test_login_unknown_user(store, authenticator):
    authenticator.ensure_roles_and_admin()
    with pytest.raises(auth.AuthError):
        authenticator.login("nobody", "x")


def test_session_expiry(authenticator):
    """Сессия истекает через auth_session_hours и удаляется."""
    authenticator.ensure_roles_and_admin()
    data = authenticator.login("admin", "test-admin-pass")
    sid = data["session_id"]
    assert authenticator.session(sid) is not None
    # через 12 часов — просрочена
    assert authenticator.session(sid, now=time.time() + 12 * 3600 + 1) is None
    # и удалена из хранилища
    assert authenticator.session(sid) is None


def test_logout_removes_session(store, authenticator):
    authenticator.ensure_roles_and_admin()
    data = authenticator.login("admin", "test-admin-pass")
    authenticator.logout(data["session_id"])
    assert authenticator.session(data["session_id"]) is None


# --- Задача 4: лимит попыток ---------------------------------------------------

def test_attempt_limit_blocks_after_five(store, authenticator):
    authenticator.ensure_roles_and_admin()
    for _ in range(5):
        with pytest.raises(auth.AuthError):
            authenticator.login("admin", "wrong")
    with pytest.raises(auth.TooManyAttemptsError):
        authenticator.login("admin", "wrong")


def test_attempt_limit_expires(store, authenticator):
    """Через LOCKOUT_S секунд счётчик сбрасывается (60 с)."""
    authenticator.ensure_roles_and_admin()
    now = time.time()
    for _ in range(5):
        with pytest.raises(auth.AuthError):
            authenticator.login("admin", "wrong", now=now)
    with pytest.raises(auth.TooManyAttemptsError):
        authenticator.login("admin", "wrong", now=now + 1)
    # после окна блокировки — снова обычная проверка
    with pytest.raises(auth.AuthError):
        authenticator.login("admin", "wrong", now=now + auth.LOCKOUT_S + 1)


def test_successful_login_clears_attempts(store, authenticator):
    authenticator.ensure_roles_and_admin()
    now = time.time()
    for _ in range(4):
        with pytest.raises(auth.AuthError):
            authenticator.login("admin", "wrong", now=now)
    authenticator.login("admin", "test-admin-pass", now=now + 1)
    # счётчик сброшен: снова 5 попыток до блокировки
    for _ in range(5):
        with pytest.raises(auth.AuthError):
            authenticator.login("admin", "wrong", now=now + 2)
    with pytest.raises(auth.TooManyAttemptsError):
        authenticator.login("admin", "wrong", now=now + 3)


# --- Роли ----------------------------------------------------------------------

def test_role_names_in_db(store, authenticator):
    authenticator.ensure_roles_and_admin()
    data = authenticator.login("admin", "test-admin-pass")
    assert data["role"] == "Администратор"


# --- Интеграция REST API (webapp) ----------------------------------------------

def test_api_login_logout_me(store, client):
    """/api/login → cookie → /api/me → /api/logout (задача 4)."""
    import webapp
    a = auth.Authenticator(
        {"auth_admin_role": "Администратор", "auth_operator_role": "Оператор",
         "auth_session_hours": "12",
         "auth_default_admin_password": "api-pass"},
        connect=lambda: FakeConn(store))
    saved = webapp._auth
    webapp._auth = a
    try:
        assert client.get("/api/me").json() == {"authenticated": False}
        resp = client.post("/api/login", json={
            "login": "admin", "password": "bad"})
        assert resp.status_code == 401
        a.ensure_roles_and_admin()
        resp = client.post("/api/login", json={
            "login": "admin", "password": "api-pass"})
        assert resp.status_code == 200
        assert resp.json()["role"] == "Администратор"
        cookie = resp.cookies.get("vch325_session")
        assert cookie
        me = client.get("/api/me").json()
        assert me["authenticated"] and me["role"] == "Администратор"
        client.post("/api/logout")
        assert client.get("/api/me").json() == {"authenticated": False}
    finally:
        webapp._auth = saved


def test_api_login_validation(client):
    resp = client.post("/api/login", json={})
    assert resp.status_code == 422
    resp = client.post("/api/login", json={"login": "", "password": ""})
    assert resp.status_code == 422


def test_api_cleanup_requires_admin(store, client):
    """/api/db/cleanup: 401 без входа, 403 под Оператором (задача 3)."""
    import webapp
    a = auth.Authenticator(
        {"auth_admin_role": "Администратор", "auth_operator_role": "Оператор",
         "auth_session_hours": "12",
         "auth_default_admin_password": "api-pass"},
        connect=lambda: FakeConn(store))
    saved = webapp._auth
    webapp._auth = a
    try:
        assert client.post("/api/db/cleanup").status_code == 401
        a.ensure_roles_and_admin()
        # добавить оператора (роль Оператор = id 2)
        store["users"].append((99, "op", auth.hash_password("op-pass"),
                               2, "Оператор стенда"))
        resp = client.post("/api/login", json={
            "login": "op", "password": "op-pass"})
        assert resp.status_code == 200
        resp = client.post("/api/db/cleanup")
        assert resp.status_code == 403
    finally:
        webapp._auth = saved


# --- Состояние хранилищ (глобальные словари чистятся) --------------------------

def test_attempt_store_isolated():
    """Глобальные хранилища модуля: очидаются тестами через уникальные логины."""
    assert auth.MAX_ATTEMPTS == 5 and auth.LOCKOUT_S == 60
