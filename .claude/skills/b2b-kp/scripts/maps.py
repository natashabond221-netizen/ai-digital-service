"""Карточки Яндекс Карт и 2ГИС из открытых страниц — для разведки заказчика.

Берёт только то, что видит обычный посетитель страницы: данные зашиты в HTML
(Яндекс — <script class="state-view">, 2ГИС — `var initialState`). Внутренние API
не вызывает. Имена авторов отзывов не выводит.

    python3 -I maps.py yandex-search "<что искать> <город>"
    python3 -I maps.py yandex <ссылка на карточку или id> [--full]
    python3 -I maps.py 2gis-search "<что искать>" [--city perm]
    python3 -I maps.py 2gis <ссылка на карточку или id> [--city perm]

Ограничения (выверено 30.10.2026):
- 2ГИС отдаёт в странице карточку и рейтинг, но НЕ тексты отзывов — они грузятся
  отдельным API, его не трогаем. Тексты отзывов — с Яндекса.
- Яндекс отдаёт до 50 отзывов, не самых свежих (по «релевантности»); скрипт
  сортирует их по дате сам. Темп отзывов по выборке оценивать осторожно.
- Поиск обеих карт молча исправляет запрос и подставляет похожих: сверять название.
- Не чаще одного запроса в несколько секунд; капча — открыть вручную или WebFetch.
"""
from __future__ import annotations

import argparse
import collections
import html
import json
import logging
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger("maps")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36")

# Визитки-заглушки вместо сайта (как в scripts/rank_leads_2gis.py::_site).
STUB_SITES = ("2gis.biz", "jivo.chat", "tilda.ws", "taplink.cc", "max.ru",
              "vk.link", "pulscen.ru", "2gis.tilda")

# Слова, по которым в отзывах видна наша боль: связь, скорость, статус заказа.
PAIN_WORDS = {
    "связь": ("дозвон", "не берут труб", "не отвеча", "не перезвон", "игнор", "трубку"),
    "скорость ответа": ("долго отвеч", "ответили через", "ждал ответ", "ждали ответ", "молчат"),
    "сроки и статус": ("срок", "задерж", "перенос", "не знали когда", "обещали", "затянул"),
}

DAYS_RU = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def fetch(url: str) -> str | None:
    """Скачивает страницу как обычный браузер.

    Args:
        url: Адрес страницы.

    Returns:
        HTML или None, если страница не отдалась (ошибка сети, HTTP-ошибка, капча).
    """
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            body, final = resp.read().decode("utf-8", errors="replace"), resp.geturl()
    except (urllib.error.URLError, TimeoutError) as e:
        logger.error("%s: %s — открыть вручную или через WebFetch", url, e)
        return None
    if "captcha" in final or "showcaptcha" in body[:5000]:
        logger.error("%s: капча — открыть вручную или через WebFetch", url)
        return None
    return body


def yandex_state(page: str) -> dict[str, Any] | None:
    """Достаёт состояние страницы Яндекс Карт."""
    m = re.search(r'<script type="application/json" class="state-view">(.*?)</script>', page, re.S)
    if not m:
        logger.error("Яндекс: в странице нет state-view — разметка сменилась")
        return None
    return json.loads(m.group(1))


def twogis_state(page: str) -> dict[str, Any] | None:
    """Достаёт `initialState` страницы 2ГИС (JSON внутри JS-строки)."""
    m = re.search(r"var initialState = JSON\.parse\('(.*?)'\)", page, re.S)
    if not m:
        logger.error("2ГИС: в странице нет initialState — разметка сменилась")
        return None
    raw = m.group(1).encode().decode("unicode_escape").encode("latin1").decode("utf-8")
    return json.loads(raw)


def real_sites(urls: list[str]) -> tuple[list[str], list[str]]:
    """Делит ссылки на настоящие сайты и заглушки."""
    stubs = [u for u in urls if any(s in u for s in STUB_SITES)]
    return [u for u in urls if u not in stubs], stubs


def pain_hits(text: str) -> list[str]:
    """Какие темы наших болей упомянуты в тексте отзыва (подсказка, не вывод)."""
    low = text.lower()
    return [topic for topic, words in PAIN_WORDS.items() if any(w in low for w in words)]


def short(text: str, full: bool, limit: int = 300) -> str:
    """Текст в одну строку, обрезанный, если не просили полный."""
    one = " ".join(text.split())
    return one if full or len(one) <= limit else one[:limit] + "…"


