"""Проверка текста первого письма и сообщения в мессенджер кодом (ассистент, этап 1.5, п. 2).

Ловит слова, а не тон: тон по-прежнему читает Михаил перед «Отправить». Правила — наши
(`.claude/skills/b2b-kp/references/writing.md`), по идее Outreach Agent (их проверка была под
WhatsApp, длины и ссылки у нас свои):
- письмо до 1 800 знаков с подписью; одна https-ссылка — на демо (решение 05.11);
- мессенджер 250–650 знаков и БЕЗ ссылок — урок Telegram 10.11 (ограничение за холодные
  сообщения со ссылкой);
- без сумм денег, не больше одного «!», в письме есть «потому что», нет пропусков «[…]»;
- в начале нет рекламы; нет слов упрёка и проверки — вопрос о недосмотре владелец читает
  как наезд (урок пилота Outreach Agent, writing.md).
"""
from __future__ import annotations

import re
from typing import Any

EMAIL_MAX = 1800
MSG_MIN, MSG_MAX = 250, 650
SUBJECT_MAX = 60   # 18.11: телефон показывает ~40–60 знаков темы; открывают 2 из 15 писем
# Слова, с которыми письмо в общем списке выглядит рассылкой (решение Михаила 18.11).
SUBJECT_BAD = ("предложени", "сотрудничеств", "автоматизац", "нейросет", "искусственн", "ai digital")
SUBJECT_BAD_RE = re.compile(r"\b(?:ии|ai)\b", re.I)
LEGAL = re.compile(r"\b(?:ооо|ип|ао|пао|зао|оао)\b|[«»\"“”„']", re.I)
REPROACH = ("видели", "смотрели", "замечали", "бывает, что", "у вас нет", "нет ни ", "не открылся",
            "не открывается", "загрузк", "секунд", "забыли", "жалуют", "жалоб", "отзыв")
REPROACH_RE = re.compile(r"как у вас (?:сейчас|клиент|гост)", re.I)
AD_WORDS = ("предлагаю", "предлагаем", "мы делаем", "я делаю", "скидк", "акци", "выгодн")
MONEY = re.compile(r"\d[\d\s]*(?:[.,]\d+)?\s?(?:тыс|млн|руб|₽|р\.)|\b\d+\s?к\b", re.I)
URL = re.compile(r"https?://\S+", re.I)
DOMAIN = re.compile(r"\b[\w-]+\.(?:ru|рф|com|net|org|io|me|su)\b", re.I)
PLACEHOLDER = re.compile(r"\[[^\]\n]{1,80}\]")


def _opening(text: str) -> str:
    """Первые две непустые строки — то, что видно в уведомлении."""
    return " ".join([ln for ln in text.splitlines() if ln.strip()][:2]).lower()


def check_text(text: str, *, kind: str) -> list[str]:
    """Причины, по которым текст надо переписать; пусто — проходит.

    Args:
        text: Текст письма или сообщения.
        kind: "email" или "messenger".
    """
    low = text.lower()
    out: list[str] = []
    n = len(text)
    if kind == "email" and n > EMAIL_MAX:
        out.append(f"длина {n} знаков, письмо — до {EMAIL_MAX} с подписью")
    if kind == "messenger" and not MSG_MIN <= n <= MSG_MAX:
        out.append(f"длина {n} знаков, сообщение — от {MSG_MIN} до {MSG_MAX}")
    links = URL.findall(text)
    if kind == "email" and len(links) > 1:
        out.append(f"ссылок {len(links)}: в письме только одна — на демо")
    if kind == "messenger" and (links or DOMAIN.search(text)):
        out.append("в первом сообщении мессенджера ссылка или адрес сайта — убрать (урок 10.11)")
    if MONEY.search(text):
        out.append(f"сумма денег: «{MONEY.search(text).group(0).strip()}» — цену не называть")
    if text.count("!") > 1:
        out.append(f"восклицательных знаков {text.count('!')}, допустим один")
    if kind == "email" and "потому что" not in low:
        out.append("нет «потому что» — связь вопроса с его деньгами")
    for ph in PLACEHOLDER.findall(text):
        out.append(f"пропуск {ph} — заполнить или убрать")
    if any(w in _opening(text) for w in AD_WORDS):
        out.append("начало читается как реклама — первым идёт обращение и вопрос о его деле")
    for w in REPROACH:
        if w in low:
            out.append(f"слово упрёка или проверки «{w.strip()}» — переписать мысль: вопрос о его "
                       "бизнесе, а не о его недосмотре")
    if REPROACH_RE.search(text):
        out.append(f"вопрос-проверка «{REPROACH_RE.search(text).group(0).lower()}…» — спросить прямо о его деле")
    return out


