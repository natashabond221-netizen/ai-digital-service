"""
ПТПП — парсер реестра членов Пермской торгово-промышленной палаты.

Источник: https://permtpp.ru/members/ — каталог по рубрикам.
Структура: /members/ → список рубрик → /members/<rubric>/ → список карточек →
/members/<rubric>/<company-slug>/ → карточка с контактами.

Это региональный аналог AKAR: ассоциация уже отфильтровала живые компании,
имеющие реальное представительство в Перми. ICP-фильтр (3-12M₽ выручка,
штат от 2 и т.д.) применяется в importer'е через DaData; парсер сам по себе
никого не отсекает кроме явных ИП-физлиц.

ВАЖНО: сайт использует самоподписанный сертификат Bitrix — httpx ходит с
verify=False. Это допустимо для публичного реестра без аутентификации.
"""
from __future__ import annotations

import asyncio
import html as html_lib
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from loguru import logger

PERMTPP_ROOT = "https://permtpp.ru"
PERMTPP_MEMBERS_URL = f"{PERMTPP_ROOT}/members/"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "AI-Digital-Service-Researcher/1.0"
)
TIMEOUT_S = 20.0

# Параллельность HTTP-запросов к permtpp.ru. Bitrix-сайт под нагрузкой легко
# отвечает 502 — держим скромный лимит.
DEFAULT_CONCURRENCY = 4

# Кириллические суффиксы отчеств — надёжный признак того, что slug это ИП-ФИО,
# а не название юрлица. Используем для исключения физлиц-ИП без юрлица.
PATRONYMIC_SUFFIXES = (
    "ovich", "evich", "ich",       # мужские
    "ovna", "evna", "ichna", "inichna",  # женские
)
IP_PREFIX_RE = re.compile(r"^ip[_-]")

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+", re.IGNORECASE)
PHONE_RE = re.compile(
    r"(?:\+7|8)\s*\(?\s*\d{3}\s*\)?\s*\d{3}[\s-]?\d{2}[\s-]?\d{2}"
)


@dataclass
class PermTppCompany:
    """Распарсенная карточка члена ПТПП. ИНН берётся отдельно через DaData."""
    name: str                      # из <h1> страницы карточки
    slug: str                      # company-slug из URL
    rubric_slug: str               # rubric-slug из URL
    rubric_title: str | None       # человекочитаемое имя рубрики
    source_url: str                # полный URL карточки
    website: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    description: str | None = None
    fetched_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ParseStats:
    rubrics_fetched: int = 0
    rubrics_failed: int = 0
    companies_listed: int = 0
    companies_fetched: int = 0
    companies_failed: int = 0
    filtered_ip_individuals: int = 0
    examples_skipped_ip: list[str] = field(default_factory=list)


def _strip_tags(s: str) -> str:
    return re.sub(r"<[^>]+>", " ", s)


def _normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _looks_like_ip_individual(slug: str) -> bool:
    """True если slug выглядит как ФИО физлица-ИП.

    Признаки:
    - явный префикс `ip_`
    - три и более токенов, при этом последний оканчивается на отчественный суффикс
      ('-ovich', '-evna' и т.д. в латинской транслитерации)
    """
    s = slug.lower()
    if IP_PREFIX_RE.match(s):
        return True
    parts = s.split("_")
    if len(parts) < 3:
        return False
    last = parts[-1].rstrip("_")
    return any(last.endswith(suf) for suf in PATRONYMIC_SUFFIXES)


def parse_rubrics(html: str) -> list[tuple[str, str]]:
    """Из главной /members/ извлечь список (slug, title) рубрик.

    На странице много дубликатов (меню + основная часть) — дедуплицируем по slug.
    """
    pattern = re.compile(
        r'href="/members/([a-z0-9_-]+)/"[^<]*>\s*([^<]+?)\s*</a>',
        re.IGNORECASE,
    )
    seen: dict[str, str] = {}
    for slug, title in pattern.findall(html):
        if slug == "filter":  # служебная ссылка пагинатора
            continue
        title_clean = _normalize_ws(title)
        # Берём самое длинное (= наиболее осмысленное) название для slug
        if slug not in seen or len(title_clean) > len(seen[slug]):
            seen[slug] = title_clean
    return sorted(seen.items())


def parse_company_slugs(html: str, rubric_slug: str) -> list[str]:
    """Из страницы рубрики выдать список slug'ов карточек (без ИП-физлиц)."""
    pattern = re.compile(
        rf'href="/members/{re.escape(rubric_slug)}/([a-z0-9_-]+)/"',
        re.IGNORECASE,
    )
    seen: set[str] = set()
    for m in pattern.finditer(html):
        slug = m.group(1)
        if slug in ("filter", "clear", "apply"):
            continue
        seen.add(slug)
    return sorted(seen)


