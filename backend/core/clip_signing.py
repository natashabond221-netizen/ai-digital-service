"""HMAC-подпись ссылок на готовый клип.

Без подписи идентификатор клипа перебираем, а клип содержит лицо
человека — доступ обязан быть подтверждён секретом, известным только
backend. Секрет берётся из того же `audit_hmac_secret`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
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


def _song_photo_mac(path: str) -> str:
    """MAC пути к фото, загруженному на этапе песни.

    Пространство подписи отделено префиксом `song_photo:` от подписи ссылки
    на клип: одна и та же строка не должна открывать два разных ресурса.

    Args:
        path: путь к сохранённому файлу.

    Returns:
        base64url-подпись без выравнивающих «=».

    Raises:
        RuntimeError: секрет не задан.
    """
    secret = (settings.audit_hmac_secret or "").encode("utf-8")
    if not secret:
        raise RuntimeError("audit_hmac_secret не задан — нельзя подписать "
                           "фото песни")
    digest = hmac.new(secret, f"song_photo:{path}".encode("utf-8"),
                      hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def sign_song_photo(path: str) -> str:
    """Подписывает путь к фото, чтобы клип принял его обратно.

    Фото грузится в карточке героя, когда черновика песни ещё нет, —
    привязать файл к владельцу в момент загрузки нечем. Подпись и есть
    доказательство владения: путь-UUID без неё перебираем, а за ним лицо
    живого человека.

    Срока годности нет намеренно: путь живёт ровно столько, сколько сам
    файл, а файл убирает санация по возрасту (`sanate_song_photos`).

    Args:
        path: путь к сохранённому файлу.

    Returns:
        Подпись строкой.

    Raises:
        RuntimeError: секрет не задан.
    """
    return _song_photo_mac(path)


def verify_song_photo_sig(path: str, sig: str) -> bool:
    """Проверяет, что подпись выдана именно этому пути.

    Args:
        path: путь из формы запуска клипа.
        sig: подпись из той же формы.

    Returns:
        True, если подпись верна.

    Raises:
        RuntimeError: секрет не задан (ошибка конфигурации, не доступа).
    """
    return hmac.compare_digest(_song_photo_mac(path), sig or "")


def new_tg_token() -> tuple[str, str]:
    """Выпускает токен deep link Telegram для доставки клипа.

    До 02.10.2026 в deep link лежал сам job_id: кто его узнал, тот слал
    боту `/start <job_id>`, перезаписывал чат доставки и получал ссылку
    на чужой клип. Токен — отдельный и случайный, в БД лежит только хеш.

    Returns:
        Пара (сырой токен для ссылки, хеш для БД). Сырой — только из
        символов, которые Telegram пускает в параметр start.
    """
    raw = secrets.token_urlsafe(24)
    return raw, tg_token_hash(raw)


def tg_token_hash(raw: str) -> str:
    """Хеш токена deep link для хранения и поиска.

    Args:
        raw: сырой токен из `/start`.

    Returns:
        Шестнадцатеричный SHA-256.
    """
    return hashlib.sha256(raw.encode()).hexdigest()
