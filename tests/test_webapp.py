"""Тесты каркаса webapp — этап 1, задачи 3–5 (раздел 9.2 плана).

Запускаются без MySQL и без окна ПО VCH325: панель получает
настройки-заглушки через фикстуру client (conftest.py).
"""
import webapp


def test_healthz(client):
    """/healthz отвечает 200 и подтверждает живость процесса."""
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["app"] == "VCH325-WEB"
    assert data["version"] == webapp.APP_VERSION


def test_panel_renders(client):
    """Панель-заглушка открывается и показывает состояние приложения."""
    response = client.get("/")
    assert response.status_code == 200
    assert "VCH325-WEB" in response.text
    assert "Состояние" in response.text
    assert "Веб-сервер" in response.text
    assert "MySQL" in response.text


def test_panel_db_status_without_mysql(client):
    """Задача 4: без настроенного MySQL панель открывается и объясняет причину.

    Параметры подключения в фикстуре — заглушки «указать_хост», поэтому
    БД «не настроена»: сообщение видно на панели, исключений нет.
    """
    response = client.get("/")
    assert response.status_code == 200
    assert "не настроена" in response.text
    assert "указать_хост" not in response.text  # пароль/хост не светим

