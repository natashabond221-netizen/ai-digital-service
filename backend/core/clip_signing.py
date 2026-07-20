"""HMAC-подпись ссылок на готовый клип.

Без подписи идентификатор клипа перебираем, а клип содержит лицо
человека — доступ обязан быть подтверждён секретом, известным только
backend. Секрет берётся из того же `audit_hmac_secret`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

from backend.core.settings import settings


def _canonical(clip_id: str, exp: int) -> bytes:
    """Строит подписываемую строку."""
    return f"clip:{clip_id}:{exp}".encode("utf-8")


def _mac(clip_id: str, exp: int) -> str:
    secret = (settings.audit_hmac_secret or "").encode("utf-8")
    if not secret:
        raise RuntimeError("audit_hmac_secret не задан — нельзя подписать "
                           "ссылку на клип")
    digest = hmac.new(secret, _canonical(clip_id, exp), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def sign_clip_url(clip_id: str, ttl_hours: int = 72) -> str:
    """Возвращает путь со сроком годности и подписью.

    Срок трое суток, а не неделя: отозвать выданную ссылку нельзя иначе
    как сменой общего секрета (что убьёт все остальные), поэтому окно
    утечки держим узким. Пользователь скачивает клип сразу, а за новой
    ссылкой возвращается в Studio.

    Args:
        clip_id: идентификатор ClipJob.
        ttl_hours: срок жизни ссылки в часах.

    Returns:
        Строка вида `/clip/<id>/file?exp=<ts>&sig=<base64url>`.

    Raises:
        RuntimeError: секрет не задан.
    """
    exp = int(time.time()) + ttl_hours * 3600
    return f"/clip/{clip_id}/file?exp={exp}&sig={_mac(clip_id, exp)}"


def verify_clip_sig(clip_id: str, exp: int, sig: str) -> bool:
    """Проверяет подпись и срок.

    Отсутствие секрета НЕ маскируется под неверную подпись: иначе на
    проде без секрета все ссылки молча перестанут работать, а причина
    останется невидимой. Такой случай — падение с RuntimeError.

    Args:
        clip_id: идентификатор из пути.
        exp: метка истечения из query.
        sig: подпись из query.

    Returns:
        True, если подпись верна и срок не истёк.

    Raises:
        RuntimeError: секрет не задан (ошибка конфигурации, не доступа).
    """
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(_mac(clip_id, exp), sig)
