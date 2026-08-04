"""Клиент пословных таймкодов Suno: разбор ответа и мягкие отказы.

Фикстура `fixtures/suno_timestamps.json` — РЕАЛЬНЫЙ ответ живой пробы
2026-08-04 (задача 456385acaf…, 88 слов): вокал начинается на 14.362 с, а
код ставил первый титр на 0.000. Живой KIE тесты не зовут.
"""
import asyncio
import json
from pathlib import Path

import httpx

from backend.agents.content.factory import media_clients as mc

FIXTURE = Path(__file__).parent / "fixtures" / "suno_timestamps.json"


def real_response() -> dict:
    """Отдаёт сохранённый ответ живой пробы таймкодов."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def test_fetch_timings_parses_real_response(monkeypatch):
    """Разбирает реальный ответ пробы: 88 слов, первое на 14.362 с."""
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=real_response())

    monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
    words = asyncio.run(mc.fetch_lyric_timings("task-1", "aud-1"))

    assert words is not None
    assert len(words) == 88
    assert words[0]["startS"] == 14.362
    assert words[-1]["endS"] == 95.027
    # Оба поля обязательны: только с taskId эндпоинт отвечает code=422
    # "please music index or audio id, param error" (выверено пробой).
    assert captured["body"] == {"taskId": "task-1", "audioId": "aud-1"}
    assert captured["url"].endswith("/api/v1/generate/get-timestamped-lyrics")


def test_fetch_timings_uses_short_timeout(monkeypatch):
    """Таймаут явный и короткий, не общие 120 с модуля.

    Шаг необязательный, а задача всё время ожидания держит слот и
    heartbeat: ждать чтения таймкодов две минуты нельзя.
    """
    seen = {}
    real_client = mc._client

    def _spy(timeout: float = 120.0):
        seen["timeout"] = timeout
        return real_client(timeout)

    def handler(request):
        return httpx.Response(200, json=real_response())

    monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
    monkeypatch.setattr(mc, "_client", _spy)
    asyncio.run(mc.fetch_lyric_timings("t", "a"))

    assert seen["timeout"] <= 30.0, "чтение таймкодов не должно ждать долго"


def test_fetch_timings_returns_none_on_business_error(monkeypatch):
    """code=422 в теле 200-ответа → None, а не исключение."""
    def handler(request):
        return httpx.Response(200, json={
            "code": 422, "msg": "please music index or audio id, param error"})

    monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
    assert asyncio.run(mc.fetch_lyric_timings("t", "a")) is None


def test_fetch_timings_returns_none_on_http_error(monkeypatch):
    """Не-200 не роняет задачу: субтитры уйдут в фолбэк."""
    def handler(request):
        return httpx.Response(500, text="boom")

    monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
    assert asyncio.run(mc.fetch_lyric_timings("t", "a")) is None


def test_fetch_timings_returns_none_on_network_failure(monkeypatch):
    """Сеть упала → None. Клип уже оплачен, ронять его нельзя."""
    def handler(request):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
    assert asyncio.run(mc.fetch_lyric_timings("t", "a")) is None


def test_fetch_timings_returns_none_on_empty_words(monkeypatch):
    """Пустой alignedWords → None (инструментал, песня без вокала)."""
    def handler(request):
        return httpx.Response(200, json={"code": 200, "msg": "success",
                                         "data": {"alignedWords": []}})

    monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
    assert asyncio.run(mc.fetch_lyric_timings("t", "a")) is None


def test_fetch_timings_returns_none_on_broken_shape(monkeypatch):
    """Иная версия Suno / кривая структура → None, не исключение."""
    for payload in ({"code": 200, "data": None},
                    {"code": 200, "data": {"alignedWords": "не список"}},
                    {"нет": "ничего знакомого"}):
        def handler(request, p=payload):
            return httpx.Response(200, json=p)

        monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
        assert asyncio.run(mc.fetch_lyric_timings("t", "a")) is None


def test_fetch_timings_never_logs_payload_or_key(monkeypatch):
    """В лог не уходят ни текст песни, ни ключ KIE.

    Ответ эндпоинта содержит весь текст песни — имена героя и гостей,
    факты о них. Ключ уходит в заголовке Authorization, и httpx кладёт URL
    запроса в текст своих исключений.
    """
    from loguru import logger

    monkeypatch.setenv("KIE_API_KEY", "secret-key-value")

    def handler(request):
        # Ошибка И персональные данные разом: соблазн залогировать
        # r.text[:200] «для диагностики» — ровно то, чего делать нельзя.
        return httpx.Response(200, json={
            "code": 500, "msg": "internal",
            "data": {"alignedWords": [{"word": "Догорал третий день",
                                       "startS": 1.0, "endS": 2.0}]}})

    written: list[str] = []
    sink_id = logger.add(written.append, level="DEBUG")
    try:
        monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
        assert asyncio.run(mc.fetch_lyric_timings("t", "a")) is None
    finally:
        logger.remove(sink_id)

    logged = "".join(written)
    assert logged, "шаг обязан оставить след в логе — иначе систематический отказ незаметен"
    assert "Догорал" not in logged, "текст песни утёк в лог"
    assert "secret-key-value" not in logged, "ключ KIE утёк в лог"


def test_fetch_timings_exception_text_does_not_leak(monkeypatch):
    """Текст исключения в лог не переписывается дословно.

    httpx кладёт в сообщение своих ошибок URL запроса, а сторонние клиенты
    случалось видеть с заголовками в repr. Логируем ТИП ошибки, поэтому
    подставная ошибка с секретом в тексте в лог попасть не может.
    """
    from loguru import logger

    monkeypatch.setenv("KIE_API_KEY", "secret-key-value")

    def handler(request):
        raise httpx.ConnectError(
            "connect failed for https://api.kie.ai?key=secret-key-value")

    written: list[str] = []
    sink_id = logger.add(written.append, level="DEBUG")
    try:
        monkeypatch.setattr(mc, "_transport_for_test", _transport(handler))
        assert asyncio.run(mc.fetch_lyric_timings("t", "a")) is None
    finally:
        logger.remove(sink_id)

    logged = "".join(written)
    assert logged, "отказ обязан быть виден в логе"
    assert "secret-key-value" not in logged, "секрет из текста ошибки утёк в лог"
