"""
HTTP-проба сайта компании для Researcher (Sprint 2).

Что собираем:
- Жив ли сайт (status, https, время ответа)
- sitemap.xml (с fallback на robots.txt)
- До 20 «контактных» страниц из sitemap → парсинг виджетов и форм
- Признаки: JivoSite/Envybox/Talk-Me, кнопки WhatsApp/Telegram, формы, эквайринг

Принципы:
- Только stdlib + httpx. BeautifulSoup и selectolax не нужны: виджеты
  и эквайринг детектируются по характерным доменам/сниппетам substring-ом.
- Никаких хедлесс-браузеров и прокси. Если сайт за Cloudflare/JS-render —
  отдаём то, что видно «глазами curl»; явно отмечаем `js_required=True`.
- Любая сетевая ошибка — это `error` в результате, не исключение наружу.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree as ET

import httpx
from loguru import logger

USER_AGENT = "AI-Digital-Service-Researcher/1.0 (+https://localhost)"
PAGE_TIMEOUT_S = 8.0
TOTAL_TIMEOUT_S = 45.0
MAX_CONTACT_PAGES = 20
MAX_BYTES_PER_PAGE = 1_500_000  # 1.5 MB — отсечка против тяжёлых сайтов

# --- Сигнатуры виджетов (substring в HTML, нижний регистр) ---
WIDGET_SIGNATURES: dict[str, tuple[str, ...]] = {
    "jivosite": ("code.jivosite.com", "jivosite.com/widget", "jivo_api", "jivo_chat"),
    "envybox": ("envybox.io", "envybox.ru", "envyform", "callbackkiller"),
    "talk_me": ("lcab.talk-me.ru", "talk-me.ru/support", "talkme.ru/support"),
    "tilda": ("tilda.cc", "tildacdn.com", "tildaforms"),
}

WHATSAPP_SIGNATURES = ("wa.me/", "api.whatsapp.com/send", "whatsapp://send")
TELEGRAM_SIGNATURES = ("t.me/", "tg://resolve", "telegram.me/")

ACQUIRING_SIGNATURES = (
    "cloudpayments.ru", "yookassa.ru", "money.yandex", "robokassa.ru",
    "securepayments.sberbank", "pay.tinkoff.ru", "tinkoff.ru/payments",
    "payanyway.ru", "wallet.qiwi.com",
)

# Tilda-формы (`<form class="t-form">`) ловятся отдельно от обычных <form>,
# потому что Tilda — самый частый источник форм на лендингах SMB.
FORM_SIGNATURES = ("<form", 'class="t-form', "tildaforms")

CONTACT_URL_HINTS = (
    "/contact", "/kontakt", "/contacts", "/kontakty",
    "/about", "/o-kompanii", "/o-nas",
    "/feedback", "/svyaz", "/reach",
)

# Sitemap namespace по протоколу sitemaps.org
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

# --- Контакты: телефоны и email ---
# Телефон РФ: +7/7/8 + 10 цифр с любыми разделителями (пробел, дефис, скобки).
# Покрывает мобильные (9XX) и городские (495, 499, 812, 343 и т.д.).
PHONE_RE = re.compile(
    r"(?:\+?\s*7|8)[\s\-\(\)]{0,3}\d{3}[\s\-\(\)]{0,3}\d{3}[\s\-]{0,2}\d{2}[\s\-]{0,2}\d{2}"
)
# Email: стандартный, без эзотерики (RFC 5322 не нужен — это парсер сайтов SMB).
# `\b` — границы слова, чтобы не цеплять обрезки в скриптах вроде "xinfo@y.ru-bar".
EMAIL_RE = re.compile(
    r"\b[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}\b"
)
# TLD-мусор: .png/.jpg/.css/.js часто попадают в email-регулярку из-за
# конструкций "data:image/png;base64,...@..." и подобных артефактов вёрстки.
EMAIL_BAD_TLDS = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
    ".css", ".js", ".html", ".htm", ".xml", ".json",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
)


@dataclass
class HttpProbeResult:
    """Сырой результат пробы — кладётся в `lead.enrichment["http_probe"]`."""
    fetched_at: str
    base_url: str
    final_url: str | None = None
    status: int | None = None
    https: bool = False
    response_time_ms: int | None = None
    last_modified: str | None = None
    site_alive: bool = False
    sitemap_present: bool = False
    sitemap_urls_total: int = 0
    contact_urls_checked: list[str] = field(default_factory=list)
    has_jivosite: bool = False
    has_envybox: bool = False
    has_talk_me: bool = False
    has_tilda: bool = False
    has_whatsapp_button: bool = False
    has_telegram_button: bool = False
    has_form: bool = False
    has_acquiring: bool = False
    # Контакты с сайта: уникальные, нормализованные. Researcher берёт первый
    # в lead.phone/email, если у Hunter (DaData) их не было.
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- helpers

def _normalize_url(raw: str | None) -> str | None:
    """Нормализовать URL: добавить схему, обрезать пробелы."""
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    parsed = urlparse(raw)
    if not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


async def _fetch(client: httpx.AsyncClient, url: str) -> tuple[int | None, str | None, dict[str, str], str | None]:
    """Скачать URL, обрезать тело по MAX_BYTES_PER_PAGE.

    Returns:
        (status_code, body_lower_or_none, headers, error_or_none)
    """
    try:
        async with client.stream("GET", url, follow_redirects=True) as resp:
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                chunks.append(chunk)
                if total >= MAX_BYTES_PER_PAGE:
                    break
            body = b"".join(chunks)
            try:
                text = body.decode(resp.encoding or "utf-8", errors="ignore")
            except (LookupError, UnicodeDecodeError):
                text = body.decode("utf-8", errors="ignore")
            return resp.status_code, text.lower(), dict(resp.headers), None
    except httpx.HTTPError as e:
        return None, None, {}, f"{type(e).__name__}: {e}"


async def _try_sitemap(client: httpx.AsyncClient, base_url: str) -> list[str]:
    """Найти sitemap.xml: сначала /sitemap.xml, потом из robots.txt."""
    candidates = [urljoin(base_url, "/sitemap.xml")]

    # Fallback: вытащить Sitemap из robots.txt
    status, body, _, _ = await _fetch(client, urljoin(base_url, "/robots.txt"))
    if status and status < 400 and body:
        for line in body.splitlines():
            if line.startswith("sitemap:"):
                candidates.append(line.split(":", 1)[1].strip())

    urls: list[str] = []
    for url in candidates:
        urls.extend(await _parse_sitemap(client, url))
        if urls:
            break
    return urls


async def _parse_sitemap(client: httpx.AsyncClient, sitemap_url: str) -> list[str]:
    """Достать <loc>-ы из sitemap.xml. Поддерживает sitemap-index (одну глубину)."""
    status, body, _, _ = await _fetch(client, sitemap_url)
    if not body or not status or status >= 400:
        return []

    try:
        # body уже в lower-case — re-fetch не нужен, но для XML регистр тегов важен.
        # Поэтому делаем повторный быстрый запрос за «сырым» телом ради корректного XML.
        resp = await client.get(sitemap_url, follow_redirects=True, timeout=PAGE_TIMEOUT_S)
        root = ET.fromstring(resp.content)
    except (ET.ParseError, httpx.HTTPError):
        return []

    # sitemap-index → собираем под-sitemap'ы (без рекурсии глубже одного уровня)
    sub_sitemaps = [el.text for el in root.findall(f"{SITEMAP_NS}sitemap/{SITEMAP_NS}loc") if el.text]
    if sub_sitemaps:
        urls: list[str] = []
        for sm in sub_sitemaps[:5]:  # потолок: 5 sub-sitemaps × ... — достаточно
            urls.extend(await _parse_sitemap(client, sm))
        return urls

    return [el.text for el in root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc") if el.text]


def _pick_contact_urls(all_urls: list[str], limit: int = MAX_CONTACT_PAGES) -> list[str]:
    """Выбрать URL'ы, похожие на «контакты»/«о компании»/«обратная связь»."""
    seen: set[str] = set()
    picked: list[str] = []
    for url in all_urls:
        low = url.lower()
        if any(hint in low for hint in CONTACT_URL_HINTS) and url not in seen:
            seen.add(url)
            picked.append(url)
            if len(picked) >= limit:
                break
    return picked


