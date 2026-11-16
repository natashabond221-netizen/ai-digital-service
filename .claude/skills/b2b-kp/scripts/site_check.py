"""Проверка сайта кодом: что можно усилить, чтобы заявок было больше (зацепка «по сайту»).

    python3 -I site_check.py <сайт>

16.11, решение Михаила (шаг 1): исполнитель видит сайт только текстом, без браузера и сети,
поэтому факты о сайте собирает код — телефон, скорость и вес, путь к заявке, свежесть,
шаблонные фразы (по чек-листу redesign-existing-projects), основа (HTTPS, заголовки). Модель
пишет по ним зацепку. На странице ничего не исполняется. Только стандартная библиотека.
"""
from __future__ import annotations

import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
MAX_BYTES = 6_000_000
SLOW_S = 6.0
TEMPLATE = ("индивидуальный подход", "команда профессионалов", "широкий спектр", "высокое качество",
            "доступные цены", "доступным ценам", "многолетний опыт", "в кратчайшие сроки", "гарантия качества",
            "клиентоориентирован", "профессионализм", "лучшие специалисты", "качественно и в срок")
PLACEHOLDERS = ("lorem ipsum", "текст-заглушка", "здесь будет текст", "здесь будет описание", "пример текста")
ENGINES = {"tilda": "Tilda", "wix.com": "Wix", "nethouse": "Nethouse", "ucoz": "uCoz", "wordpress": "WordPress",
           "bitrix": "1С-Битрикс", "flexbe": "Flexbe", "lpgenerator": "LPgenerator", "craftum": "Craftum"}
BOOKING = ("yclients", "dikidi", "sonline", "booking", "онлайн-запис", "записаться онлайн", "zapis")
MESSENGERS = ("wa.me", "api.whatsapp.com", "t.me/", "vk.com", "vk.ru", "max.ru")
CHATS = ("jivo", "bitrix24", "carrotquest", "talk-me", "verbox", "chatra", "livetex", "envybox", "callbackhunter")
PHONE = re.compile(r"(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}")


def check(page: str, *, url: str, year: int, seconds: float, size: int, https: bool) -> list[str]:
    """Находки по главной странице — каждая фактом, без оценок.

    Args:
        page: HTML главной.
        url: адрес.
        year: текущий год (свежесть подвала).
        seconds: время загрузки главной.
        size: вес главной, байт.
        https: открывается ли по HTTPS.
    """
    low = page.lower()
    text = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", low, flags=re.S))
    out = []
    # Телефон.
    if 'name="viewport"' not in low and "name='viewport'" not in low:
        out.append("нет настройки под телефон (viewport) — на смартфоне страница мелкая, её надо растягивать")
    if PHONE.search(text) and "href=\"tel:" not in low and "href='tel:" not in low:
        out.append("телефон на сайте не нажимается (нет ссылки tel:) — с телефона позвонить в одно касание нельзя")
    # Скорость и вес.
    # Замер — с нашего сервера в Малайзии до сайта в России: 2–3 с дают расстояние, а не сайт.
    # Отмечаем только явную медлительность и называем замер грубым (16.11, проба на prokol24.ru).
    if seconds >= SLOW_S:
        out.append(f"главная открывалась {seconds:.1f} с (замер грубый, с нашего сервера за рубежом — "
                   "проверить с телефона перед тем, как писать об этом)")
    if size >= 2_000_000:
        out.append(f"главная весит {size / 1_000_000:.1f} МБ — тяжело для мобильного интернета")
    # Путь к заявке.
    forms = re.findall(r"<form.*?</form>", low, flags=re.S)
    if forms:
        fields = max(len(re.findall(r"<(?:input|textarea|select)\b(?![^>]*type=[\"'](?:hidden|submit)[\"'])", f))
                     for f in forms)
        if fields >= 5:
            out.append(f"самая длинная форма — {fields} полей (чем больше полей, тем меньше заявок)")
    if not any(m in low for m in MESSENGERS):
        out.append("нет кнопок мессенджеров (WhatsApp/Telegram/ВК/MAX) — написать можно только формой или звонком")
    if not any(c in low for c in CHATS):
        out.append("нет онлайн-чата — вопрос вне рабочего времени остаётся без ответа")
    if not any(b in low for b in BOOKING):
        out.append("нет онлайн-записи — записаться можно только через звонок или форму")
    # Свежесть и шаблонность.
    years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?(20\d\d)", low)]
    if years and max(years) < year - 1:
        out.append(f"в подвале «© {max(years)}» — сайт выглядит заброшенным")
    for ph in PLACEHOLDERS:
        if ph in text:
            out.append(f"на странице остался текст-заглушка «{'Lorem ipsum' if ph == 'lorem ipsum' else ph}»")
            break
    found = [t for t in TEMPLATE if t in text]
    if len(found) >= 2:
        out.append("шаблонные фразы без конкретики: " + ", ".join(f"«{t}»" for t in found[:4]))
    # Основа.
    if not https:
        out.append("сайт без HTTPS — браузер помечает его «Не защищено»")
    title = re.search(r"<title[^>]*>(.*?)</title>", low, flags=re.S)
    if not title or len(title.group(1).strip()) < 15:
        out.append("заголовок страницы (title) пустой или из одного слова — в поиске сайт не говорит, чем занимается")
    if not re.search(r"<meta[^>]+name=[\"']description[\"'][^>]+content=[\"'][^\"']{20,}", low):
        out.append("нет описания страницы для поиска (meta description)")
    h1 = len(re.findall(r"<h1\b", low))
    if h1 == 0:
        out.append("нет главного заголовка H1")
    elif h1 > 1:
        out.append(f"{h1} заголовка H1 на странице — поиск не понимает, что главное")
    engine = next((name for key, name in ENGINES.items() if key in low), None)
    if engine:
        out.append(f"сайт на {engine} (для справки: что можно доработать без переезда)")
    return out or ["замечаний кодом нет"]


def render(findings: list[str], *, url: str) -> str:
    """Выжимка для разбора."""
    return f"== Проверка сайта (код) {url}\n" + "\n".join(f"• {f}" for f in findings)


def _get(url: str) -> tuple[str, float, int]:
    started = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read(MAX_BYTES)
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace"), time.monotonic() - started, len(raw)


def main(url: str) -> None:
    """Главная по HTTPS (иначе HTTP); недоступна — «не получено», не падение."""
    host = re.sub(r"^https?://", "", url).rstrip("/")
    https = True
    try:
        page, seconds, size = _get(f"https://{host}")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        https = False
        try:
            page, seconds, size = _get(f"http://{host}")
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
            print(f"== Проверка сайта (код) {url}\nне получено ({e})")
            return
    print(render(check(page, url=url, year=date.today().year, seconds=seconds, size=size, https=https), url=url))


if __name__ == "__main__":
    main(sys.argv[1])
