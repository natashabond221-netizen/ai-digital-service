"""Отправляет разбор заказчика в Inbox (вкладка «Разборы» панели).

    python3 -I push_prospect.py docs/sales/clients/<slug>/razbor.json
    python3 -I push_prospect.py --check     # проверить логин и пароль, ничего не отправляя
    python3 -I push_prospect.py --letters <id разбора> docs/sales/clients/<slug>/letters.json

Адрес и пароль панели — из окружения или из .env в корне проекта:
PANEL_API_BASE (по умолчанию https://api.aidigitalservice.ru), PANEL_USER, PANEL_PASSWORD.
Исполнитель очереди (пользователь kp-runner) пароля панели не знает: у него в окружении
KP_RUNNER_TOKEN, и запись идёт через /runner — только в карточку его текущей задачи.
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


def build_request(payload: dict, base: str, user: str, password: str,
                  path: str = "/leads/prospects", method: str = "POST") -> urllib.request.Request:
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
        f"{base.rstrip('/')}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Basic {token}"},
        method=method,
    )


def push(path: str, env_file: Path = ENV_FILE, prospect_id: str | None = None) -> bool:
    """Читает разбор (или письмо+КП при prospect_id) из файла и отправляет; True — в панели.

    Args:
        path: JSON-файл: разбор для POST /leads/prospects или письмо
            {variants, recommended, kp_html} для PUT /leads/prospects/{id}/letters.
        env_file: .env с PANEL_*.
        prospect_id: id разбора — режим «письмо и КП».
    """
    cfg = panel_settings(env_file)
    runner_token = os.environ.get("KP_RUNNER_TOKEN")
    if not runner_token and (not cfg.get("PANEL_USER") or not cfg.get("PANEL_PASSWORD")):
        logger.error("нет PANEL_USER / PANEL_PASSWORD в .env — разбор не отправлен")
        return False
    with open(path, encoding="utf-8") as f:
        payload = json.load(f)
    prefix = "/runner/prospects" if runner_token else "/leads/prospects"
    target = (f"{prefix}/{prospect_id}/letters", "PUT") if prospect_id else (prefix, "POST")
    req = build_request(payload, cfg["PANEL_API_BASE"], cfg.get("PANEL_USER", ""),
                        cfg.get("PANEL_PASSWORD", ""), *target)
    if runner_token:
        req.add_header("Authorization", f"Bearer {runner_token}")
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
    args = sys.argv[1:]
    if args == ["--check"]:
        ok = check()
    elif args[:1] == ["--letters"] and len(args) == 3:
        ok = push(args[2], prospect_id=args[1])
    else:
        ok = push(args[0])
    sys.exit(0 if ok else 1)
