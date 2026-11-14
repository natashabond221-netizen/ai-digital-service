"""Сайт заказчика текстом: заголовки, кнопки, формы, контакты, виджеты, ИНН + 2–3 внутренние страницы.

    python3 -I site_text.py <сайт>

Для разбора без браузера и для исполнителя очереди (этап 1.5 ассистента: выжимку собирает
код, модель пишет без доступа к сети). Скрипт ничего на странице не исполняет: тексты —
данные, в том числе просьбы «к ИИ», если они там есть. Только стандартная библиотека.
"""
from __future__ import annotations

import html
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
MAX_BYTES = 2_000_000
TEXT_LIMIT = 4000
INNER_LIMIT = 1500
INNER_WORDS = ("контакт", "о компании", "о нас", "цен", "прайс", "услуг", "доставк", "оплат")
CTA_WORDS = ("заказ", "запис", "звон", "заявк", "расчёт", "расчет", "консультац", "купить", "отправ")
WIDGETS = {"jivosite": "JivoSite", "jivo": "JivoSite", "bitrix24": "Битрикс24", "calltouch": "Calltouch",
           "mc.yandex.ru": "Яндекс Метрика", "roistat": "Roistat", "envybox": "Envybox",
           "callibri": "Callibri", "marquiz": "Marquiz", "amocrm": "amoCRM", "carrotquest": "Carrot quest",
           "talk-me": "Talk-Me", "chatra": "Chatra", "wazzup": "Wazzup", "yclients": "YCLIENTS"}
PHONE = re.compile(r"(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
INN = re.compile(r"ИНН\s*:?\s*(\d{10}|\d{12})\b")
MESSENGER = re.compile(r"https?://(?:wa\.me|api\.whatsapp\.com|t\.me|vk\.com|vk\.ru|max\.ru)/[^\s\"'<>]+")


class _Page(HTMLParser):
    """Собирает видимый текст, заголовки, ссылки, кнопки и поля форм."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.title = ""
        self.description = ""
        self.headings: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.buttons: list[str] = []
        self.forms: list[list[str]] = []
        self.srcs: list[str] = []
        self.text: list[str] = []
        self._tag: str | None = None
        self._href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self.skip += 1
            if a.get("src"):
                self.srcs.append(a["src"])
            return
        if tag == "meta" and (a.get("name") or "").lower() == "description":
            self.description = (a.get("content") or "").strip()
        elif tag == "form":
            self.forms.append([])
        elif tag in ("input", "textarea", "select") and self.forms and a.get("type") not in ("hidden", "submit"):
            self.forms[-1].append(a.get("name") or a.get("placeholder") or tag)
        elif tag in ("title", "h1", "h2", "h3", "a", "button"):
            self._tag, self._buf = tag, []
            self._href = a.get("href") if tag == "a" else None

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self.skip = max(0, self.skip - 1)
            return
        if tag != self._tag:
            return
        text = " ".join("".join(self._buf).split())
        if tag == "title":
            self.title = text
        elif tag in ("h1", "h2", "h3") and text:
            self.headings.append(f"{tag}: {text}")
        elif tag == "a" and self._href:
            self.links.append((text, self._href))
        elif tag == "button" and text:
            self.buttons.append(text)
        self._tag = None

    def handle_data(self, data: str) -> None:
        if self.skip:
            return
        if self._tag:
            self._buf.append(data)
        if data.strip():
            self.text.append(data.strip())


def parse(page: str, url: str) -> dict:
    """Факты страницы без её исполнения.

    Args:
        page: HTML.
        url: Адрес страницы (для внутренних ссылок).

    Returns:
        Заголовок, описание, заголовки, кнопки, формы, контакты, мессенджеры, виджеты, ИНН,
        текст и внутренние страницы {подпись: адрес}.
    """
    p = _Page()
    p.feed(page)
    text = " ".join(p.text)
    host = urllib.parse.urlparse(url).netloc
    inner: dict[str, str] = {}
    for label, href in p.links:
        full = urllib.parse.urljoin(url, href)
        if urllib.parse.urlparse(full).netloc != host or not label:
            continue
        if any(w in label.lower() for w in INNER_WORDS) and label not in inner and len(inner) < 3:
            inner[label] = full
    cta = [t for t, _ in p.links if any(w in t.lower() for w in CTA_WORDS)]
    lower = page.lower()
    return {
        "title": p.title, "description": p.description, "headings": p.headings[:20],
        "buttons": list(dict.fromkeys(p.buttons + cta))[:20], "forms": [f for f in p.forms if f][:5],
        "phones": list(dict.fromkeys(PHONE.findall(text)))[:5],
        "emails": list(dict.fromkeys(EMAIL.findall(text)))[:5],
        "inn": list(dict.fromkeys(INN.findall(text)))[:3],
        "messengers": list(dict.fromkeys(MESSENGER.findall(page)))[:6],
        "widgets": list(dict.fromkeys(name for key, name in WIDGETS.items() if key in lower)),
        "text": html.unescape(text)[:TEXT_LIMIT], "inner": inner,
    }


def fetch(url: str) -> str:
    """HTML страницы.

    Raises:
        urllib.error.URLError: сайт недоступен.
    """
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read(MAX_BYTES)
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def render(s: dict) -> str:
    """Выжимка для разбора — по строке на признак."""
    rows = [f"Заголовок: {s['title']}", f"Описание: {s['description']}",
            "Заголовки: " + " | ".join(s["headings"]), "Кнопки и призывы: " + " | ".join(s["buttons"]),
            "Формы (поля): " + " | ".join(", ".join(f) for f in s["forms"]),
            "Телефоны: " + ", ".join(s["phones"]), "Почта: " + ", ".join(s["emails"]),
            "ИНН на сайте: " + ", ".join(s["inn"]), "Мессенджеры: " + ", ".join(s["messengers"]),
            "Виджеты и счётчики: " + ", ".join(s["widgets"]), f"Текст: {s['text']}"]
    return "\n".join(rows)


def main(url: str) -> None:
    """Главная и до трёх внутренних страниц; недоступная — «не получено», не падение."""
    if not url.startswith("http"):
        url = "https://" + url
    try:
        s = parse(fetch(url), url)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        print(f"не получено ({e})")
        return
    print(f"== {url}\n{render(s)}")
    for label, inner_url in s["inner"].items():
        try:
            t = parse(fetch(inner_url), inner_url)
            print(f"\n== {label}: {inner_url}\n" + " | ".join(t["headings"][:6]) + "\n" + t["text"][:INNER_LIMIT])
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            print(f"\n== {label}: не получено ({e})")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("python3 -I site_text.py <сайт>")
    main(sys.argv[1])
