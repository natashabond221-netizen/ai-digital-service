"""HMAC-подпись audit-ссылок (v9.2, 2026-05-19).

Зачем:
Раньше webhook /webhooks/audit-tilda защищался статическим токеном
(`audit_webhook_secret`) в `?token=…`. Чтобы Tilda-форма могла слать
submission, токен приходилось зашивать в HTML-блок T123 — а HTML
публичный (view-source). Это превращало секрет в публичный, любой мог
заспамить webhook от чужого имени.

Теперь:
Pain-Mapper при генерации URL подписывает (inn, type, exp) HMAC-SHA256
от secrets.audit_hmac_secret и кладёт `&sig=<base64url>&exp=<unix-ts>`
в URL. Tilda-форма передаёт эти параметры дальше в submission, webhook
пересчитывает HMAC и сравнивает constant-time.

Секрет существует только на backend, ни в HTML, ни в браузере его нет.

Каноническая строка для подписи: f"{inn}|{niche_type}|{exp}".
Поля разделены `|` потому что ни в inn (только цифры), ни в niche_type
(whitelist), ни в exp (число) этого символа быть не может — это
надёжный безконфликтный разделитель.

Подпись — base64url без padding (URL-safe).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

from backend.core.settings import settings


def _canonical(inn: str, niche_type: str, exp: int) -> bytes:
    """Каноническая строка для подписи. Должна быть идентичной на обоих
    концах — bake-in порядок: inn, niche_type, exp."""
    return f"{inn}|{niche_type}|{exp}".encode("utf-8")


def _b64url(raw: bytes) -> str:
    """URL-safe base64 без padding (так короче в URL, RFC 4648 §5)."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def sign(inn: str, niche_type: str, ttl_days: int | None = None) -> tuple[int, str]:
    """Подписать (inn, niche_type). Возвращает (exp, sig).

    `exp` — unix-timestamp, до которого подпись действительна.
    `sig` — base64url HMAC-SHA256 от канонической строки.

    Если `audit_hmac_secret` не задан в .env — кидаем RuntimeError.
    Это сознательно: Pain-Mapper не должен генерировать ссылки без
    подписи (иначе клиент попадёт на форму, которая 401-нёт).
    """
    secret = (settings.audit_hmac_secret or "").encode("utf-8")
    if not secret:
        raise RuntimeError("audit_hmac_secret не задан — нельзя подписать audit-URL")

    ttl_seconds = (ttl_days or settings.audit_link_ttl_days) * 86400
    exp = int(time.time()) + ttl_seconds

    mac = hmac.new(secret, _canonical(inn, niche_type, exp), hashlib.sha256).digest()
    return exp, _b64url(mac)


def verify(inn: str, niche_type: str, exp: int, sig: str) -> tuple[bool, str]:
    """Проверить подпись. Возвращает (ok, reason).

    reason — короткая причина для логов: "ok" | "expired" |
    "bad_signature" | "secret_not_configured" | "bad_format".
    Не раскрываем клиенту, что именно сломалось — webhook отдаёт 403/410
    без деталей, чтобы не давать attacker'у oracle для подбора.
    """
    secret = (settings.audit_hmac_secret or "").encode("utf-8")
    if not secret:
        return False, "secret_not_configured"

    if not inn or not niche_type or not sig:
        return False, "bad_format"

    if exp <= int(time.time()):
        return False, "expired"

    expected_mac = hmac.new(secret, _canonical(inn, niche_type, exp), hashlib.sha256).digest()
    expected_sig = _b64url(expected_mac)

    # constant-time сравнение — защита от timing-атак подбора подписи.
    if not hmac.compare_digest(expected_sig.encode("ascii"), sig.encode("ascii")):
        return False, "bad_signature"

    return True, "ok"
