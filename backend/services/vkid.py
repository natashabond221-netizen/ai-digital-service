"""Вход через VK ID: обмен кода на нашем сервере (OAuth 2.1 + PKCE).

Бесплатная песня с лендинга — одна на аккаунт ВКонтакте (решение Михаила
06.10.2026). Приложение 54807084 конфиденциальное: код обменивается здесь,
сервисным ключом, а не в браузере — ключ не попадает на страницу.

Контракт по документации id.vk.ru (сверено 06.10.2026):
- authorize: https://id.vk.ru/authorize — response_type=code, client_id,
  redirect_uri, state (≥32 символа), code_challenge, code_challenge_method=S256;
- обмен: POST https://id.vk.ru/oauth2/auth — grant_type=authorization_code,
  code, code_verifier, redirect_uri, client_id, device_id, state, service_token.
  ⚠ device_id приходит в redirect вместе с кодом — без него обмен не пройдёт;
- данные: POST https://id.vk.ru/oauth2/user_info — client_id, access_token.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import urlencode

import httpx
from loguru import logger

from backend.core.settings import settings

AUTHORIZE_URL = "https://id.vk.ru/authorize"
TOKEN_URL = "https://id.vk.ru/oauth2/auth"
USER_INFO_URL = "https://id.vk.ru/oauth2/user_info"
TIMEOUT = 15.0


class VkIdError(Exception):
    """VK ID не ответил или отказал — вход не состоялся."""


def pkce_pair() -> tuple[str, str]:
    """Пара PKCE: verifier (43 символа) и challenge = BASE64URL(SHA256)."""
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(*, redirect_uri: str, state: str, challenge: str) -> str:
    """Адрес, куда отправить человека за согласием VK.

    Args:
        redirect_uri: доверенный адрес возврата из кабинета приложения.
        state: случайная строка против подмены ответа.
        challenge: PKCE challenge.

    Returns:
        Полный URL авторизации.
    """
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code", "client_id": settings.vkid_client_id,
        "redirect_uri": redirect_uri, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
        "scope": "email"})


async def _post(url: str, data: dict) -> dict:
    """POST в VK ID; любой сбой — VkIdError, а не падение ручки."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.post(url, data=data)
        body = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("vkid: {} недоступен: {}", url, exc)
        raise VkIdError("VK ID недоступен") from exc
    if r.status_code != 200 or "error" in body:
        logger.warning("vkid: {} отказал {}: {}", url, r.status_code,
                       body.get("error_description") or body.get("error"))
        raise VkIdError(str(body.get("error") or r.status_code))
    return body


async def exchange(*, code: str, verifier: str, device_id: str, state: str,
                   redirect_uri: str) -> dict:
    """Меняет код из redirect на токены; в ответе — стабильный user_id.

    Raises:
        VkIdError: VK не ответил или отказал.
    """
    return await _post(TOKEN_URL, {
        "grant_type": "authorization_code", "code": code,
        "code_verifier": verifier, "redirect_uri": redirect_uri,
        "client_id": settings.vkid_client_id, "device_id": device_id,
        "state": state, "service_token": settings.vkid_service_token})


async def user_info(access_token: str) -> dict:
    """Имя и почта человека. Почту VK отдаёт не всегда — тогда пусто.

    Returns:
        `{"user_id", "email", "first_name"}`.

    Raises:
        VkIdError: VK не ответил или отказал.
    """
    body = await _post(USER_INFO_URL, {"client_id": settings.vkid_client_id,
                                       "access_token": access_token})
    user = body.get("user") or {}
    return {"user_id": user.get("user_id"),
            "email": (user.get("email") or "").strip().lower(),
            "first_name": user.get("first_name") or ""}
