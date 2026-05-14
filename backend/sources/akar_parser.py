"""
AKAR — парсер списка членов Ассоциации коммуникационных агентств России.

Источник: https://akarussia.ru/about/members/ (~260 агентств).
Это «партизанская база» — ассоциация уже отфильтровала живые компании
с реальными сайтами. Hunter теперь стартует отсюда, не из ЕГРЮЛ.

Структура HTML:
    <div class="main_partners__block--item">
        <img src=".../<slug>_logo-X.png" alt="<возможно имя>">
        <a href="https://<website>/" target="_blank">
            <div class="main_partners__block--item--hover">
                <p>Краткое описание агентства.</p>
            </div>
        </a>
    </div>

Из каждого блока вытаскиваем: website, описание, имя (из alt или slug логотипа).
ИНН добываем потом отдельно через DaData suggest_party по имени.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from loguru import logger

AKAR_MEMBERS_URL = "https://akarussia.ru/about/members/"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "AI-Digital-Service-Researcher/1.0"
)
TIMEOUT_S = 15.0

# Каждый член ассоциации — отдельный блок. Нежадный (?) match по
# содержимому до закрывающего </div>, который относится именно к item.
# Закрывающий </div> определяется парой: до следующего открывающего
# main_partners__block--item или до конца секции.
ITEM_RE = re.compile(
    r'<div class="main_partners__block--item">(.+?)</a>\s*</div>',
    re.DOTALL,
)
IMG_RE = re.compile(r'<img\s+src="([^"]+)"\s+alt="([^"]*)"', re.IGNORECASE)
LINK_RE = re.compile(r'<a\s+href="([^"]+)"', re.IGNORECASE)
DESC_RE = re.compile(r'<p>(.+?)</p>', re.DOTALL | re.IGNORECASE)


@dataclass
class AkarMember:
    """Распарсенный член AKAR — что ещё нужно дотянуть из DaData (ИНН, ОКВЭД)."""
    name_guess: str           # имя из alt или slug
    website: str | None
    description: str | None
    logo_url: str | None
    fetched_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _slug_from_logo(logo_url: str | None) -> str | None:
    """Из 'https://akarussia.ru/wp-content/uploads/2024/10/19agency84_logo-1.png'
    достать '19agency84' (slug имени агентства).
    """
    if not logo_url:
        return None
    fname = logo_url.rsplit("/", 1)[-1]
    # отрезаем '_logo-...png' / '-e<digits>.png' и подобное
    base = re.sub(r'(_logo[-\w]*|_\d+|-e\d+)?\.\w{2,4}$', '', fname)
    base = base.strip('-_')
    return base or None


def _domain_from_url(url: str | None) -> str | None:
    """https://19agency84.ru/path → '19agency84.ru'"""
    if not url:
        return None
    try:
        return urlparse(url).netloc.replace("www.", "") or None
    except Exception:  # noqa: BLE001
        return None


def _strip_html(s: str) -> str:
    """Убрать вложенные теги из описания (бывают <span>, <br/>)."""
    return re.sub(r'<[^>]+>', '', s).strip()


def parse_akar_html(html: str) -> list[AkarMember]:
    """Извлечь всех членов ассоциации из HTML страницы /about/members."""
    members: list[AkarMember] = []
    fetched_at = datetime.now(timezone.utc).isoformat()
    for match in ITEM_RE.finditer(html):
        block = match.group(1)
        img = IMG_RE.search(block)
        link = LINK_RE.search(block)
        desc = DESC_RE.search(block)

        logo_url = img.group(1) if img else None
        alt = img.group(2).strip() if img else ""
        website = link.group(1).strip() if link else None
        # отбрасываем якоря/ссылки на саму AKAR
        if website and "akarussia.ru" in website:
            website = None

        # имя: alt → slug → домен (что нашлось первым)
        name_guess = alt or _slug_from_logo(logo_url) or _domain_from_url(website) or ""
        if not name_guess and not website:
            continue  # пустой блок, пропускаем

        members.append(AkarMember(
            name_guess=name_guess,
            website=website,
            description=_strip_html(desc.group(1)) if desc else None,
            logo_url=logo_url,
            fetched_at=fetched_at,
        ))
    return members


async def fetch_akar_members() -> list[AkarMember]:
    """HTTP GET + parse. Не падает: сетевая ошибка → пустой список + лог."""
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=headers) as c:
            resp = await c.get(AKAR_MEMBERS_URL, follow_redirects=True)
            resp.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("AKAR fetch failed: {}", e)
        return []
    members = parse_akar_html(resp.text)
    logger.info("AKAR: распарсено {} членов ассоциации", len(members))
    return members


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    import asyncio
    members = asyncio.run(fetch_akar_members())
    print(f"\nВсего распарсено: {len(members)}\n")
    print("Первые 15:")
    for m in members[:15]:
        print(f"  {m.name_guess[:30]:30}  site={m.website or '—':30}  "
              f"desc={(m.description or '')[:60]}")
    print()
    with_site = sum(1 for m in members if m.website)
    with_desc = sum(1 for m in members if m.description)
    print(f"С website:     {with_site} ({with_site*100//len(members) if members else 0}%)")
    print(f"С описанием:   {with_desc} ({with_desc*100//len(members) if members else 0}%)")
