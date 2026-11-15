"""Вход в панель app.aidigitalservice.ru страницей, а не окном basic auth.

14.11 iPhone с VPN Михаила не проходил basic auth (в журнале nginx — только 401 на «/»),
а Studio с тем же VPN работает: там вход в коде и cookie. Панель — так же: форма → cookie,
nginx пускает по cookie (deploy/nginx/panel-login.sh).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.core.settings import settings
from backend.main import app


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(settings, "panel_login_user", "mikhail")
    monkeypatch.setattr(settings, "panel_login_password", "верный-пароль")
    monkeypatch.setattr(settings, "panel_cookie_secret", "c" * 64)
    import backend.api.panel_login as pl
    pl._fails.clear()
    monkeypatch.setattr(pl, "FAIL_DELAY_S", 0)
    return TestClient(app, base_url="https://app.aidigitalservice.ru")


def test_страница_входа_с_полями(client):
    r = client.get("/panel/login")
    assert r.status_code == 200 and 'name="user"' in r.text and 'name="password"' in r.text


def test_верный_пароль_cookie_и_в_панель(client):
    r = client.post("/panel/login", data={"user": "mikhail", "password": "верный-пароль"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("aisdr_panel=" + "c" * 64)
    assert "HttpOnly" in cookie and "Secure" in cookie and "Max-Age=2592000" in cookie


@pytest.mark.parametrize("user,password", [("mikhail", "не тот"), ("Mikhail ", "верный-пароль"), ("", "")])
def test_неверно_без_cookie(client, user, password):
    r = client.post("/panel/login", data={"user": user, "password": password}, follow_redirects=False)
    assert r.status_code == 401 and "set-cookie" not in r.headers and "Неверный" in r.text


def test_подбор_пароля_останавливается(client):
    for _ in range(5):
        client.post("/panel/login", data={"user": "mikhail", "password": "x"})
    r = client.post("/panel/login", data={"user": "mikhail", "password": "верный-пароль"},
                    follow_redirects=False)
    assert r.status_code == 429 and "set-cookie" not in r.headers


def test_не_настроено_503(client, monkeypatch):
    monkeypatch.setattr(settings, "panel_cookie_secret", None)
    r = client.post("/panel/login", data={"user": "mikhail", "password": "верный-пароль"})
    assert r.status_code == 503
