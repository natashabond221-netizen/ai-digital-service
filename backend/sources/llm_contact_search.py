"""
LLM-агент с веб-поиском для контактов компании. ЭКСПЕРИМЕНТАЛЬНО.

Использует Perplexity Sonar через OpenRouter — модель сама ходит в веб
с источниками, цитируя URL. Цена ~$1 на сотню лидов.

Главный риск: тёзки. ИНН 9726003914 (микрокомпания «АО ОБЕРОН» 70.22)
и oberon-it.ru (крупный ИТ-интегратор, другой ИНН) — разные юрлица,
но обычная LLM выдаст одни вместо других. Защита: жёсткий промпт
требует верификации ИНН на найденном источнике + возврат null
при сомнениях.

Не интегрирован в Researcher до обкатки. Запускать через CLI:

    python -m backend.sources.llm_contact_search <ИНН> [<ИНН> ...]
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.llm_router import _call_openrouter
from backend.db.models import Lead
from backend.db.session import SessionLocal

# Perplexity Sonar — заточена под web search + цитирование. $1/M input + $1/M output.
MODEL_ID = "perplexity/sonar"
TEMPERATURE = 0.1   # факты, не творчество
MAX_TOKENS = 800

SYSTEM_PROMPT = """\
Ты — исследователь контактов российских юрлиц для B2B-outreach. Твоя
задача — найти ОФИЦИАЛЬНЫЕ контакты конкретной компании по её ИНН.

КРИТИЧЕСКАЯ ПРОБЛЕМА: компании-тёзки. В России есть тысячи юрлиц с
одинаковыми названиями («Эксперт», «Альфа», «Старт», «Оберон»). У
крупной известной компании-тёзки контакты найдутся легко, но они
ОТНОСЯТСЯ К ДРУГОМУ ИНН. Твоя задача — НЕ перепутать.

ПРАВИЛА:
1. Найденные контакты считаются валидными ТОЛЬКО если на источнике
   (сайт, карточка в каталоге) явно указан НАШ ИНН — целиком, цифра в цифру.
2. Если на сайте указан другой ИНН — это другая компания, НЕ возвращай
   её контакты как ответ для нашего ИНН.
3. Если ИНН на источнике НЕ указан вообще — отдавай null. Не угадывай.
4. Если у компании нет публичного сайта (типичный кейс для микро-юрлиц) —
   честно отдавай null с причиной "no_public_presence".

ВЫХОД — СТРОГО JSON, без markdown-обёртки:
{
  "found": true|false,
  "website": "https://..." | null,
  "phone": "+7XXXXXXXXXX" | null,
  "email": "info@..." | null,
  "verified_via": "URL источника, где явно указан НАШ ИНН" | null,
  "confidence": "high" | "medium" | "low",
  "notes": "одно предложение: где нашёл и как сверил ИНН (или почему null)"
}