def _has_company(subject: str, company: str) -> bool:
    """Есть ли в теме название компании (без кавычек и ООО/ИП; хватает одного слова от 3 букв)."""
    words = [w for w in re.findall(r"[\wё-]+", LEGAL.sub(" ", company.lower())) if len(w) >= 3]
    low = subject.lower()
    return not words or any(w in low for w in words)


def check_subject(subject: str, company: str | None = None) -> list[str]:
    """Тема: до 60 знаков, с названием компании, без рекламы, цен, ссылок и слов-«рассылки».

    Args:
        subject: тема письма.
        company: название компании из разбора — должно быть в теме.
    """
    out = []
    low = subject.lower()
    if not subject.strip() or len(subject) > SUBJECT_MAX:
        out.append(f"тема {len(subject)} знаков, нужно от 1 до {SUBJECT_MAX}")
    if any(w in low for w in AD_WORDS) or MONEY.search(subject) or URL.search(subject):
        out.append("тема читается как реклама или с ценой/ссылкой")
    bad = [w for w in SUBJECT_BAD if w in low] + SUBJECT_BAD_RE.findall(subject)
    if bad:
        out.append(f"в теме «{bad[0]}» — так выглядит рассылка; тема — про их дело")
    if company and not _has_company(subject, company):
        out.append(f"в теме нет названия компании «{company}»")
    return out


def check_letters(letters: dict[str, Any], company: str | None = None) -> dict[str, list[str]]:
    """Проверка всех вариантов письма и сообщения в мессенджер.

    Args:
        letters: {variants: [{approach, subject, body}], messenger: {text}}.
        company: название компании — проверяется, что оно есть в теме.

    Returns:
        {код варианта | "мессенджер": [причины]} — только с замечаниями; пусто — всё проходит.
    """
    found: dict[str, list[str]] = {}
    for v in letters.get("variants") or []:
        reasons = check_subject(v.get("subject") or "", company) + check_text(v.get("body") or "", kind="email")
        if reasons:
            found[str(v.get("approach") or "?")] = reasons
    msg = (letters.get("messenger") or {}).get("text")
    if msg:
        reasons = check_text(msg, kind="messenger")
        if reasons:
            found["мессенджер"] = reasons
    return found


def check_razbor(payload: dict[str, Any]) -> list[str]:
    """Разбор от исполнителя по шаблону razbor.json (шаг 7 скилла /b2b-kp).

    16.11 «СВ-детейлинг» пришёл без номеров зацепок и без заходов: панель падала, кнопки выбора
    не работали. Разбор «⚠ СТОП: …» (исполнитель сам остановился) проходит без зацепок.

    Returns:
        Причины по одной на строку; пусто — разбор по шаблону.
    """
    if str(payload.get("summary") or "").lstrip().startswith("⚠ СТОП"):
        return []
    rz = payload.get("razbor") or {}
    hooks = [h for h in rz.get("hooks") or [] if isinstance(h, dict)]
    out = []
    if not 1 <= len(hooks) <= 5:
        out.append("зацепок должно быть от 1 до 5 (razbor.hooks)")
    ns = [h.get("n") for h in hooks]
    if any(not isinstance(n, int) for n in ns):
        out.append("у каждой зацепки нужен номер «n» — целое число 1, 2, 3…")
    elif len(set(ns)) != len(ns):
        out.append("номера зацепок «n» повторяются")
    if any(not str(h.get("title") or "").strip() for h in hooks):
        out.append("у каждой зацепки нужно название «title»")
    approaches = [a for a in rz.get("approaches") or [] if isinstance(a, dict)]
    if not approaches:
        out.append("нужен хотя бы один заход (razbor.approaches: code «А», first_line)")
    if any(not str(a.get("code") or "").strip() for a in approaches):
        out.append("у каждого захода нужен код «code» (А, Б)")
    if any(not str(a.get("first_line") or "").strip() for a in approaches):
        out.append("у каждого захода нужна первая фраза «first_line»")
    codes = {a.get("code") for a in approaches}
    if rz.get("recommended") and rz["recommended"] not in codes:
        out.append("рекомендованный заход «recommended» должен быть одним из approaches")
    return out
