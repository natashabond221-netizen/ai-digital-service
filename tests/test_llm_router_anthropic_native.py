"""Тесты нативного Anthropic-клиента роутера (_call_anthropic_native).

Зачем. С 13.08 прод ходит на ProxyAPI, а тот отдаёт 403 на все модели
anthropic/openai/google через OpenAI-совместимый `/openrouter/v1` — они
живут на отдельных нативных эндпоинтах. Цепочка молча спасалась фолбэком на
deepseek: девять дней ВЕСЬ текст продукта (песни, раскадровки, сценарист)
шёл на запасной модели, и никто этого не видел — фолбэк тихий.

Контракт Messages API выверен живой пробой 2026-08-22 и в трёх местах
расходится с OpenAI-форматом. Тесты держат ровно эти расхождения: их легко
сломать «упрощением» клиента до общего кода с _call_openrouter.
"""
import asyncio
import json

import httpx
import pytest

from backend.core import llm_router
from backend.core.llm_router import _build_chains, _call_anthropic_native

BASE = "https://api.proxyapi.ru/anthropic/v1"


@pytest.fixture
def native_env(monkeypatch):
    """Включает нативный маршрут и ключ, не трогая .env."""
    monkeypatch.setattr(llm_router.settings, "anthropic_native_base_url", BASE)
    monkeypatch.setattr(llm_router.settings, "openrouter_api_key", "test-key")


def _capture(monkeypatch, *, status=200, payload=None):
    """Подменяет httpx-клиент, запоминая улетевший запрос.

    Returns:
        dict, в который лягут `url`, `headers` и `json` запроса.
    """
    seen: dict = {}
    body = payload if payload is not None else {
        "content": [{"type": "text", "text": "  Работает  "}]}

    class _Resp:
        status_code = status
        text = json.dumps(body, ensure_ascii=False)

        @staticmethod
        def json():
            return body

    class _Client:
        def __init__(self, **kw):
            seen["timeout"] = kw.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            seen.update(url=url, headers=headers, json=json)
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    return seen


def test_system_uehat_otdelnym_polem(native_env, monkeypatch):
    """`system` идёт полем верхнего уровня, а не ролью в messages.

    Системная реплика внутри `messages` даёт у Messages API 400.
    """
    seen = _capture(monkeypatch)
    asyncio.run(_call_anthropic_native(
        "claude-sonnet-5",
        [{"role": "system", "content": "Ты редактор."},
         {"role": "user", "content": "привет"}],
        temperature=0.5, max_tokens=100))

    assert seen["json"]["system"] == "Ты редактор."
    assert seen["json"]["messages"] == [{"role": "user", "content": "привет"}]
    assert all(m["role"] != "system" for m in seen["json"]["messages"])


def test_avtorizaciya_bearer_a_ne_x_api_key(native_env, monkeypatch):
    """Ключ ProxyAPI шлётся как Bearer.

    У самой Anthropic заголовок `x-api-key`, но здесь ключ от ProxyAPI —
    с `x-api-key` соединение висит до таймаута без внятной ошибки.
    """
    seen = _capture(monkeypatch)
    asyncio.run(_call_anthropic_native("claude-sonnet-5",
                                 [{"role": "user", "content": "ok"}],
                                 temperature=0.5, max_tokens=10))

    assert seen["headers"]["Authorization"] == "Bearer test-key"
    assert "x-api-key" not in seen["headers"]
    assert seen["headers"]["anthropic-version"] == llm_router.ANTHROPIC_VERSION


def test_otvet_beryotsya_iz_content(native_env, monkeypatch):
    """Ответ лежит в content[0].text, а не в choices[0].message.content."""
    seen = _capture(monkeypatch)
    out = asyncio.run(_call_anthropic_native("claude-sonnet-5",
                                       [{"role": "user", "content": "ok"}],
                                       temperature=0.5, max_tokens=10))

    assert out == "Работает"          # и обрезаны пробелы
    assert seen["url"] == f"{BASE}/messages"


def test_thinking_blok_propuskaetsya(native_env, monkeypatch):
    """Ответ берётся из блока `text`, даже если первым идёт `thinking`.

    Прод 22.08: модель возвращает рассуждение отдельным блоком, и он идёт
    ПЕРВЫМ. Жёсткий `content[0]["text"]` падал на KeyError и выбрасывал уже
    готовый ответ — после 50 с ожидания, с молчаливым уходом на deepseek.
    """
    _capture(monkeypatch, payload={"content": [
        {"type": "thinking", "thinking": "прикидываю рифмы"},
        {"type": "text", "text": "  Готовый текст  "},
    ]})
    out = asyncio.run(_call_anthropic_native(
        "claude-sonnet-5", [{"role": "user", "content": "ok"}],
        temperature=1.0, max_tokens=10))

    assert out == "Готовый текст"


