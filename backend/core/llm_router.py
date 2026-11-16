"""
LLMRouter — выбор провайдера + цепочки fallback'ов.

Логика:
- task_type → MODEL_CHAINS[task_type] (primary + fallbacks)
- Для openrouter/* идём напрямую через httpx (litellm в текущей версии
  не передаёт OpenRouter-обязательные HTTP-Referer / X-Title — Cloudflare
  перед OpenRouter режет такие запросы 401 «No cookie auth credentials found»).
- Для прочих (anthropic/*, yandex/*) — оставляем litellm, у него для них
  работает корректно.
- Сами идём по цепочке: ошибка одного провайдера → пробуем следующего.

Публичный интерфейс:
- `acomplete(...)` — async, основной (FastAPI, LangGraph)
- `complete(...)` — sync-обёртка для скриптов
"""
from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx
import litellm
from loguru import logger

from backend.core.settings import settings

litellm.drop_params = True
litellm.set_verbose = False

# База OpenRouter. По умолчанию прямой URL; на VPS подменяется на
# Cloudflare-Worker-прокси через OPENROUTER_BASE_URL в .env (см. settings.py).
OPENROUTER_BASE = settings.openrouter_base_url
# OpenRouter требует эти headers для идентификации приложения; без них
# Cloudflare возвращает 401 "No cookie auth credentials found".
OPENROUTER_HEADERS = {
    "HTTP-Referer": "http://localhost",
    "X-Title": "AI Digital Service",
}
# Обязательный заголовок Messages API; дата версии, а не версия SDK.
ANTHROPIC_VERSION = "2023-06-01"
# Дефолт для большинства задач (короткие реплики, классификация). Длинные
# структурированные ответы (SoW-Architect) звать с явным timeout_s=90.
HTTP_TIMEOUT_S = 30.0


def _build_chains() -> dict[str, list[str]]:
    if settings.has_anthropic_direct:
        claude_sonnet = "anthropic/claude-sonnet-4-6"
    elif settings.anthropic_native_base_url:
        # ProxyAPI: Anthropic живёт на нативном /anthropic/v1, а через
        # OpenAI-совместимый /openrouter/v1 отдаёт 403 (проба 2026-08-22).
        # Имя БЕЗ префикса вендора — с ним ProxyAPI отвечает «Model not
        # supported».
        claude_sonnet = "anthropic-native/claude-sonnet-5"
    else:
        # sonnet-3.5/4.5 сняты с OpenRouter (403 "Access denied by security
        # policy", проверено 2026-07-09 — deprecated). Живая: claude-sonnet-5
        # (200 OK на VPS через прокси 2026-07-09).
        claude_sonnet = "openrouter/anthropic/claude-sonnet-5"

    # Замечание (2026-05-08): `google/gemini-flash-1.5` снят с OpenRouter
    # (HTTP 404 «No endpoints found»). Заменён на `gemini-2.0-flash-001`.
    # Во `fast` обязательно держим >= 2 моделей разных провайдеров — иначе
    # при удалении одной воронка молча сваливается в PENDING_REVIEW.
    chains: dict[str, list[str]] = {
        "fast": [
            "openrouter/google/gemini-2.0-flash-001",
            "openrouter/deepseek/deepseek-chat",
        ],
        "analyst": [
            "openrouter/deepseek/deepseek-chat",
            "openrouter/google/gemini-2.0-flash-001",
        ],
        "coder": [
            "openrouter/deepseek/deepseek-coder",
            claude_sonnet,
        ],
        "architect": [
            claude_sonnet,
            "openrouter/deepseek/deepseek-chat",
        ],
        "consultant": [
            # Проверено по OpenRouter 2026-06-30 (endpoints>0): gemini-2.0-flash-001 и
            # claude-3.5-sonnet СНЯТЫ (0 endpoints на любом ключе). Живые: gemini-2.5-flash (4),
            # deepseek-chat (3). Быстрый основной + fallback другого провайдера.
            "openrouter/google/gemini-2.5-flash",
            "openrouter/deepseek/deepseek-chat",
        ],
        # SoW-Architect (Sprint 6): только Claude Sonnet 4.5, без silent
        # fallback. Why: ТЗ — документ перед оплатой, тихая деградация на
        # слабую модель опаснее, чем явный fail с записью в Inbox для
        # ручной перегенерации. Вызывать через raise_on_exhausted=True.
        "sow_architect": [
            claude_sonnet,
        ],
        # VLM-судья QA (артефакты видео). Мультимодальные модели, живые на
        # OpenRouter (проверка 2026-06-30): gemini-2.5-flash (быстро/дёшево)
        # → claude-sonnet-5 (fallback). Yandex НЕ добавляем — vision не умеет.
        "vision": [
            "openrouter/google/gemini-2.5-flash",
            claude_sonnet,
        ],
        # Контент-фабрика B1 (Режиссёр/Промпт-инженер): строгий структурированный
        # JSON раскадровки (hero+cast+6 сцен). Живая claude-sonnet-5 (проверено
        # 2026-07-09: 200 OK) тянет контракт; deepseek — fallback другого провайдера.
        "content": [
            claude_sonnet,
            "openrouter/deepseek/deepseek-chat",
        ],
    }

    # Ассистент Михаила (16.11): понимание команды → JSON. OpenRouter-маршрут ProxyAPI отдаёт
    # 403 моделям Google/Anthropic — Haiku через нативный маршрут, запасной deepseek.
    chains["assistant"] = (["anthropic-native/claude-haiku-5-5"] if settings.anthropic_native_base_url else []) + [
        "openrouter/deepseek/deepseek-chat"]

    if settings.has_yandex:
        # Приоритет YandexGPT для безопасной работы с РФ-данными (152-ФЗ).
        chains["fast"].insert(0, "yandex/yandexgpt-lite")
        chains["analyst"].insert(0, "yandex/yandexgpt")

    return chains


