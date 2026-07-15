"""Async-клиент OpenRouter как альтернатива KIE для кадров/видео/звука.

KIE-совместимый интерфейс: create_and_wait(model, input, ...) -> (url, task_id).
Тип медиа выбирается по input["_media"]. Bearer-скачивание видео инкапсулировано.
"""
from __future__ import annotations

import asyncio
import base64
import json
import subprocess
from pathlib import Path

import httpx

from backend.agents.content.factory import media_config as cfg
from backend.core.settings import settings

_transport_for_test: httpx.MockTransport | None = None


class OpenRouterMediaError(RuntimeError):
    """Ошибка вызова OpenRouter-медиа."""


class OpenRouterMediaClient:
    """Единый клиент OpenRouter для трёх медиа-каналов."""

    def __init__(self, *, timeout: float = 120.0) -> None:
        """Инициализирует клиент.

        Args:
            timeout: таймаут HTTP-запросов по умолчанию (секунды).
        """
        self._timeout = timeout

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        """Собирает httpx.AsyncClient с Bearer и CF-прокси base_url.

        Args:
            timeout: переопределение таймаута (для долгих каналов).

        Returns:
            Асинхронный HTTP-клиент (в тестах — с MockTransport).
        """
        kwargs: dict = {
            "timeout": timeout or self._timeout,
            "base_url": settings.openrouter_base_url,
            "headers": {"Authorization": f"Bearer {settings.openrouter_api_key}"},
        }
        if _transport_for_test is not None:
            kwargs["transport"] = _transport_for_test
        return httpx.AsyncClient(**kwargs)

    async def create_and_wait(
        self, *, model: str, input: dict, max_wait: int, poll_interval: int,
    ) -> tuple[str, str]:
        """Диспетчер по input['_media']: image|voice|video → (url, task_id).

        Args:
            model: имя OpenRouter-модели (для video берётся из input['model_key']).
            input: полезная нагрузка с ключом '_media' и параметрами канала.
            max_wait: предельное ожидание готовности (секунды).
            poll_interval: интервал опроса статуса (секунды).

        Returns:
            Кортеж (путь_к_файлу_на_диске, task_id).

        Raises:
            OpenRouterMediaError: неизвестный тип медиа или сетевой/HTTP-сбой.
        """
        media = input.get("_media")
        if media == "image":
            return await self._image(model, input)
        if media == "voice":
            return await self._voice(model, input)
        if media == "video":
            return await self._video(input, max_wait, poll_interval)
        raise OpenRouterMediaError(f"неизвестный тип медиа {media!r}")

    async def _image(self, model: str, input: dict) -> tuple[str, str]:
        """Генерирует кадр (chat modalities=image), сохраняет base64→png.

        Args:
            model: OpenRouter image-модель (Nano Banana / Gemini image).
            input: {'prompt', 'dest', ...}.

        Returns:
            Кортеж (путь_к_png, task_id).

        Raises:
            OpenRouterMediaError: нет ключа или сетевой/HTTP-сбой.
        """
        if not settings.openrouter_api_key:
            raise OpenRouterMediaError("OPENROUTER_API_KEY не задан")
        body = {
            "model": model,
            "modalities": ["image", "text"],
            "messages": [{"role": "user", "content": input["prompt"]}],
        }
        try:
            async with self._client() as c:
                r = await c.post("/chat/completions", json=body)
                r.raise_for_status()
                data = r.json()
        except httpx.HTTPError as e:  # сеть/HTTP — не роняем систему
            raise OpenRouterMediaError(f"image HTTP: {e}") from e
        task_id = data.get("id", "")
        img = data["choices"][0]["message"]["images"][0]["image_url"]["url"]
        b64 = img.split(",", 1)[1]
        dest = Path(input["dest"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(base64.b64decode(b64))
        return str(dest), task_id

    async def _voice(self, model: str, input: dict) -> tuple[str, str]:
        """Синтезирует речь (gpt-audio, SSE-стрим pcm16), собирает mp3.

        Проверяет полноту потока по маркеру ``[DONE]``: обрыв → ошибка,
        чтобы в монтаж не ушёл усечённый (обрезанный) звук.

        Args:
            model: OpenRouter audio-модель (gpt-audio).
            input: {'text', 'voice', 'dest'}.

        Returns:
            Кортеж (путь_к_mp3, model).

        Raises:
            OpenRouterMediaError: нет ключа, сетевой/HTTP-сбой или обрыв потока.
        """
        if not settings.openrouter_api_key:
            raise OpenRouterMediaError("OPENROUTER_API_KEY не задан")
        # Эпизодический 400/5xx прокси/OpenAI (как KIE-502) → повторяем, иначе
        # одиночный сбой оставляет сцену без голоса (немой b-roll).
        last: Exception | None = None
        for attempt in range(cfg.OPENROUTER_VOICE_ATTEMPTS):
            try:
                return await self._voice_once(model, input)
            except OpenRouterMediaError as e:
                last = e
                if attempt < cfg.OPENROUTER_VOICE_ATTEMPTS - 1:
                    await asyncio.sleep(cfg.OPENROUTER_VOICE_RETRY_DELAY)
        raise last  # type: ignore[misc]

    async def _voice_once(self, model: str, input: dict) -> tuple[str, str]:
        """Одна попытка синтеза (без ретрая). См. _voice для контракта."""
        # gpt-audio — CHAT-модель с аудио-выходом, НЕ TTS-движок: без инструкции она
        # ОТВЕЧАЕТ на текст как собеседник (боевой ролик 2026-07-15: наговорила минуты
        # отсебятины вместо озвучки). System-инструкция + явная рамка «прочитай дословно»
        # заставляют зачитать текст как есть. Текст реплики даём в кавычках, чтобы модель
        # не путала его с обращением к ней.
        system = (
            "Ты — синтезатор речи (TTS). Твоя ЕДИНСТВЕННАЯ задача — прочитать вслух "
            "текст пользователя ДОСЛОВНО, слово в слово, на русском языке. НЕ отвечай "
            "на него, НЕ комментируй, НЕ добавляй и НЕ убирай ни одного слова, НЕ веди "
            "диалог. Просто озвучь ровно то, что дано."
        )
        body = {
            "model": model, "stream": True,
            "modalities": ["text", "audio"],
            "audio": {"voice": input["voice"], "format": "pcm16"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": f"Прочитай вслух дословно этот текст: «{input['text']}»"},
            ],
        }
        b64_parts: list[str] = []
        done = False
        try:
            async with self._client(timeout=180.0) as c:
                async with c.stream("POST", "/chat/completions", json=body) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[len("data:"):].strip()
                        if payload == "[DONE]":
                            done = True
                            break
                        obj = json.loads(payload)
                        delta = obj["choices"][0].get("delta", {})
                        audio = delta.get("audio")
                        if audio and audio.get("data"):
                            b64_parts.append(audio["data"])
        except httpx.HTTPError as e:
            raise OpenRouterMediaError(f"voice HTTP: {e}") from e
        if not done:
            raise OpenRouterMediaError("SSE-поток оборван (нет [DONE]) — mp3 неполный")
        pcm = base64.b64decode("".join(b64_parts))
        dest = input["dest"]
        _pcm_to_mp3(pcm, dest)
        return str(dest), model

    async def _video(
        self, input: dict, max_wait: int, poll_interval: int,
    ) -> tuple[str, str]:
        """Генерирует немое видео: POST /videos → poll → Bearer-скачивание mp4.

        Args:
            input: {'model_key', 'prompt', 'image_url', 'duration',
                'aspect_ratio', 'dest'}.
            max_wait: предельное ожидание готовности (секунды).
            poll_interval: интервал опроса статуса (секунды).

        Returns:
            Кортеж (путь_к_mp4, task_id).

        Raises:
            OpenRouterMediaError: нет ключа, таймаут, статус failed или сетевой сбой.
        """
        if not settings.openrouter_api_key:
            raise OpenRouterMediaError("OPENROUTER_API_KEY не задан")
        model = cfg.OPENROUTER_VIDEO_MODELS[input["model_key"]]
        body = {
            "model": model, "prompt": input["prompt"],
            "image_url": input["image_url"],
            "duration": input.get("duration", 5),
            "aspect_ratio": input.get("aspect_ratio", "9:16"),
        }
        try:
            async with self._client(timeout=float(cfg.OPENROUTER_VIDEO_MAX_WAIT)) as c:
                r = await c.post("/videos", json=body)
                r.raise_for_status()
                vid = r.json()["id"]
                waited = 0
                while True:
                    pr = await c.get(f"/videos/{vid}")
                    pr.raise_for_status()
                    status = pr.json().get("status")
                    if status == "completed":
                        break
                    if status in ("failed", "error"):
                        raise OpenRouterMediaError(f"video status={status}")
                    if waited >= max_wait:
                        raise OpenRouterMediaError("video poll timeout")
                    await asyncio.sleep(poll_interval)
                    waited += poll_interval
                # скачивание с Bearer (клиент уже несёт заголовок)
                dr = await c.get(f"/videos/{vid}/content", params={"index": 0})
                dr.raise_for_status()
        except httpx.HTTPError as e:
            raise OpenRouterMediaError(f"video HTTP: {e}") from e
        dest = Path(input["dest"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(dr.content)
        return str(dest), vid


def _pcm_to_mp3(pcm: bytes, dest: str) -> None:
    """Конвертирует pcm16 24k mono → mp3 через ffmpeg (stdin).

    Args:
        pcm: сырые pcm16-байты.
        dest: путь к выходному mp3.

    Raises:
        OpenRouterMediaError: ненулевой код возврата ffmpeg.
    """
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1",
         "-i", "pipe:0", dest],
        input=pcm, capture_output=True)
    if proc.returncode != 0:
        raise OpenRouterMediaError(f"ffmpeg pcm→mp3: {proc.stderr[:200]!r}")