def test_otvet_bez_tekstovogo_bloka_ponyatnaya_oshibka(native_env, monkeypatch):
    """Только thinking, без text — RuntimeError, а не тихая пустая строка."""
    _capture(monkeypatch, payload={"content": [
        {"type": "thinking", "thinking": "думаю"}]})

    with pytest.raises(RuntimeError, match="неожиданный формат"):
        asyncio.run(_call_anthropic_native(
            "claude-sonnet-5", [{"role": "user", "content": "ok"}],
            temperature=1.0, max_tokens=10))


def test_temperature_ne_uhodit_kogda_ne_1(native_env, monkeypatch):
    """Нестандартная temperature НЕ шлётся: модель отвечает на неё 400.

    Прод 22.08: `temperature` у claude-sonnet-5 deprecated, дефолт роутера
    0.7 — и весь task_type=content падал на deepseek с 400 «`temperature` is
    deprecated for this model». Проверено живьём: 0.7 → 400, 1.0 → 200.
    """
    seen = _capture(monkeypatch)
    asyncio.run(_call_anthropic_native(
        "claude-sonnet-5", [{"role": "user", "content": "ok"}],
        temperature=0.7, max_tokens=10))

    assert "temperature" not in seen["json"]


def test_temperature_1_prohodit(native_env, monkeypatch):
    """temperature=1.0 модель принимает — её шлём как есть."""
    seen = _capture(monkeypatch)
    asyncio.run(_call_anthropic_native(
        "claude-sonnet-5", [{"role": "user", "content": "ok"}],
        temperature=1.0, max_tokens=10))

    assert seen["json"]["temperature"] == 1.0


def test_bez_bazy_marshrut_vyklyuchen(monkeypatch):
    """Пустой ANTHROPIC_NATIVE_BASE_URL — понятный отказ, а не запрос в никуда."""
    monkeypatch.setattr(llm_router.settings, "anthropic_native_base_url", None)
    monkeypatch.setattr(llm_router.settings, "openrouter_api_key", "test-key")

    with pytest.raises(RuntimeError, match="ANTHROPIC_NATIVE_BASE_URL"):
        asyncio.run(_call_anthropic_native(
            "claude-sonnet-5", [{"role": "user", "content": "ok"}],
            temperature=0.5, max_tokens=10))


def test_http_oshibka_podnimaetsya_dlya_fallbacka(native_env, monkeypatch):
    """Не-200 → RuntimeError: его ловит цикл fallback'а в acomplete."""
    _capture(monkeypatch, status=403, payload={"detail": "denied"})

    with pytest.raises(RuntimeError, match="403"):
        asyncio.run(_call_anthropic_native(
            "claude-sonnet-5", [{"role": "user", "content": "ok"}],
            temperature=0.5, max_tokens=10))


def test_chuzhoy_format_otveta_ne_padaet_keyerror(native_env, monkeypatch):
    """Ответ без content — RuntimeError, а не голый KeyError наверх."""
    _capture(monkeypatch, payload={"choices": [{"message": {"content": "x"}}]})

    with pytest.raises(RuntimeError, match="неожиданный формат"):
        asyncio.run(_call_anthropic_native(
            "claude-sonnet-5", [{"role": "user", "content": "ok"}],
            temperature=0.5, max_tokens=10))


def test_cepochki_berut_nativnyy_marshrut(monkeypatch):
    """При заданной базе Claude во ВСЕХ цепочках идёт нативным маршрутом.

    Регресс, найденный 22.08: имя `openrouter/anthropic/claude-sonnet-5` было
    захардкожено мимо переменной `claude_sonnet` в `content` и `vision` —
    правильная настройка их бы не переключила, а content обслуживает песни,
    раскадровки и сценариста.
    """
    monkeypatch.setattr(llm_router.settings, "anthropic_native_base_url", BASE)
    monkeypatch.setattr(llm_router.settings, "anthropic_api_key", None)
    chains = _build_chains()

    claude = [m for models in chains.values() for m in models if "claude" in m]
    assert claude, "Claude пропал из цепочек"
    assert all(m.startswith("anthropic-native/") for m in claude), (
        f"мимо нативного маршрута: {[m for m in claude if not m.startswith('anthropic-native/')]}")
    # Резерв другого провайдера у content остался — Claude не единственный.
    assert any("deepseek" in m for m in chains["content"][1:])


def test_bez_bazy_cepochki_kak_ranshe(monkeypatch):
    """Пустая база — цепочки те же, что до фичи (безопасный откат)."""
    monkeypatch.setattr(llm_router.settings, "anthropic_native_base_url", None)
    monkeypatch.setattr(llm_router.settings, "anthropic_api_key", None)
    chains = _build_chains()

    assert chains["content"][0] == "openrouter/anthropic/claude-sonnet-5"
