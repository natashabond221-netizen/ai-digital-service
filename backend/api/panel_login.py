"""Вход в панель app.aidigitalservice.ru страницей вместо окна basic auth.

14.11.2026: iPhone Михаила с VPN не проходил basic auth — в журнале nginx только 401 на «/»
(окно пароля через VPN не работает), а Studio с тем же VPN работает: там вход в коде и
cookie (память studio-auth-in-code-not-nginx). Здесь так же: форма → проверка → cookie
`aisdr_panel` на 30 дней. Её значение — `PANEL_COOKIE_SECRET`, тот же секрет nginx сверяет
у каждого запроса к панели и её websocket (deploy/nginx/panel-login.sh). Путь /panel/login
nginx домена app проксирует сюда без пароля.
"""
from __future__ import annotations

import asyncio
import hmac
import html
import time

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from loguru import logger

from backend.core.settings import settings

router = APIRouter(prefix="/panel", tags=["panel"])

COOKIE = "aisdr_panel"
MAX_AGE = 30 * 24 * 3600
MAX_FAILS = 5                # неудачных попыток с одного адреса за окно — дальше 429
WINDOW_S = 15 * 60
FAIL_DELAY_S = 1.0           # пауза на неудачу: перебор становится бессмысленным
_fails: dict[str, list[float]] = {}   # в своём процессе; у бэкенда их 4 — потолок ×4, приемлемо

PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Вход — AI-SDR Inbox</title>
<style>body{{font-family:-apple-system,system-ui,sans-serif;background:#f6f6f4;margin:0;display:flex;
min-height:100vh;align-items:center;justify-content:center}}form{{background:#fff;padding:28px;border-radius:12px;
width:min(340px,90vw);box-shadow:0 2px 12px #0001}}h1{{font-size:20px;margin:0 0 16px}}label{{display:block;
font-size:14px;margin:12px 0 4px}}input{{width:100%;box-sizing:border-box;font-size:17px;padding:10px;
border:1px solid #ccc;border-radius:8px}}button{{margin-top:18px;width:100%;font-size:17px;padding:12px;border:0;
border-radius:8px;background:#1b1b1b;color:#fff}}.e{{color:#b00020;font-size:14px;margin-top:10px}}</style></head>
<body><form method="post" action="/panel/login"><h1>AI-SDR Inbox</h1>
<label for="u">Логин</label><input id="u" name="user" autocomplete="username" autocapitalize="none"
autocorrect="off" spellcheck="false" required>
<label for="p">Пароль</label><input id="p" name="password" type="password" autocomplete="current-password" required>
<button type="submit">Войти</button>{error}</form></body></html>"""


def _page(error: str = "", status: int = 200) -> HTMLResponse:
    """Страница входа; ошибка — строкой под кнопкой."""
    err = f'<div class="e">{html.escape(error)}</div>' if error else ""
    return HTMLResponse(PAGE.format(error=err), status_code=status,
                        headers={"Cache-Control": "no-store"})


def _client_ip(request: Request) -> str:
    """Адрес посетителя: nginx кладёт его в X-Real-IP."""
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "?")


@router.get("/login", response_class=HTMLResponse)
def login_page() -> HTMLResponse:
    """Форма входа в панель."""
    return _page()


@router.post("/login")
async def login(request: Request, user: str = Form(""), password: str = Form("")) -> Response:
    """Проверяет логин и пароль панели; верно — cookie и в панель.

    Returns:
        303 на «/» с cookie; 401 — неверно; 429 — много неудач с адреса; 503 — не настроено.
    """
    secret, good_user, good_pass = (settings.panel_cookie_secret, settings.panel_login_user,
                                    settings.panel_login_password)
    if not (secret and good_user and good_pass):
        return _page("Вход не настроен на сервере", status=503)
    ip, now = _client_ip(request), time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < WINDOW_S]
    _fails[ip] = recent
    if len(recent) >= MAX_FAILS:
        logger.warning("panel login: много неудач с {}", ip)
        return _page("Слишком много попыток — подождите 15 минут", status=429)
    ok = hmac.compare_digest(user.encode(), good_user.encode()) & hmac.compare_digest(
        password.encode(), good_pass.encode())
    if not ok:
        recent.append(now)
        await asyncio.sleep(FAIL_DELAY_S)
        return _page("Неверный логин или пароль", status=401)
    _fails.pop(ip, None)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(COOKIE, secret, max_age=MAX_AGE, path="/", secure=True, httponly=True, samesite="lax")
    logger.info("panel login: вход с {}", ip)
    return resp
