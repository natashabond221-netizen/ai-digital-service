"""Async-клиент OpenRouter как альтернатива KIE для кадров/видео/звука.

KIE-совместимый интерфейс: create_and_wait(model, input, ...) -> (url, task_id).
Тип медиа выбирается по input["_media"]. Bearer-скачивание видео инкапсулировано.
"""
from __future__ import annotations

import base64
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
