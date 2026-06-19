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
