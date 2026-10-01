"""Клиент KIE jobs-API: создание задачи генерации + polling результата.

Эндпоинты общие для видео и картинок — различие только в (model, input).
Клиент «тупой»: не знает про ниши/Instagram. Бросает при ошибке — решение
«фатально или graceful» принимает вызывающий узел.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable

import httpx
from loguru import logger

_CREATE_PATH = "/api/v1/jobs/createTask"
_RECORD_PATH = "/api/v1/jobs/recordInfo"
_TERMINAL_OK = "success"
_TERMINAL_FAIL = "fail"
_PER_REQUEST_TIMEOUT_S = 30.0

_MAX_RETRIES = 3
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_BACKOFF_BASE_S = 1.0


class KieError(Exception):
    """Задача упала, сетевой/HTTP сбой или кривой ответ KIE."""


class KieTimeoutError(KieError):
    """Результат не готов за max_wait секунд."""


class KieClient:
    """Клиент KIE jobs-API. Ключ — секрет из env.

    Args:
        base_url: базовый URL KIE (например ``https://api.kie.ai``).
        api_key: ключ из ``KIE_API_KEY``.
    """

    def __init__(self, base_url: str, api_key: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        self._transport: httpx.AsyncBaseTransport | None = None  # для тестов

    async def create_and_wait(
        self, *, model: str, input: dict, max_wait: int, poll_interval: int,
        on_created: Callable[[str], None] | None = None,
    ) -> tuple[str, str]:
        """Создаёт задачу, поллит до готовности, возвращает URL результата.

        Args:
            model: идентификатор модели KIE.
            input: тело параметров генерации.
            max_wait: максимум секунд ожидания результата.
            poll_interval: пауза между опросами статуса, сек.
            on_created: вызывается с task_id сразу после создания задачи,
                до опроса — чтобы оплаченный task_id не потерялся при обрыве.

        Returns:
            Кортеж (url готового медиа, task_id для аудита).

        Raises:
            KieTimeoutError: результат не готов за max_wait.
            KieError: задача упала / сетевой сбой / кривой ответ.
        """
        task_id = await self._create_task(model=model, input=input)
        if on_created is not None:
            on_created(task_id)
        url = await self._poll(task_id, max_wait=max_wait, poll_interval=poll_interval)
        return url, task_id

    # ── внутреннее ──────────────────────────────────────────────────────
    async def _request_with_retry(
        self,
        method: str,
        path: str,
        *,
        label: str,
        **kwargs,
    ) -> httpx.Response:
        """Выполняет HTTP-запрос с retry/backoff на 429/5xx и сетевые ошибки.

        Args:
            method: HTTP-метод («GET» или «POST»).
            path: путь относительно base_url.
            label: метка для логов/ошибок (например «createTask»).
            **kwargs: дополнительные аргументы httpx (json, params и т.п.).

        Returns:
            httpx.Response с кодом 200.

        Raises:
            KieError: 4xx (кроме 429), или retry-попытки исчерпаны.
        """
        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES):
            try:
                async with self._new_client() as c:
                    r = await c.request(method, path, **kwargs)
            except httpx.HTTPError as e:
                last_exc = e
                logger.warning(
                    "{} network error attempt {}/{}: {}", label, attempt + 1, _MAX_RETRIES, e
                )
                await asyncio.sleep(_BACKOFF_BASE_S * (2 ** attempt))
                continue

            if r.status_code == 200:
                return r

            if r.status_code in _RETRY_STATUSES:
                last_exc = KieError(f"{label} HTTP {r.status_code}: {r.text[:200]}")
                logger.warning(
                    "{} retryable HTTP {} attempt {}/{}", label, r.status_code, attempt + 1, _MAX_RETRIES
                )
                await asyncio.sleep(_BACKOFF_BASE_S * (2 ** attempt))
                continue

            # 4xx (кроме 429) — retry бесполезен
            raise KieError(f"{label} HTTP {r.status_code}: {r.text[:200]}")

        raise KieError(
            f"{label} failed after {_MAX_RETRIES} retries: {last_exc}"
        ) from last_exc

    def _new_client(self) -> httpx.AsyncClient:
        """per-call клиент (урок DaData 80be731: не привязываемся к event loop)."""
        kwargs = {
            "base_url": self._base_url,
            "headers": self._headers,
            "timeout": _PER_REQUEST_TIMEOUT_S,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    async def _create_task(self, *, model: str, input: dict) -> str:
        """Создаёт задачу генерации на KIE, возвращает task_id.

        Args:
            model: идентификатор модели KIE.
            input: параметры генерации.

        Returns:
            task_id для последующего polling.

        Raises:
            KieError: сетевой сбой, HTTP ошибка, или кривой ответ.
        """
        body = {"model": model, "input": input}
        r = await self._request_with_retry("POST", _CREATE_PATH, label="createTask", json=body)
        data = (r.json() or {}).get("data") or {}
        task_id = data.get("taskId")
        if not task_id:
            raise KieError(f"createTask no taskId: {r.text[:200]}")
        return task_id

    async def _poll(self, task_id: str, *, max_wait: int, poll_interval: int) -> str:
        """Поллит статус задачи до terminal state, возвращает URL результата.

        Args:
            task_id: идентификатор задачи из createTask.
            max_wait: максимум секунд ожидания.
            poll_interval: пауза между опросами, сек.

        Returns:
            URL готового медиа.

        Raises:
            KieTimeoutError: не готово за max_wait.
            KieError: задача упала, сетевой сбой, или кривой ответ.
        """
        start = time.monotonic()
        while True:
            if time.monotonic() - start > max_wait:
                raise KieTimeoutError(f"task {task_id} not ready in {max_wait}s")
            r = await self._request_with_retry(
                "GET", _RECORD_PATH, label="recordInfo", params={"taskId": task_id}
            )
            data = (r.json() or {}).get("data") or {}
            state = data.get("state")
            if state == _TERMINAL_OK:
                return self._extract_url(data)
            if state == _TERMINAL_FAIL:
                raise KieError(f"task {task_id} failed: {data.get('failMsg')}")
            await asyncio.sleep(poll_interval)

    @staticmethod
    def _extract_url(data: dict) -> str:
        """Парсит URL из resultJson в ответе recordInfo.

        Args:
            data: объект данных из KIE ответа.

        Returns:
            Первый URL из resultUrls.

        Raises:
            KieError: если resultUrls пуст или resultJson некорректен.
        """
        raw = data.get("resultJson")
        try:
            urls = json.loads(raw).get("resultUrls") or []
        except (TypeError, json.JSONDecodeError) as e:
            raise KieError(f"bad resultJson: {raw!r}") from e
        if not urls:
            raise KieError("resultUrls empty")
        return urls[0]