MODEL_CHAINS = _build_chains()


class LLMChainExhaustedError(RuntimeError):
    """Все модели в цепочке упали. Бросается только когда вызывающий код
    явно просит `raise_on_exhausted=True` (например, SoW-Architect — ему
    нужен реальный exception, чтобы записать last_error_message и
    requires_human_review)."""

    def __init__(self, task_type: str, last_error: str):
        super().__init__(f"LLM chain exhausted (task_type={task_type}): {last_error}")
        self.task_type = task_type
        self.last_error = last_error


# ---------------------------------------------------------------- providers

async def _call_openrouter(
    model_id: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    response_format: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    timeout_s: float = HTTP_TIMEOUT_S,
) -> str:
    """Прямой POST /chat/completions с обязательными OpenRouter-headers.

    `model_id` — полный путь после префикса `openrouter/`,
    например `deepseek/deepseek-chat` или `google/gemini-flash-1.5`.

    `response_format` — опциональный OpenAI-совместимый формат вывода
    (`{"type": "json_schema", "json_schema": {...}}` или `{"type": "json_object"}`).
    Не все провайдеры на OpenRouter поддерживают; OpenRouter сам
    транслирует в native-формат провайдера или эмулирует через промпт.

    Бросает RuntimeError при HTTP-ошибке — оборачивающий цикл fallback'а
    в `acomplete` поймает и пойдёт к следующему провайдеру.
    """
    if not settings.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY не задан в backend/.env")

    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
        **OPENROUTER_HEADERS,
    }
    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if response_format is not None:
        payload["response_format"] = response_format
    if metadata is not None:
        # OpenRouter принимает произвольный metadata-объект (видно в
        # личном кабинете → Activity). SoW-Architect передаёт сюда
        # {"lead_inn": ..., "task": "sow_architect"} для биллинг-аудита
        # по клиентам.
        payload["metadata"] = metadata

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        resp = await client.post(
            f"{OPENROUTER_BASE}/chat/completions",
            headers=headers,
            json=payload,
        )

    if resp.status_code != 200:
        body = resp.text[:300]
        raise RuntimeError(f"OpenRouter HTTP {resp.status_code}: {body}")

    data = resp.json()
    try:
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, AttributeError) as e:
        raise RuntimeError(f"OpenRouter: неожиданный формат ответа: {e}; raw={str(data)[:300]}")