def yandex_search(query: str) -> None:
    """Печатает найденные организации Яндекс Карт."""
    page = fetch("https://yandex.ru/maps/?" + urllib.parse.urlencode({"text": query}))
    state = page and yandex_state(page)
    if not state:
        return
    res = state["stack"][0].get("results") or {}
    corrected = res.get("requestCorrectedQuery")
    if corrected and corrected != query:
        print(f"⚠ Яндекс исправил запрос: «{query}» → «{corrected}». Сверять название.")
    for it in res.get("items", []):
        if not it.get("id"):
            continue
        r = it.get("ratingData") or {}
        print(f"{it['id']}\t{it.get('title')}\t{it.get('fullAddress')}\t"
              f"★{r.get('ratingValue', 0):.1f} ({r.get('reviewCount', 0)} отзывов)\t"
              f"https://yandex.ru/maps/org/{it.get('seoname', 'org')}/{it['id']}/")


def yandex_hours(working_time: list[Any] | None) -> str:
    """Часы работы по дням недели из массива Яндекса.

    ⚠ Массив начинается с ВОСКРЕСЕНЬЯ (вс, пн…сб), null — выходной. Выверено 30.10.2026
    сверкой с сайтом rondo-perm.ru: «Пн–Пт 8:30–17:30, Сб 10–16, Вс выходной».
    """
    if not working_time:
        return "не указаны"
    out = []
    for day, slots in zip(("вс",) + DAYS_RU[:6], working_time):
        if not slots:
            out.append(f"{day} выходной")
        else:
            # Несколько интервалов = перерыв на обед (9–13, 14–18): печатать все.
            out.append(f"{day} " + ", ".join(
                f"{s['from']['hours']:02}:{s['from']['minutes']:02}–{s['to']['hours']:02}:{s['to']['minutes']:02}"
                for s in slots))
    return ", ".join(out)


def yandex_card(ref: str, full: bool) -> None:
    """Печатает карточку Яндекса: контакты, часы, отзывы, ответы владельца, рекламу соседей."""
    oid = re.search(r"(\d{6,})", ref)
    if not oid:
        logger.error("не вижу id организации в «%s»", ref)
        return
    page = fetch(f"https://yandex.ru/maps/org/{oid.group(1)}/reviews/")
    state = page and yandex_state(page)
    if not state:
        return
    items = (state["stack"][0].get("results") or {}).get("items") or []
    if not items:
        logger.error("Яндекс: организация %s не найдена", oid.group(1))
        return
    it = items[0]
    r = it.get("ratingData") or {}
    sites, stubs = real_sites(it.get("urls") or [])
    print(f"# {it.get('title')} — {it.get('fullAddress')}")
    print(f"Яндекс: https://yandex.ru/maps/org/{it.get('seoname', 'org')}/{it['id']}/")
    print(f"Рейтинг ★{r.get('ratingValue', 0):.1f}, оценок {r.get('ratingCount', 0)}, отзывов {r.get('reviewCount', 0)}")
    print(f"Рубрики: {', '.join(c['name'] for c in it.get('categories', []))}")
    print(f"Часы: {yandex_hours(it.get('workingTime'))}")
    print(f"Телефоны: {', '.join(p['number'] for p in it.get('phones', [])) or 'нет'}")
    print(f"Сайт: {', '.join(sites) or 'нет'}" + (f" (заглушки: {', '.join(stubs)})" if stubs else ""))
    print(f"Соцсети: {', '.join(s['href'] for s in it.get('socialLinks', [])) or 'нет'}")
    props = it.get("businessProperties") or {}
    print(f"Владелец подтвердил карточку: {'да' if props.get('has_verified_owner') else 'нет'}")
    ads = (it.get("relatedAdverts") or {}).get("nearbyOnCard") or []
    if ads:
        print("⚠ Реклама соседей на карточке: " + ", ".join(f"{a['title']} ★{a.get('rating', 0)}" for a in ads))

    rr = it.get("reviewResults") or {}
    reviews = sorted(rr.get("reviews") or [], key=lambda x: x.get("updatedTime", ""), reverse=True)
    if not reviews:
        print("\nОтзывов в странице нет.")
        return
    params = rr.get("params") or {}
    answered = [x for x in reviews if x.get("businessComment")]
    stars = collections.Counter(x.get("rating") for x in reviews)
    months = collections.Counter(x["updatedTime"][:7] for x in reviews)
    print(f"\n## Отзывы: выборка {len(reviews)} из {params.get('count', '?')} (не самые свежие, отсортированы по дате)")
    print("Оценки: " + ", ".join(f"{s}★ {stars[s]}" for s in (5, 4, 3, 2, 1)))
    print(f"Ответы владельца: {len(answered)} из {len(reviews)}"
          + (f", последний {max(x['businessComment']['updatedTime'] for x in answered)[:10]}" if answered else ""))
    print("По месяцам: " + ", ".join(f"{m} {n}" for m, n in sorted(months.items(), reverse=True)[:8]))
    topics = collections.Counter(t for x in reviews for t in pain_hits(x.get("text", "")))
    if topics:
        print("Темы наших болей (по словам, перечитать!): " + ", ".join(f"{t} {n}" for t, n in topics.items()))
    print()
    for x in reviews:
        hits = pain_hits(x.get("text", ""))
        mark = f" [{', '.join(hits)}]" if hits else ""
        print(f"- {x['updatedTime'][:10]} {x.get('rating')}★{mark}: {short(x.get('text', ''), full)}")
        if x.get("businessComment"):
            bc = x["businessComment"]
            print(f"  ↳ ответ владельца {bc.get('updatedTime', '')[:10]}: {short(bc.get('text', ''), full)}")


