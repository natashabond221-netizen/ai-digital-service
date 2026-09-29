"""Клиент ElevenLabs TTS: текст → mp3 клонированным голосом.

Зачем отдельный клиент, если озвучка уже есть через KIE. KIE отдаёт только
своё подмножество каталога ElevenLabs («Laura», «Liam»…) — произвольные имена
и 22-символьные premade-id отбиваются 422 (доказано пробой 2026-07-15,
см. media_config.VOICE_CAST). Клонированный голос живёт в аккаунте
ElevenLabs, и достать его можно только напрямую.

Контракт выверен по официальной документации 29.09.2026:
POST /v1/text-to-speech/{voice_id}, ключ в заголовке ``xi-api-key``
(НЕ ``Authorization: Bearer``), ответ — бинарный mp3, а не JSON.

Клиент синхронный: озвучка ролика — разовая ручная операция, а не узел
графа. Бросает ElevenLabsError на любом сбое; решение «фатально или
продолжаем» принимает вызывающий.
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx
from loguru import logger

_BASE_URL = "https://api.elevenlabs.io"
_TTS_PATH = "/v1/text-to-speech"
# eleven_multilingual_v2 — дефолт самой ElevenLabs и единственная модель,
# уверенно тянущая русский. Менять только после живой пробы.
_MODEL_ID = "eleven_multilingual_v2"
_TIMEOUT_S = 120.0   # синтез минуты речи идёт до полутора минут


class ElevenLabsError(Exception):
    """Сбой ElevenLabs: сеть, HTTP-ошибка или отсутствующая настройка."""


class ElevenLabsClient:
    """Синтез речи клонированным голосом.

    Args:
        api_key: ключ аккаунта (профиль → API Keys).
        voice_id: идентификатор клонированного голоса (Voices → Copy Voice ID).
        stability: устойчивость интонации, 0..1. Ниже — живее и непредсказуемее.
        similarity_boost: близость к оригиналу голоса, 0..1.
        base_url: адрес API (подменяется в тестах).
    """

    def __init__(
        self,
        *,
        api_key: str,
        voice_id: str,
        stability: float = 0.5,
        similarity_boost: float = 0.75,
        base_url: str = _BASE_URL,
    ) -> None:
        self.api_key = api_key
        self.voice_id = voice_id
        self.stability = stability
        self.similarity_boost = similarity_boost
        self.base_url = base_url.rstrip("/")
        self._transport: httpx.BaseTransport | None = None

    @classmethod
    def from_env(cls, **kw) -> ElevenLabsClient:
        """Собирает клиент из переменных окружения.

        Args:
            **kw: перекрывают параметры конструктора (stability и прочее).

        Returns:
            Готовый клиент.

        Raises:
            ElevenLabsError: не задан ключ или voice_id — говорим об этом
                на старте, а не ловим 401 в середине прогона.
        """
        api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
        if not api_key:
            raise ElevenLabsError(
                "Не задан ELEVENLABS_API_KEY — добавьте его в .env")
        voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
        if not voice_id:
            raise ElevenLabsError(
                "Не задан ELEVENLABS_VOICE_ID — добавьте его в .env "
                "(Voices → три точки → Copy Voice ID)")
        return cls(api_key=api_key, voice_id=voice_id, **kw)

    def synthesize(self, text: str, dest: str) -> str:
        """Озвучивает текст и кладёт mp3 в ``dest``.

        Args:
            text: что произнести. Пустая строка отклоняется до запроса.
            dest: путь для mp3. Родительские каталоги создаются.

        Returns:
            Путь к записанному файлу (== ``dest``).

        Raises:
            ValueError: пустой текст.
            ElevenLabsError: сеть, неверный ключ, исчерпанная квота или
                отказ сервера.
        """
        if not text.strip():
            raise ValueError("Пустой текст — запрос не отправлен")

        url = f"{self.base_url}{_TTS_PATH}/{self.voice_id}"
        body = {
            "text": text,
            "model_id": _MODEL_ID,
            "voice_settings": {
                "stability": self.stability,
                "similarity_boost": self.similarity_boost,
            },
        }
        headers = {"xi-api-key": self.api_key, "Content-Type": "application/json"}

        try:
            with httpx.Client(timeout=_TIMEOUT_S,
                              transport=self._transport) as c:
                r = c.post(url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise ElevenLabsError(f"ElevenLabs недоступен: {e}") from e

        if r.status_code != 200:
            raise ElevenLabsError(_explain(r))

        path = Path(dest)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
        logger.info("elevenlabs: озвучено {} симв. → {} ({} КБ)",
                    len(text), dest, len(r.content) // 1024)
        return dest


def _explain(r: httpx.Response) -> str:
    """Превращает ответ с ошибкой в понятное сообщение.

    Args:
        r: ответ с кодом не 200.

    Returns:
        Текст ошибки: своя формулировка для типовых кодов плюс то, что
        сказал сервер (в нём обычно и лежит настоящая причина).
    """
    status = ""
    try:
        detail = r.json().get("detail", "")
        if isinstance(detail, list):
            detail = "; ".join(str(d.get("msg", d)) for d in detail)
        elif isinstance(detail, dict):
            # 401 приходит объектом: {status, message, code…}
            status = str(detail.get("status", ""))
            detail = str(detail.get("message", detail))
    except Exception:  # noqa: BLE001 — тело может быть не JSON
        detail = r.text[:200]

    if r.status_code == 401:
        # Ключ верный, но без разрешения — чинится в правах ключа, не заменой.
        if status == "missing_permissions" or "permission" in str(detail).lower():
            return ("У ключа ElevenLabs нет прав на синтез речи. "
                    "My Account → API Keys → права ключа → включить "
                    f"Text to Speech. Ответ сервера: {detail}")
        return f"Неверный ключ ElevenLabs (401): {detail}"
    if r.status_code == 429:
        return f"Квота символов исчерпана (429): {detail}"
    return f"ElevenLabs ответил {r.status_code}: {detail}"