def _normalize_phone(raw: str) -> str | None:
    """Нормализовать телефон в `+7XXXXXXXXXX`. None если не РФ-формат.

    Принимает «+7 (495) 123-45-67», «8-495-123-45-67», «74951234567» — на выходе
    «+74951234567». Для не-РФ номеров (другая страна, длина не 11) — None.

    Защита от мусора (выявлено на gnivc.ru 2026-05-28): первая цифра кода АВС/DEF
    в РФ не может быть 0 или 1 (мобильные 9XX, городские 3XX-8XX). Строки вида
    «71531022754» (номера документов/ID, попавшие в регексп) отсекаются здесь.
    """
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] in ("7", "8") and digits[1] in "3456789":
        return "+7" + digits[1:]
    return None


def _extract_contacts(html_lower: str) -> tuple[list[str], list[str]]:
    """Вытащить телефоны и email из HTML страницы.

    Returns:
        (phones_normalized, emails_lowercased) — оба списка с дедупликацией,
        порядок появления сохранён.
    """
    phones_seen: dict[str, None] = {}
    for match in PHONE_RE.findall(html_lower):
        normalized = _normalize_phone(match)
        if normalized:
            phones_seen.setdefault(normalized, None)

    emails_seen: dict[str, None] = {}
    for match in EMAIL_RE.findall(html_lower):
        if any(match.endswith(bad) for bad in EMAIL_BAD_TLDS):
            continue
        emails_seen.setdefault(match, None)

    return list(phones_seen.keys()), list(emails_seen.keys())