confidence:
- "high"   = ИНН явно совпал на официальном сайте компании
- "medium" = ИНН совпал в стороннем каталоге (rusprofile, sbis), но сайта компании нет
- "low"    = найден кандидат-сайт, но ИНН на нём не указан → лучше null чем low
"""


@dataclass
class ContactSearchResult:
    inn: str
    name: str
    found: bool = False
    website: str | None = None
    phone: str | None = None
    email: str | None = None
    verified_via: str | None = None
    confidence: str = "low"
    notes: str | None = None
    error: str | None = None
    fetched_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _build_user_prompt(inn: str, name: str, okved: str | None, region: str = "Москва") -> str:
    return (
        f"Найди публичные контакты этого юрлица:\n"
        f"- ИНН: {inn}\n"
        f"- Название: {name}\n"
        f"- ОКВЭД: {okved or '—'}\n"
        f"- Регион: {region}\n\n"
        f"Шаги:\n"
        f"1. Найди источник, где этот ИНН явно совпадает с названием.\n"
        f"2. Если у компании есть свой сайт, найди и проверь, что в подвале/реквизитах "
        f"указан ИМЕННО наш ИНН ({inn}).\n"
        f"3. Если ИНН совпал — верни сайт, телефон, email с этого источника.\n"
        f"4. Если совпадения ИНН нигде не нашёл — верни found=false с причиной.\n\n"
        f"Верни JSON по схеме из system-промпта."
    )


def _parse_json(raw: str) -> dict[str, Any] | None:
    """Распарсить JSON, терпит markdown-обёртку и преамбулы LLM."""
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(raw[start: end + 1])
    except json.JSONDecodeError:
        return None


def _inn_on_page(html: str, inn: str) -> bool:
    """ИНН встречается на странице с допуском к разделителям.

    Сайты вёрстают ИНН по-разному: «7733284010», «7733 284 010», «7733-284-010»,
    «7733&nbsp;284&nbsp;010». Толерантный поиск: 10 цифр с необязательными
    пробелами/тире между ними, в границах слова (чтобы ИНН не нашёлся как
    substring внутри ОГРН/другого числа).
    """
    if not html or not inn:
        return False
    import re
    # Заменяем неразрывные пробелы и HTML-сущности на обычный пробел.
    normalized = html.replace("&nbsp;", " ").replace("\xa0", " ")
    # Регексп: 10 цифр с необязательными разделителями, в границах слова.
    # \b на границах защищает от «6600000001 внутри 16600000001234».
    pattern = r"\b" + r"[\s\-]?".join(inn) + r"\b"
    return bool(re.search(pattern, normalized))


# Браузерные заголовки против анти-бот защиты. Не панацея (gnivc.ru
# отдаёт 403 даже с ними), но снимает 90% мелких сайтов, режущих
# дефолтный httpx-UA. Если verify всё равно False — значит, сайт
# ботозащищён, и мы НЕ считаем это доказательством, что Perplexity соврала.
_VERIFY_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}


async def verify_via_url(verified_via: str | None, inn: str) -> bool:
    """Скачать verified_via URL и проверить, что ИНН реально на странице.

    Никогда не бросает: ошибка сети → False (не верим непроверенному).
    False ≠ «Perplexity соврала»: возможно, сайт ботозащищён (403). Поэтому
    contact_finder использует website Perplexity даже при found=False/low —
    http_probe там разберётся отдельно.
    """
    if not verified_via:
        return False
    import httpx
    try:
        async with httpx.AsyncClient(
            timeout=10.0, follow_redirects=True, headers=_VERIFY_HEADERS,
        ) as client:
            resp = await client.get(verified_via)
            return _inn_on_page(resp.text, inn)
    except Exception:  # noqa: BLE001 — fail-soft на границе: любая ошибка (InvalidURL, decode, сеть) → не верим
        return False


async def search_contacts(inn: str, name: str, okved: str | None = None) -> ContactSearchResult:
    """Один вызов Perplexity Sonar по одному лиду."""
    result = ContactSearchResult(
        inn=inn, name=name, fetched_at=datetime.now(timezone.utc).isoformat()
    )
    try:
        raw = await _call_openrouter(
            model_id=MODEL_ID,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _build_user_prompt(inn, name, okved)},
            ],
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
        )
    except Exception as e:  # noqa: BLE001
        result.error = f"{type(e).__name__}: {e}"
        return result

    parsed = _parse_json(raw)
    if parsed is None:
        result.error = "non_json"
        result.notes = raw[:200]
        return result

    result.found = bool(parsed.get("found"))
    result.website = parsed.get("website") or None
    result.phone = parsed.get("phone") or None
    result.email = parsed.get("email") or None
    result.verified_via = parsed.get("verified_via") or None
    result.confidence = parsed.get("confidence") or "low"
    result.notes = parsed.get("notes") or None

    # Постпроверка: ИНН реально на verified_via? Иначе не доверяем (страховка от тёзок/выдумок).
    if result.found and result.confidence in ("high", "medium"):
        if not await verify_via_url(result.verified_via, inn):
            logger.info("perplexity: ИНН {} НЕ найден на {}, понижаю", inn, result.verified_via)
            result.confidence = "low"
            result.found = False

    return result


async def _resolve_lead_meta(inn: str) -> tuple[str, str | None]:
    """name + okved для ИНН: сначала из БД, потом fallback в DaData (для пилота)."""
    with SessionLocal() as s:
        lead = s.query(Lead).filter(Lead.inn == inn).one_or_none()
    if lead:
        return lead.name, lead.okved_main
    # Fallback: тянем напрямую из DaData. Не пишем в БД — это экспериментальный скрипт.
    # aclose() не зовём: get_dadata_client возвращает singleton, закрытие сломает
    # последующие вызовы в том же процессе.
    from backend.sources.dadata import get_dadata_client
    client = get_dadata_client()
    data = await client.find_party_by_inn(inn)
    if not data:
        return f"<ИНН {inn} не найден в DaData>", None
    name = (data.get("name") or {}).get("short_with_opf") or f"<без имени {inn}>"
    return name, data.get("okved")


async def _run_pilot(inns: list[str]) -> list[ContactSearchResult]:
    """Прогон по списку ИНН с печатью результата по каждому."""
    results: list[ContactSearchResult] = []
    for inn in inns:
        name, okved = await _resolve_lead_meta(inn)
        print(f"\n─── {name} (ИНН {inn}, ОКВЭД {okved}) ───")
        r = await search_contacts(inn, name, okved)
        results.append(r)
        if r.error:
            print(f"  ✗ error: {r.error}")
            if r.notes:
                print(f"    notes: {r.notes}")
            continue
        print(f"  found={r.found}  confidence={r.confidence}")
        print(f"  website:      {r.website or '—'}")
        print(f"  phone:        {r.phone or '—'}")
        print(f"  email:        {r.email or '—'}")
        print(f"  verified_via: {r.verified_via or '—'}")
        print(f"  notes:        {r.notes or '—'}")

    print("\n" + "=" * 70)
    valid = [r for r in results if r.found and r.confidence in ("high", "medium")]
    print(f"ИТОГО: {len(results)} запросов, {len(valid)} валидных контактов "
          f"(found=true + confidence ≥ medium)")
    return results


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    inns = sys.argv[1:]
    asyncio.run(_run_pilot(inns))
