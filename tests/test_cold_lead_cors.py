from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app


def test_cors_preflight_allows_site_origin():
    client = TestClient(app)
    r = client.options(
        "/webhooks/cold-lead",
        headers={
            "Origin": "https://aidigitalservice.ru",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert r.headers.get("access-control-allow-origin") == "https://aidigitalservice.ru"


def test_чужая_страница_на_tilda_ws_не_получает_cors_с_cookie():
    """Аудит 02.10.2026: regex *.tilda.(ws|cc) с allow_credentials пускал
    ЛЮБУЮ страницу на tilda.ws читать ответы API с cookie вошедшего —
    опубликовать там страницу может кто угодно. Наши формы шлют fetch без
    cookie и живут на перечисленных в allowlist доменах."""
    client = TestClient(app)
    r = client.options(
        "/studio/songs",
        headers={"Origin": "https://evil-project.tilda.ws",
                 "Access-Control-Request-Method": "GET"},
    )
    assert r.headers.get("access-control-allow-origin") is None


def test_наша_страница_tilda_по_allowlist_работает():
    client = TestClient(app)
    r = client.options(
        "/webhooks/audit-tilda",
        headers={"Origin": "https://start-nascent-ram.tilda.ws",
                 "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "content-type"},
    )
    assert (r.headers.get("access-control-allow-origin")
            == "https://start-nascent-ram.tilda.ws")