def _media_type(b64: str) -> str:
    """Определяет media-type картинки по её же байтам.

    Раньше здесь стояло жёсткое `image/png` для любой картинки. Пока vision
    звал только QA-судья кадров (там настоящие PNG), это сходило с рук.
    Прод 10.09.2026: человек загрузил в карточку героя фото с телефона, и
    Anthropic отбил запрос — «specified using the image/png media type, but
    the image appears to be a image/jpeg image». Формат нельзя объявлять,
    его надо читать: имя файла и заголовок клиента сюда не доходят вовсе.

    Args:
        b64: картинка в base64 без префикса data-URI.

    Returns:
        MIME-тип по сигнатуре; `image/png` — если сигнатура незнакома
        (прежнее поведение как безопасный дефолт).
    """
    try:
        head = base64.b64decode(b64[:32], validate=False)
    except Exception:  # noqa: BLE001 — битый base64 отобьёт сам провайдер
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"GIF8"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def _to_anthropic_content(msg: dict[str, Any]) -> dict[str, Any]:
    """Переводит картинки реплики из OpenAI-формы в Anthropic Messages API.

    `acomplete` собирает мультимодальный контент по OpenAI-схеме
    (`{"type": "image_url", "image_url": {"url": "data:image/png;base64,…"}}`),
    потому что так его принимают и OpenRouter, и litellm. Messages API
    формат другой: тип `image` и отдельный объект `source` с `media_type` и
    голым base64 без data-URI.

    Без перевода Anthropic отвечает 400, и вся цепочка `vision` падает: на
    проде 10.09.2026 кнопка «Описать по фото» отдавала «цепочка моделей
    исчерпана для task_type=vision», хотя ключ и маршрут были живые.

    Args:
        msg: реплика в OpenAI-форме; текстовая проходит без изменений.

    Returns:
        Реплика, пригодная для Messages API.
    """
    content = msg.get("content")
    if not isinstance(content, list):
        return msg
    out: list[dict[str, Any]] = []
    for part in content:
        if not isinstance(part, dict) or part.get("type") != "image_url":
            out.append(part)
            continue
        url = (part.get("image_url") or {}).get("url", "")
        if not url.startswith("data:"):
            # Ссылку Messages API тоже принимает — но как source-тип `url`.
            out.append({"type": "image",
                        "source": {"type": "url", "url": url}})
            continue
        head, _, b64 = url.partition(",")
        media_type = head[len("data:"):].split(";")[0] or "image/png"
        out.append({"type": "image",
                    "source": {"type": "base64",
                               "media_type": media_type, "data": b64}})
    return {**msg, "content": out}