def parse_company_card(html: str, slug: str, rubric_slug: str, rubric_title: str | None) -> PermTppCompany:
    """Распарсить HTML карточки одной компании."""
    source_url = f"{PERMTPP_ROOT}/members/{rubric_slug}/{slug}/"

    # h1 — название
    h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S | re.I)
    name = _normalize_ws(_strip_tags(h1_match.group(1))) if h1_match else slug
    # HTML-entities (&quot;, &amp;, &nbsp;) → нормальные символы
    name = html_lib.unescape(name)

    # Убираем <script>/<style> прежде чем выколупывать контакты — там много мусора
    body = re.sub(r"<script.*?</script>", " ", html, flags=re.S | re.I)
    body = re.sub(r"<style.*?</style>", " ", body, flags=re.S | re.I)

    # Email: пропускаем permtpp.ru и technical-аккаунты bitrix
    emails = [
        e for e in EMAIL_RE.findall(body)
        if "permtpp" not in e.lower() and "bitrixsoft" not in e.lower()
    ]
    email = emails[0] if emails else None

    # Телефон: первый осмысленный (длина 11 цифр после нормализации)
    phone = None
    for raw in PHONE_RE.findall(body):
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 11:
            phone = raw.strip()
            break

    # Website: первая внешняя ссылка не из чёрного списка
    website = None
    BLACKLIST = (
        "permtpp.ru", "bitrix", "tpprf.ru", "vktpp.ru",
        "yandex", "mail.ru", "vk.com", "google",
        "facebook", "instagram", "t.me", "wa.me", "whatsapp",
        "rutube.ru", "youtube.com", "ok.ru",
    )
    for url in re.findall(r'href="(https?://[^"]+)"', body):
        host = urlparse(url).netloc.lower()
        if not host:
            continue
        if any(b in host for b in BLACKLIST):
            continue
        website = url.strip()
        break

    # Адрес — ищем по типичному паттерну "614xxx, Пермь, ..." или "Пермский край ..."
    address = None
    addr_match = re.search(
        r"\b\d{6}[\s,]+(?:[А-ЯЁ][а-яё]+(?:\s+край|ская\s+обл)?\s*,?\s*)?(?:г\.?\s*)?Пермь[^<\n]{5,200}",
        body,
    )
    if addr_match:
        address = _normalize_ws(addr_match.group(0))[:300]

    # Описание — оставим None в MVP. Опционально вытащить можно из <meta description>.
    description = None

    return PermTppCompany(
        name=name,
        slug=slug,
        rubric_slug=rubric_slug,
        rubric_title=rubric_title,
        source_url=source_url,
        website=website,
        email=email,
        phone=phone,
        address=address,
        description=description,
        fetched_at=datetime.now(timezone.utc).isoformat(),
    )


# ════════════════════════════════════════════════════════════════════════
# Async HTTP-обвязка
# ════════════════════════════════════════════════════════════════════════


def _make_client() -> httpx.AsyncClient:
    """ПТПП использует самоподписанный сертификат Bitrix — нужно verify=False."""
    return httpx.AsyncClient(
        timeout=TIMEOUT_S,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
        verify=False,
        follow_redirects=True,
    )


async def _fetch_text(client: httpx.AsyncClient, url: str) -> str | None:
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.text
    except httpx.HTTPError as e:
        logger.warning("permtpp fetch failed {}: {}", url, e)
        return None


async def fetch_rubrics() -> list[tuple[str, str]]:
    """Скачать главную /members/ и вернуть список (slug, title) рубрик."""
    async with _make_client() as client:
        html = await _fetch_text(client, PERMTPP_MEMBERS_URL)
    if not html:
        return []
    rubrics = parse_rubrics(html)
    logger.info("ПТПП: распарсено {} рубрик", len(rubrics))
    return rubrics