def twogis_profiles(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Карточки фирм из состояния страницы 2ГИС."""
    prof = ((state.get("data") or {}).get("entity") or {}).get("profile") or {}
    return [v["data"] for v in prof.values() if (v.get("data") or {}).get("type") == "branch"]


def twogis_search(query: str, city: str) -> None:
    """Печатает найденные фирмы 2ГИС."""
    page = fetch(f"https://2gis.ru/{city}/search/{urllib.parse.quote(query)}")
    state = page and twogis_state(page)
    if not state:
        return
    found = twogis_profiles(state)
    if not found:
        print("Ничего не найдено (или 2ГИС отдал выдачу без карточек — открыть вручную).")
    for p in found:
        rv = p.get("reviews") or {}
        print(f"{p['id']}\t{p.get('name')}\t{p.get('address_name')}\t"
              f"★{rv.get('general_rating', 0)} ({rv.get('general_review_count', 0)} отзывов)\t"
              f"https://2gis.ru/{city}/firm/{p['id']}")


def twogis_card(ref: str, city: str) -> None:
    """Печатает карточку 2ГИС: рейтинг, часы, контакты, сеть ли это."""
    fid = re.search(r"(\d{10,})", ref)
    if not fid:
        logger.error("не вижу id фирмы в «%s»", ref)
        return
    page = fetch(f"https://2gis.ru/{city}/firm/{fid.group(1)}")
    state = page and twogis_state(page)
    if not state:
        return
    found = [p for p in twogis_profiles(state) if p.get("id") == fid.group(1)]
    if not found:
        logger.error("2ГИС: фирма %s не найдена в странице", fid.group(1))
        return
    p = found[0]
    rv = p.get("reviews") or {}
    contacts = [c for g in p.get("contact_groups", []) for c in g.get("contacts", [])]
    by_type = collections.defaultdict(list)
    for c in contacts:
        by_type[c.get("type")].append(c.get("url") or c.get("text") or c.get("value"))
    sites, stubs = real_sites(by_type.pop("website", []))
    sched = p.get("schedule") or {}
    hours = []
    for day, key in zip(DAYS_RU, ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
        slots = (sched.get(key) or {}).get("working_hours") or []
        hours.append(f"{day} {slots[0]['from']}–{slots[-1]['to']}" if slots else f"{day} выходной")
    org = p.get("org") or {}
    print(f"# {p.get('name')} — {p.get('address_name')}")
    print(f"2ГИС: https://2gis.ru/{city}/firm/{p['id']}")
    print(f"Рейтинг ★{rv.get('general_rating', 0)}, отзывов {rv.get('general_review_count', 0)} "
          f"(тексты отзывов 2ГИС в странице не отдаёт — брать с Яндекса)")
    print(f"Рубрики: {', '.join(r['name'] for r in p.get('rubrics', []))}")
    print(f"Часы: {', '.join(hours) if sched else 'не указаны'}")
    print(f"Телефоны: {', '.join(by_type.pop('phone', [])) or 'нет'}")
    print(f"Сайт: {', '.join(sites) or 'нет'}" + (f" (заглушки: {', '.join(stubs)})" if stubs else ""))
    for kind, vals in by_type.items():
        print(f"{kind}: {', '.join(vals)}")
    print(f"Филиалов у организации: {org.get('branch_count', '?')}"
          + (" ⚠ сеть — проверить, кто решает" if (org.get("branch_count") or 1) > 3 else ""))
    print(f"Платное продвижение в 2ГИС: {'да' if p.get('is_promoted') or p.get('has_ads_model') else 'нет'}")


def main() -> None:
    """Разбор аргументов командной строки."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("yandex-search", "yandex", "2gis-search", "2gis"))
    ap.add_argument("ref", help="запрос, ссылка на карточку или id")
    ap.add_argument("--city", default="perm", help="город 2ГИС латиницей (perm, moscow, ekaterinburg)")
    ap.add_argument("--full", action="store_true", help="полные тексты отзывов и ответов")
    a = ap.parse_args()
    if a.cmd == "yandex-search":
        yandex_search(a.ref)
    elif a.cmd == "yandex":
        yandex_card(a.ref, a.full)
    elif a.cmd == "2gis-search":
        twogis_search(a.ref, a.city)
    else:
        twogis_card(a.ref, a.city)
    time.sleep(3)  # вежливая пауза: следующий вызов скрипта не раньше чем через 3 с


if __name__ == "__main__":
    main()