async def _call_anthropic_native(
    model_id: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    timeout_s: float = HTTP_TIMEOUT_S,
) -> str:
    """POST /messages на нативный Anthropic-эндпоинт ProxyAPI.

    Отдельный клиент, а не подмена base_url у `_call_openrouter`: Messages API
    несовместим с OpenAI-форматом по трём пунктам, выверенным живой пробой
    2026-08-22 (`https://api.proxyapi.ru/anthropic/v1/messages`):

    - `system` — ОТДЕЛЬНОЕ поле верхнего уровня, а не роль в `messages`;
      системная реплика внутри `messages` даёт 400;
    - `max_tokens` обязателен (у OpenAI необязателен);
    - ответ лежит в `content[0].text`, а не в `choices[0].message.content`.

    Авторизация — `Authorization: Bearer`, а НЕ `x-api-key`, как у самой
    Anthropic: ключ здесь от ProxyAPI. С `x-api-key` соединение просто
    висит до таймаута, без внятной ошибки.

    `response_format` не поддерживается: у Messages API структурный вывод
    делается через tools, и городить это ради текущих задач незачем —
    JSON-ответы агенты и так разбирают вручную.

    Args:
        model_id: имя модели БЕЗ префикса вендора («claude-sonnet-5»);
            с префиксом `anthropic/` ProxyAPI отвечает 400 «Model not
            supported».
        messages: реплики в OpenAI-форме; роль `system` вынимается в
            отдельное поле.
        temperature: температура сэмплирования.
        max_tokens: предел длины ответа.
        timeout_s: таймаут запроса.

    Returns:
        Текст ответа модели.

    Raises:
        RuntimeError: маршрут не настроен, HTTP-ошибка или чужой формат
            ответа — ловит цикл fallback'а в `acomplete`.
    """
    if not settings.anthropic_native_base_url:
        raise RuntimeError("ANTHROPIC_NATIVE_BASE_URL не задан в .env")
    if not settings.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY не задан в .env")

    system = " ".join(m["content"] for m in messages if m.get("role") == "system")
    chat = [_to_anthropic_content(m) for m in messages
            if m.get("role") != "system"]

    payload: dict[str, Any] = {
        "model": model_id,
        "messages": chat,
        "max_tokens": max_tokens,
        # Размышление выключено намеренно. На длинном промпте (песня, ~1000
        # токенов входа) модель включала его сама и укладывала В НЕГО весь
        # max_tokens: ответ приходил из одного блока `thinking` без текста —
        # 53 с ожидания, оплаченные токены и уход на deepseek. Без него та
        # же генерация идёт 11 с. Наши задачи — генерация текста по чёткой
        # инструкции, пошаговое рассуждение им ничего не добавляет.
        "thinking": {"type": "disabled"},
    }
    # `temperature` у claude-sonnet-5 объявлена deprecated: любое значение
    # кроме 1.0 даёт 400 «`temperature` is deprecated for this model» (прод
    # 22.08 — на этом весь content падал на deepseek, проверено живьём:
    # 0.7 → 400, 1.0 и отсутствие → 200). Дефолт роутера как раз 0.7,
    # поэтому шлём параметр ТОЛЬКО когда он осмыслен, а не всегда.
    if abs(temperature - 1.0) < 1e-9:
        payload["temperature"] = temperature
    if system:
        payload["system"] = system

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        resp = await client.post(
            f"{settings.anthropic_native_base_url}/messages",
            headers={
                "Authorization": f"Bearer {settings.openrouter_api_key}",
                "Content-Type": "application/json",
                "anthropic-version": ANTHROPIC_VERSION,
            },
            json=payload,
        )

    if resp.status_code != 200:
        raise RuntimeError(
            f"Anthropic native HTTP {resp.status_code}: {resp.text[:300]}")

    data = resp.json()
    # Берём первый блок ТИПА text, а не `content[0]`: модель возвращает
    # рассуждение отдельным блоком `thinking`, и он идёт ПЕРВЫМ. Прод
    # 22.08 — жёсткий `content[0]["text"]` падал на KeyError('text') и
    # выбрасывал уже готовый ответ, после 50 с ожидания; в лог это шло как
    # «неожиданный формат», а песня молча уезжала на deepseek.
    try:
        blocks = data["content"]
        text = next(b["text"] for b in blocks if b.get("type") == "text")
    except (KeyError, IndexError, TypeError, AttributeError,
            StopIteration) as e:
        raise RuntimeError(
            f"Anthropic native: неожиданный формат ответа: {e!r}; "
            f"raw={str(data)[:300]}")
    return text.strip()


async def _call_litellm(
    model: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    response_format: dict[str, Any] | None = None,
    timeout_s: float = HTTP_TIMEOUT_S,
) -> str:
    """Fallback на litellm для anthropic/* и yandex/* — там она работает.

    `response_format` пробрасывается, если провайдер его поддерживает; для
    тех, кто не понимает, litellm сам выкинет (drop_params=True) — в худшем
    случае ответ придёт как обычный текст и парсится вручную.
    """
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "timeout": timeout_s,
    }
    if response_format is not None:
        kwargs["response_format"] = response_format
    response = await litellm.acompletion(**kwargs)
    return response.choices[0].message.content.strip()


async def _call_one(
    model: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    response_format: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    timeout_s: float = HTTP_TIMEOUT_S,
) -> str:
    """Маршрутизация одного вызова по префиксу модели.

    `metadata` пробрасывается только в OpenRouter — у litellm универсального
    эквивалента нет, и для Sprint 6 биллинг-аудит нужен только по Claude
    через OpenRouter.

    `timeout_s` — индивидуальный таймаут на вызов. SoW-Architect зовёт с 90s,
    остальные агенты — с дефолтом 30s.
    """
    if model.startswith("anthropic-native/"):
        return await _call_anthropic_native(
            model_id=model[len("anthropic-native/"):],
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_s=timeout_s,
        )
    if model.startswith("openrouter/"):
        return await _call_openrouter(
            model_id=model[len("openrouter/"):],
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            metadata=metadata,
            timeout_s=timeout_s,
        )
    return await _call_litellm(
        model, messages, temperature, max_tokens,
        response_format=response_format, timeout_s=timeout_s,
    )