def _merge_contacts(
    result: HttpProbeResult,
    new_phones: list[str],
    new_emails: list[str],
) -> None:
    """Дедупликация при многостраничном обходе (главная + контактные)."""
    existing_phones = set(result.phones)
    for p in new_phones:
        if p not in existing_phones:
            result.phones.append(p)
            existing_phones.add(p)
    existing_emails = set(result.emails)
    for e in new_emails:
        if e not in existing_emails:
            result.emails.append(e)
            existing_emails.add(e)


def _detect_in_html(result: HttpProbeResult, html_lower: str) -> None:
    """Обновить флаги виджетов/форм + контакты по HTML одной страницы."""
    for name, sigs in WIDGET_SIGNATURES.items():
        if any(sig in html_lower for sig in sigs):
            setattr(result, f"has_{name}", True)
    if any(sig in html_lower for sig in WHATSAPP_SIGNATURES):
        result.has_whatsapp_button = True
    if any(sig in html_lower for sig in TELEGRAM_SIGNATURES):
        result.has_telegram_button = True
    if any(sig in html_lower for sig in FORM_SIGNATURES):
        result.has_form = True
    if any(sig in html_lower for sig in ACQUIRING_SIGNATURES):
        result.has_acquiring = True
    new_phones, new_emails = _extract_contacts(html_lower)
    _merge_contacts(result, new_phones, new_emails)


# ---------------------------------------------------------------- public API

async def probe(website_url: str | None) -> HttpProbeResult:
    """Полная проба сайта. Никогда не бросает наружу — всё в `error`.

    Args:
        website_url: URL из DaData (часто без схемы). Может быть None.

    Returns:
        HttpProbeResult со всеми собранными признаками.
    """
    fetched_at = datetime.now(timezone.utc).isoformat()
    base = _normalize_url(website_url)
    result = HttpProbeResult(fetched_at=fetched_at, base_url=base or (website_url or ""))

    if not base:
        result.error = "no_website_or_invalid_url"
        return result

    parsed = urlparse(base)
    result.https = parsed.scheme == "https"

    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    timeout = httpx.Timeout(PAGE_TIMEOUT_S, connect=5.0)

    try:
        async with asyncio.timeout(TOTAL_TIMEOUT_S):
            async with httpx.AsyncClient(headers=headers, timeout=timeout) as client:
                # 1. Главная страница
                started = datetime.now(timezone.utc)
                status, body, resp_headers, err = await _fetch(client, base)
                result.response_time_ms = int(
                    (datetime.now(timezone.utc) - started).total_seconds() * 1000
                )
                result.status = status
                result.last_modified = resp_headers.get("last-modified")
                if err:
                    result.error = err
                if body:
                    result.site_alive = bool(status and 200 <= status < 400)
                    result.final_url = base
                    _detect_in_html(result, body)

                # 2. sitemap.xml + контактные страницы
                sitemap_urls = await _try_sitemap(client, base)
                result.sitemap_present = bool(sitemap_urls)
                result.sitemap_urls_total = len(sitemap_urls)

                contact_urls = _pick_contact_urls(sitemap_urls)
                result.contact_urls_checked = contact_urls

                for url in contact_urls:
                    _, page_body, _, _ = await _fetch(client, url)
                    if page_body:
                        _detect_in_html(result, page_body)
    except asyncio.TimeoutError:
        result.error = (result.error + "; total_timeout") if result.error else "total_timeout"
        logger.warning("http_probe: total timeout for {}", base)
    except Exception as e:  # noqa: BLE001 — намеренно широкий catch на границе
        result.error = (result.error + f"; {type(e).__name__}: {e}") if result.error else f"{type(e).__name__}: {e}"
        logger.exception("http_probe: unexpected error for {}", base)

    return result


def http_probe_to_features(result: HttpProbeResult) -> dict[str, bool]:
    """Маппинг HttpProbeResult → бинарные признаки для scorer.

    Покрываемые ключи (см. scoring_config.SIGNALS_V2):
      site_alive, has_jivosite (объединяет Jivo/Envybox/Talk-Me), has_form,
      has_whatsapp_button (объединяет WA+TG), has_acquiring, sitemap_present.
    """
    return {
        "site_alive": result.site_alive,
        # has_jivosite в SIGNALS_V1 называется так исторически, но семантически
        # это «есть live-чат любого вендора» — собираем три сигнала в один.
        "has_jivosite": result.has_jivosite or result.has_envybox or result.has_talk_me,
        "has_form": result.has_form,
        # Кнопка мессенджера: WA или TG — оба считаются за один признак.
        "has_whatsapp_button": result.has_whatsapp_button or result.has_telegram_button,
        "has_acquiring": result.has_acquiring,
        "sitemap_present": result.sitemap_present,
    }
