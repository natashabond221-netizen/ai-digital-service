"""Страница КП по ссылке из директа: api.aidigitalservice.ru/kp/<токен> (спека 2026-11-19-instagram-kp).

Без входа — клиенту ссылка приходит в Instagram. Токен 24 знака (не угадать), страница noindex.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from backend.services import ig_kp

router = APIRouter(tags=["kp"])


@router.get("/kp/{token}", response_class=HTMLResponse)
def kp_page(token: str) -> HTMLResponse:
    """КП клиента по токену ссылки.

    Raises:
        HTTPException: 404 — нет такого КП.
    """
    html = ig_kp.render(token) if 16 <= len(token) <= 32 else None
    if html is None:
        raise HTTPException(status_code=404, detail="Не найдено")
    return HTMLResponse(html, headers={"X-Robots-Tag": "noindex, nofollow"})
