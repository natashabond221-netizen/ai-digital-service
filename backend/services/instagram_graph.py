"""Клиент Instagram Graph API (вход через Facebook): публикация рилса, карусели, фото.

Спека docs/superpowers/specs/2026-11-18-instagram-automation-design.md. Публикация в два хода:
контейнер (`POST /{ig}/media`) → Meta скачивает файл по ссылке и обрабатывает видео (30–120 с,
опрос `status_code`) → `POST /{ig}/media_publish`. Файлы Instagram забирает сам — ссылки должны
открываться снаружи. Вызывающий код решает, МОЖНО ли публиковать (кнопка Михаила); здесь только API.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx
from loguru import logger

API_VERSION = "v21.0"
POLL_S = 5.0
MAX_WAIT_S = 300.0

StepLog = Callable[[dict[str, Any]], None]


def _http(timeout: float) -> httpx.AsyncClient:
    """httpx-клиент Graph API, прибитый к IPv4 (точка подмены в тестах).

    Как у Telegram (notify.telegram_client): у graph.facebook.com есть AAAA-запись, Python
    предпочитает IPv6, а docker на проде наружу его не выпускает — «Network is unreachable».
    С хоста прода curl отвечает 400 (18.11) — доступ есть, прокси не нужен.
    """
    return httpx.AsyncClient(timeout=timeout, transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"))


_PAGES: dict[tuple[str, str], tuple[str, str]] = {}   # (ключ, ig) → (id страницы, ключ страницы)


def _ts(raw: str) -> datetime:
    """«2026-11-19T04:33:58+0000» → время с зоной."""
    return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S%z")


class GraphError(RuntimeError):
    """Graph API отказал или недоступен — текст для журнала и для Михаила."""


class InstagramGraph:
    """Тонкий клиент Graph API для одного аккаунта Instagram.

    Args:
        token: ключ системного пользователя Meta.
        ig_user_id: id аккаунта Instagram (instagram_business_account).
        base_url: graph.facebook.com или Worker-прокси.
        log: куда писать шаги (вход → вызов → результат); None — только в лог.
    """

    def __init__(self, token: str, ig_user_id: str, base_url: str = "https://graph.facebook.com",
                 log: StepLog | None = None) -> None:
        self.token = token
        self.ig = ig_user_id
        self.base = f"{base_url.rstrip('/')}/{API_VERSION}"
        self.log = log or (lambda _s: None)

    async def _call(self, method: str, path: str, _token: str | None = None, _log_result: bool = True,
                    **params: Any) -> dict[str, Any]:
        """Один запрос к Graph API с журналом шага.

        Args:
            _token: ключ страницы вместо ключа пользователя (директ).
            _log_result: False — тело ответа в журнал не пишется (в нём ключ страницы).

        Raises:
            GraphError: сеть недоступна или Graph вернул ошибку.
        """
        started = time.monotonic()
        safe = {k: v for k, v in params.items() if k != "access_token"}
        params["access_token"] = _token or self.token
        try:
            async with _http(60.0) as client:
                if method == "GET":
                    r = await client.get(f"{self.base}/{path}", params=params)
                else:
                    r = await client.post(f"{self.base}/{path}", data=params)
            body = r.json() if r.content else {}
        except (httpx.HTTPError, ValueError) as exc:
            self.log({"call": f"{method} {path}", "args": safe, "error": str(exc)})
            raise GraphError(f"Graph API недоступен: {exc}") from exc
        ms = int((time.monotonic() - started) * 1000)
        if r.status_code != 200 or "error" in body:
            err = (body.get("error") or {})
            text = err.get("error_user_msg") or err.get("message") or r.text[:300]
            self.log({"call": f"{method} {path}", "args": safe, "error": text, "ms": ms})
            raise GraphError(f"Graph API {r.status_code}: {text}")
        self.log({"call": f"{method} {path}", "args": safe, "result": body if _log_result else "…", "ms": ms})
        return body

    # --- директ (этап 2, спека 2026-11-19) ---------------------------------------------------

    async def page(self) -> tuple[str, str]:
        """id страницы Facebook, к которой привязан аккаунт, и её ключ (директ ходит с ним).

        Ключ страницы от бессрочного ключа системного пользователя тоже бессрочный — держим в памяти.

        Raises:
            GraphError: страница с этим аккаунтом Instagram не найдена.
        """
        key = (self.token, self.ig)
        if key not in _PAGES:
            body = await self._call("GET", "me/accounts", _log_result=False,
                                    fields="id,access_token,instagram_business_account")
            for p in body.get("data", []):
                if (p.get("instagram_business_account") or {}).get("id") == self.ig:
                    _PAGES[key] = (str(p["id"]), str(p["access_token"]))
                    break
            else:
                raise GraphError("не нашёл страницу Facebook, привязанную к аккаунту Instagram")
        return _PAGES[key]

    async def dm_conversations(self, since: datetime) -> list[dict[str, Any]]:
        """Переписки директа, обновлённые позже `since`, с последними 20 сообщениями (старые первыми).

        Returns:
            [{id, updated_time, messages: [{id, from_id, username, text, created_time}]}]
        """
        page_id, page_token = await self.page()
        body = await self._call(
            "GET", f"{page_id}/conversations", _token=page_token, _log_result=False,  # в paging — ключ страницы
            platform="instagram", limit=25,
            fields="id,updated_time,messages.limit(20){id,from,message,created_time,attachments}")
        out = []
        for c in body.get("data", []):
            updated = _ts(c["updated_time"])
            if updated <= since:
                continue
            msgs = []
            for m in reversed((c.get("messages") or {}).get("data", [])):
                frm = m.get("from") or {}
                text = m.get("message") or ("[вложение]" if m.get("attachments") else "")
                msgs.append({"id": m["id"], "from_id": str(frm.get("id", "")), "username": frm.get("username", ""),
                             "text": text, "created_time": _ts(m["created_time"])})
            out.append({"id": c["id"], "updated_time": updated, "messages": msgs})
        return out

    async def dm_send(self, igsid: str, text: str) -> str:
        """Текст в директ (ответ в окне 24 ч). Вызывающий код решает, МОЖНО ли (кнопка Михаила).

        Returns:
            id отправленного сообщения.
        """
        page_id, page_token = await self.page()
        body = await self._call("POST", f"{page_id}/messages", _token=page_token, messaging_type="RESPONSE",
                                recipient=json.dumps({"id": igsid}),
                                message=json.dumps({"text": text}, ensure_ascii=False))
        return str(body.get("message_id", ""))

    async def account(self) -> dict[str, Any]:
        """Логин, подписчики, число публикаций — проверка ключа без побочных эффектов."""
        return await self._call("GET", self.ig, fields="username,followers_count,media_count")

    async def _container(self, **params: Any) -> str:
        return str((await self._call("POST", f"{self.ig}/media", **params))["id"])

    async def _wait(self, container_id: str) -> None:
        """Ждёт, пока Meta скачает и обработает файл контейнера.

        Raises:
            GraphError: ERROR/EXPIRED или не дождались за MAX_WAIT_S.
        """
        waited = 0.0
        while True:
            st = await self._call("GET", container_id, fields="status_code,status")
            code = st.get("status_code")
            if code in ("FINISHED", "PUBLISHED"):
                return
            if code in ("ERROR", "EXPIRED"):
                raise GraphError(f"Instagram не принял файл: {st.get('status') or code}")
            if waited >= MAX_WAIT_S:
                raise GraphError(f"Instagram обрабатывает файл дольше {int(MAX_WAIT_S)} с")
            await asyncio.sleep(POLL_S)
            waited += POLL_S

    @staticmethod
    def _slide(item: dict[str, str]) -> dict[str, str]:
        if item["type"] == "video":
            return {"media_type": "VIDEO", "video_url": item["url"]}
        return {"image_url": item["url"]}

    async def publish(self, kind: str, media: list[dict[str, str]], caption: str,
                      cover_url: str | None = None, collaborators: list[str] | None = None) -> dict[str, str]:
        """Публикует пост и возвращает его id и ссылку.

        Args:
            kind: reel | carousel | image.
            media: слайды по порядку [{url, type: video|image}] — публичные ссылки.
            caption: подпись с хэштегами.
            cover_url: обложка рилса (картинка); None — кадр, выбранный Instagram.
            collaborators: логины соавторов (до 3).

        Returns:
            {"id": ..., "permalink": ...}

        Raises:
            GraphError: любой отказ Graph API — пост не опубликован.
        """
        extra: dict[str, Any] = {}
        if collaborators:
            extra["collaborators"] = ",".join(collaborators[:3])
        if kind == "reel":
            params = {"media_type": "REELS", "video_url": media[0]["url"], "caption": caption,
                      "share_to_feed": "true", **extra}
            if cover_url:
                params["cover_url"] = cover_url
            container = await self._container(**params)
        elif kind == "image":
            container = await self._container(image_url=media[0]["url"], caption=caption, **extra)
        elif kind == "carousel":
            if not 2 <= len(media) <= 10:
                raise GraphError("в карусели должно быть от 2 до 10 слайдов")
            children = []
            for item in media:
                child = await self._container(is_carousel_item="true", **self._slide(item))
                await self._wait(child)
                children.append(child)
            container = await self._container(media_type="CAROUSEL", children=",".join(children),
                                              caption=caption, **extra)
        else:
            raise GraphError(f"неизвестный тип поста: {kind}")
        await self._wait(container)
        media_id = str((await self._call("POST", f"{self.ig}/media_publish", creation_id=container))["id"])
        try:
            permalink = (await self._call("GET", media_id, fields="permalink")).get("permalink", "")
        except GraphError as exc:  # пост уже вышел — ссылка не критична
            logger.warning("instagram: пост {} опубликован, ссылку не получил: {}", media_id, exc)
            permalink = ""
        return {"id": media_id, "permalink": permalink}
