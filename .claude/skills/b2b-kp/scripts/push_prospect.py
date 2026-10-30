"""Отправляет разбор заказчика в Inbox (вкладка «Разборы» панели).

    python3 -I push_prospect.py docs/sales/clients/<slug>/razbor.json
    python3 -I push_prospect.py --check     # проверить логин и пароль, ничего не отправляя

Адрес и пароль панели — из окружения или из .env в корне проекта:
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
from pathlib import Path

logger = logging.getLogger("push_prospect")


ENV_FILE = Path(__file__).resolve().parents[4] / ".env"  # корень проекта
PANEL_KEYS = ("PANEL_API_BASE", "PANEL_USER", "PANEL_PASSWORD")


def panel_settings(env_file: Path = ENV_FILE) -> dict[str, str]:
    """Адрес, логин и пароль панели: окружение, иначе строки PANEL_* из .env.

    Читаем только PANEL_* — остальные ключи .env в процесс не попадают.
    """
    found = {k: os.environ[k] for k in PANEL_KEYS if os.environ.get(k)}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in PANEL_KEYS and key.strip() not in found:
                found[key.strip()] = value.strip().strip('"').strip("'")
    found.setdefault("PANEL_API_BASE", "https://api.aidigitalservice.ru")
    return found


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


def push(path: str, env_file: Path = ENV_FILE) -> bool:
    """Читает разбор из файла и отправляет его; True — сохранён в панели."""
    cfg = panel_settings(env_file)
    if not cfg.get("PANEL_USER") or not cfg.get("PANEL_PASSWORD"):
        logger.error("нет PANEL_USER / PANEL_PASSWORD в .env — разбор не отправлен")
        return False
    with open(path, encoding="utf-8") as f:
        payload = json.load(f)
    req = build_request(payload, cfg["PANEL_API_BASE"], cfg["PANEL_USER"], cfg["PANEL_PASSWORD"])
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            out = json.loads(resp.read())
    except (urllib.error.URLError, TimeoutError) as e:
        logger.error("панель не приняла разбор: %s", e)
        return False
    logger.info("в панели: %s, статус %s, id %s", out.get("name"), out.get("status"), out.get("id"))
    return True


def check(env_file: Path = ENV_FILE) -> bool:
    """Проверяет логин и пароль запросом списка лидов; пароль не печатает."""
    cfg = panel_settings(env_file)
    if not cfg.get("PANEL_USER") or not cfg.get("PANEL_PASSWORD"):
        logger.error("в .env нет PANEL_USER / PANEL_PASSWORD")
        return False
    req = build_request({}, cfg["PANEL_API_BASE"], cfg["PANEL_USER"], cfg["PANEL_PASSWORD"])
    req = urllib.request.Request(f"{cfg['PANEL_API_BASE'].rstrip('/')}/leads?limit=1",
                                 headers={"Authorization": req.headers["Authorization"]})
    try:
        with urllib.request.urlopen(req, timeout=30):
            pass
    except urllib.error.HTTPError as e:
        logger.error("панель ответила %s%s", e.code, " — неверный логин или пароль" if e.code == 401 else "")
        return False
    except (urllib.error.URLError, TimeoutError) as e:
        logger.error("панель недоступна: %s", e)
        return False
    logger.info("логин и пароль панели подходят (пользователь %s)", cfg["PANEL_USER"])
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ok = check() if sys.argv[1:] == ["--check"] else push(sys.argv[1])
    sys.exit(0 if ok else 1)
