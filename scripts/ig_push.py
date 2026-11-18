"""Отправляет пост Instagram Михаилу на одобрение: файлы → публичная папка, черновик → панель.

    python3 -I scripts/ig_push.py reel  подпись.txt ролик.mp4 [--cover обложка.jpg] [--collab ai_digital_service_1.0]
    python3 -I scripts/ig_push.py carousel подпись.txt 1.mp4 2.mp4 3.jpg

Сам ничего не публикует: в Telegram Михаилу приходит превью с кнопкой «✅ Опубликовать».
Файлы копируются в IG_PUBLIC_DIR/<id>/ и отдаются по IG_PUBLIC_BASE/<id>/<имя> — оттуда их
скачивает Instagram. Ссылки https:// передаются как есть. Пароль панели — PANEL_USER /
PANEL_PASSWORD из окружения или .env проекта (читаются только PANEL_* и IG_PUBLIC_*).
Спека docs/superpowers/specs/2026-11-18-instagram-automation-design.md.
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import shutil
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

logger = logging.getLogger("ig_push")
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
KEYS = ("PANEL_API_BASE", "PANEL_USER", "PANEL_PASSWORD", "IG_PUBLIC_DIR", "IG_PUBLIC_BASE")
VIDEO = {".mp4", ".mov"}
IMAGE = {".jpg", ".jpeg"}       # Instagram принимает картинки только JPEG


def load_settings(env_file: Path | None = None) -> dict[str, str]:
    """Нужные ключи из окружения, иначе из .env; остальные строки .env не читаются в процесс."""
    env_file = env_file or ENV_FILE
    found = {k: os.environ[k] for k in KEYS if os.environ.get(k)}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in KEYS and key.strip() not in found:
                found[key.strip()] = value.strip().strip('"').strip("'")
    found.setdefault("PANEL_API_BASE", "https://api.aidigitalservice.ru")
    found.setdefault("IG_PUBLIC_DIR", str(Path.home() / "ig-public"))
    found.setdefault("IG_PUBLIC_BASE", "https://files.aidigitalservice.ru")  # туннель vibe → ig_files.py на VPS
    return found


def slide_type(name: str) -> str:
    """video | image по расширению.

    Raises:
        ValueError: формат, который Instagram не примет.
    """
    ext = Path(name.split("?")[0]).suffix.lower()
    if ext in VIDEO:
        return "video"
    if ext in IMAGE:
        return "image"
    raise ValueError(f"{name}: нужен .mp4/.mov или .jpg — Instagram другие форматы не примет")


def publish_file(src: str, post_dir: Path, base: str) -> str:
    """Ссылка https — как есть; локальный файл — копия в публичную папку и её адрес."""
    if src.startswith("https://"):
        return src
    path = Path(src)
    if not path.is_file():
        raise ValueError(f"нет файла {src}")
    post_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, post_dir / path.name)
    return f"{base.rstrip('/')}/{post_dir.name}/{path.name}"


def build_payload(kind: str, caption: str, files: list[str], cfg: dict[str, str],
                  cover: str | None = None, collab: list[str] | None = None) -> dict:
    """Черновик для POST /leads/instagram/posts; локальные файлы копируются в публичную папку."""
    base = cfg.get("IG_PUBLIC_BASE", "")
    if not base and any(not f.startswith("https://") for f in files + ([cover] if cover else [])):
        raise ValueError("нет IG_PUBLIC_BASE — не знаю, по какой ссылке Instagram скачает файлы")
    post_dir = Path(cfg["IG_PUBLIC_DIR"]) / uuid.uuid4().hex[:12]
    media = [{"url": publish_file(f, post_dir, base), "type": slide_type(f)} for f in files]
    payload: dict = {"kind": kind, "caption": caption, "media": media, "collaborators": collab or []}
    if cover:
        if slide_type(cover) != "image":
            raise ValueError("обложка — картинка .jpg")
        payload["cover_url"] = publish_file(cover, post_dir, base)
    return payload


def send(payload: dict, cfg: dict[str, str]) -> dict | None:
    """POST в панель с basic auth. None — не приняла (причина в логе)."""
    if not cfg.get("PANEL_USER") or not cfg.get("PANEL_PASSWORD"):
        logger.error("нет PANEL_USER / PANEL_PASSWORD — пост не отправлен")
        return None
    token = base64.b64encode(f"{cfg['PANEL_USER']}:{cfg['PANEL_PASSWORD']}".encode()).decode()
    req = urllib.request.Request(
        f"{cfg['PANEL_API_BASE'].rstrip('/')}/leads/instagram/posts",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Basic {token}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        logger.error("панель отказала %s: %s", e.code, e.read()[:300].decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError) as e:
        logger.error("панель недоступна: %s", e)
    return None


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description="Пост Instagram — Михаилу на одобрение")
    ap.add_argument("kind", choices=["reel", "carousel", "image"])
    ap.add_argument("caption_file")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--cover")
    ap.add_argument("--collab", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = load_settings()
    try:
        caption = Path(a.caption_file).read_text(encoding="utf-8").strip()
        payload = build_payload(a.kind, caption, a.files, cfg, a.cover, a.collab)
    except (ValueError, OSError) as e:
        logger.error("%s", e)
        return 1
    out = send(payload, cfg)
    if not out:
        return 1
    logger.info("черновик %s: %s, превью в Telegram: %s", out["id"], out["status"],
                "ушло" if out.get("telegram") else "НЕ ушло")
    return 0


if __name__ == "__main__":
    sys.exit(main())