async def fetch_companies_for_rubric(
    rubric_slug: str,
    rubric_title: str | None = None,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> tuple[list[PermTppCompany], ParseStats]:
    """Скачать одну рубрику + все её карточки. Возвращает (companies, stats)."""
    stats = ParseStats()
    async with _make_client() as client:
        list_html = await _fetch_text(client, f"{PERMTPP_ROOT}/members/{rubric_slug}/")
        if not list_html:
            stats.rubrics_failed += 1
            return [], stats
        stats.rubrics_fetched += 1

        slugs = parse_company_slugs(list_html, rubric_slug)
        stats.companies_listed = len(slugs)

        targets: list[str] = []
        for s in slugs:
            if _looks_like_ip_individual(s):
                stats.filtered_ip_individuals += 1
                if len(stats.examples_skipped_ip) < 10:
                    stats.examples_skipped_ip.append(s)
                continue
            targets.append(s)

        sem = asyncio.Semaphore(concurrency)
        results: list[PermTppCompany] = []

        async def _one(slug: str) -> None:
            async with sem:
                url = f"{PERMTPP_ROOT}/members/{rubric_slug}/{slug}/"
                html = await _fetch_text(client, url)
            if not html:
                stats.companies_failed += 1
                return
            try:
                company = parse_company_card(html, slug, rubric_slug, rubric_title)
            except Exception:  # noqa: BLE001
                logger.exception("permtpp: parse card failed for {}", url)
                stats.companies_failed += 1
                return
            stats.companies_fetched += 1
            results.append(company)

        await asyncio.gather(*(_one(s) for s in targets))

    return results, stats


async def fetch_companies_for_rubrics(
    rubric_slugs: list[str],
    concurrency: int = DEFAULT_CONCURRENCY,
) -> tuple[list[PermTppCompany], ParseStats]:
    """Прогнать несколько рубрик последовательно (чтобы не задавить permtpp)."""
    # Сначала вытащим titles
    rubrics_index = dict(await fetch_rubrics())

    total = ParseStats()
    all_companies: list[PermTppCompany] = []
    for slug in rubric_slugs:
        title = rubrics_index.get(slug)
        companies, stats = await fetch_companies_for_rubric(
            slug, rubric_title=title, concurrency=concurrency,
        )
        all_companies.extend(companies)

        total.rubrics_fetched += stats.rubrics_fetched
        total.rubrics_failed += stats.rubrics_failed
        total.companies_listed += stats.companies_listed
        total.companies_fetched += stats.companies_fetched
        total.companies_failed += stats.companies_failed
        total.filtered_ip_individuals += stats.filtered_ip_individuals
        total.examples_skipped_ip.extend(
            stats.examples_skipped_ip[:max(0, 10 - len(total.examples_skipped_ip))]
        )
        logger.info(
            "ПТПП рубрика {!r}: получено {} карточек (отфильтровано ИП-ФИО: {})",
            slug, stats.companies_fetched, stats.filtered_ip_individuals,
        )
    return all_companies, total


# ════════════════════════════════════════════════════════════════════════
# CLI
# ════════════════════════════════════════════════════════════════════════


if __name__ == "__main__":
    import sys

    # CLI режимы:
    #   python -m backend.sources.permtpp_parser              — список рубрик
    #   python -m backend.sources.permtpp_parser <rubric>     — карточки одной рубрики
    #   python -m backend.sources.permtpp_parser <r1> <r2> .. — несколько рубрик
    if len(sys.argv) == 1:
        rubrics = asyncio.run(fetch_rubrics())
        print(f"\nВсего рубрик: {len(rubrics)}\n")
        for slug, title in rubrics:
            print(f"  {slug:60} {title}")
    else:
        target_slugs = sys.argv[1:]
        companies, stats = asyncio.run(fetch_companies_for_rubrics(target_slugs))
        print()
        print("=" * 70)
        print(f"ПТПП ПАРСИНГ ИТОГИ ({', '.join(target_slugs)}):")
        print(f"  Рубрик получено:      {stats.rubrics_fetched}")
        print(f"  Карточек найдено:     {stats.companies_listed}")
        print(f"  Карточек распарсено:  {stats.companies_fetched}")
        print(f"  Отфильтровано ИП-ФИО: {stats.filtered_ip_individuals}")
        print(f"  Не удалось:           {stats.companies_failed}")
        if stats.examples_skipped_ip:
            print(f"  ИП примеры:          {stats.examples_skipped_ip[:5]}")
        print()
        print("Первые 15 распарсенных компаний:")
        for c in companies[:15]:
            print(f"  {c.name[:45]:45}  site={c.website or '—':28}  email={c.email or '—'}")
        with_site = sum(1 for c in companies if c.website)
        with_email = sum(1 for c in companies if c.email)
        with_phone = sum(1 for c in companies if c.phone)
        n = len(companies) or 1
        print()
        print(f"С website: {with_site} ({with_site*100//n}%)")
        print(f"С email:   {with_email} ({with_email*100//n}%)")
        print(f"С phone:   {with_phone} ({with_phone*100//n}%)")