# ---------------------------------------------------------------- router

class LLMRouter:
    """Маршрутизатор LLM-вызовов с fallback'ами по цепочке."""

    async def acomplete(
        self,
        prompt: str,
        task_type: str = "analyst",
        system_prompt: str = "You are a helpful assistant.",
        temperature: float = 0.7,
        max_tokens: int = 1000,
        response_format: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        raise_on_exhausted: bool = False,
        timeout_s: float = HTTP_TIMEOUT_S,
        images: list[str] | None = None,
    ) -> str:
        """Опциональный `response_format` — Pydantic Structured Outputs или
        `{"type": "json_object"}`. Используется Replies-агентом (Sprint 3),
        чтобы получить строго валидный JSON без regex-парсинга.

        `metadata` (Sprint 6) — произвольный JSON, прокидывается в OpenRouter
        для биллинг-аудита по клиентам (например `{"lead_inn": ..., "task":
        "sow_architect"}`). Для litellm-провайдеров игнорируется.

        `raise_on_exhausted` (Sprint 6) — при True бросает
        `LLMChainExhaustedError` вместо возврата строки `Error: ...`.
        Нужно SoW-Architect'у: ему важно записать last_error_message в
        sow_drafts и поднять requires_human_review. Для backwards-compat
        с pain_mapper/replies по умолчанию False.

        `timeout_s` (Sprint 6) — таймаут на один HTTP-вызов. Дефолт 30s
        — для коротких реплик. SoW-Architect передаёт 90s: Claude
        Sonnet 4.5 при генерации длинного JSON-ТЗ может идти 40-60s.

        `images` — список base64-строк PNG (без префикса data-URI). Используется
        для мультимодальных вызовов (task_type="vision"). При наличии images
        user-контент станет массивом с text + image_url-объектами; в противном
        случае поведение прежнее (content — строка).
        """
        chain = MODEL_CHAINS.get(task_type) or MODEL_CHAINS["analyst"]
        if images:
            user_content: Any = [{"type": "text", "text": prompt}] + [
                {"type": "image_url",
                 "image_url": {"url": f"data:{_media_type(b64)};base64,{b64}"}}
                for b64 in images
            ]
        else:
            user_content = prompt
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]

        last_error: str = "no models tried"
        for model in chain:
            logger.info("LLMRouter try: task_type={} model={}", task_type, model)
            try:
                return await _call_one(
                    model, messages, temperature, max_tokens,
                    response_format=response_format,
                    metadata=metadata,
                    timeout_s=timeout_s,
                )
            except Exception as e:  # noqa: BLE001 — каждый провайдер свои исключения кидает
                last_error = f"{type(e).__name__}: {e}"
                logger.warning(
                    "LLMRouter task_type={} model={} failed: {}",
                    task_type, model, last_error,
                )

        logger.error("LLMRouter chain exhausted task_type={}: {}", task_type, last_error)
        if raise_on_exhausted:
            raise LLMChainExhaustedError(task_type=task_type, last_error=last_error)
        return f"Error: цепочка моделей исчерпана для task_type={task_type}. Последняя ошибка: {last_error}"

    def complete(
        self,
        prompt: str,
        task_type: str = "analyst",
        system_prompt: str = "You are a helpful assistant.",
        temperature: float = 0.7,
        max_tokens: int = 1000,
        response_format: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        raise_on_exhausted: bool = False,
        timeout_s: float = HTTP_TIMEOUT_S,
        images: list[str] | None = None,
    ) -> str:
        """Sync-обёртка для скриптов и CLI-агентов (`python -m backend.agents...`)."""
        return asyncio.run(
            self.acomplete(
                prompt=prompt,
                task_type=task_type,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                metadata=metadata,
                raise_on_exhausted=raise_on_exhausted,
                timeout_s=timeout_s,
                images=images,
            )
        )


router = LLMRouter()
