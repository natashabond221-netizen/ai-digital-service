"""Отправляет разбор заказчика в Inbox (вкладка «Разборы» панели).

    python3 -I push_prospect.py docs/sales/clients/<slug>/razbor.json

Адрес и пароль панели — из окружения (в .env проекта):
PANEL_API_BASE (по умолчанию https://api.aidigitalservice.ru), PANEL_USER, PANEL_PASSWORD.
Формат JSON — как POST /leads/prospects (docs/superpowers/specs/2026-10-30-prospects-inbox-design.md).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import sys
import urllib.error
import urllib.request

logger = logging.getLogger("push_prospect")


def build_request(payload: dict, base: str, user: str, password: str) -> urllib.request.Request:
    """Собирает POST /leads/prospects с basic auth.

    Args:
        payload: Разбор в формате API.
        base: Адрес API без завершающего слэша.
        user: Логин панели.
        password: Пароль панели.

    Returns:
        Готовый запрос.
    """
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return urllib.request.Request(
        f"{base.rstrip('/')}/leads/prospects",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Basic {token}"},
        method="POST",
    )


def push(path: str) -> bool:
    """Читает разбор из файла и отправляет его; True — сохранён в панели."""
    user, password = os.environ.get("PANEL_USER"), os.environ.get("PANEL_PASSWORD")
    if not user or not password:
        logger.error("нет PANEL_USER / PANEL_PASSWORD в окружении — разбор не отправлен")
        return False
    with open(path, encoding="utf-8") as f:
        payload = json.load(f)
    req = build_request(payload, os.environ.get("PANEL_API_BASE", "https://api.aidigitalservice.ru"),
                        user, password)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            out = json.loads(resp.read())
    except (urllib.error.URLError, TimeoutError) as e:
        logger.error("панель не приняла разбор: %s", e)
        return False
    logger.info("в панели: %s, статус %s, id %s", out.get("name"), out.get("status"), out.get("id"))
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.exit(0 if push(sys.argv[1]) else 1)
