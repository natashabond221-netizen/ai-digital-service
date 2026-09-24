"""Конвейер сборки клипа по готовой песне.

Песня раскладывается на 6-8 смысловых сцен (clip_storyboard), из фото
участников каждой сцены nano-banana-2 собирает кадр, Grok 1.5 оживляет его в
15 секунд, строки песни ложатся субтитрами по хронометражу.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import httpx
from loguru import logger

from backend.channels.email_unisender import get_email_channel
from backend.channels.base import ChannelRecipient
from backend.core import clip_signing
from backend.core.settings import settings
from backend.services.notify import (send_telegram_alert as send_telegram,
                                     send_telegram_message)

from . import assembler as asm
from . import media_config as cfg

from .media_clients import (OutOfCreditsError, fetch_credits,
                            upload_file)

_MARKER = re.compile(r"^\s*\[[^\]]*\]\s*$")
# Пометка секции от LLM: `**Припев:**`, `**TITLE: Катенька, свети**`,
# `### Бридж`, `---`. Прод 2026-08-05: текст песни приходит размеченным
# Markdown'ом, а не скобками Suno, и всё это уезжало в титры — пользователь
# вычищал руками. Строка целиком служебная, если после снятия звёздочек,
# решёток и двоеточия остаётся одно слово-заголовок либо пусто.
_SECTION_WORDS = (
    "title", "припев", "куплет", "бридж", "финал", "интро", "аутро",
    "проигрыш", "chorus", "verse", "bridge", "outro", "intro", "hook",
    "pre-chorus", "refrain",
)
#
# Правило намеренно узкое: «Припев наш звучит над городом» — поющаяся строка,
# и терять её нельзя. Служебной строка считается, только если она ВЫДЕЛЕНА
# (звёздочки/решётки) либо кончается двоеточием, а до него стоит лишь
# слово-заголовок с необязательным номером («Куплет 2:»). Заголовок с
# названием после двоеточия («TITLE: Катенька, свети») тоже служебный.
# Голый заголовок: слово-секция с необязательным номером и двоеточием и
# БОЛЬШЕ НИЧЕГО («Припев:», «Куплет 2»). Хвост запрещён — иначе под правило
# попадёт поющаяся «Финал истории близко».
_MD_SECTION = re.compile(
    r"^(?:" + "|".join(_SECTION_WORDS) + r")(?:\s*[№#]?\d+)?\s*[:：]?$",
    re.IGNORECASE)
# Выделенный заголовок: разметка вокруг обязательна, поэтому хвост после
# слова безопасен («**TITLE: Катенька, свети**», «### Бридж»).
_MD_TITLED = re.compile(
    r"^[*_#>]+\s*(?:" + "|".join(_SECTION_WORDS) + r")\b.*$",
    re.IGNORECASE)
# `TITLE: <название>` без всякой разметки. Хвост после двоеточия здесь
# разрешён, в отличие от _MD_SECTION: «TITLE» — служебное слово формата
# ответа LLM (см. song_prompts), в самой песне оно не поётся никогда,
# поэтому ложное срабатывание невозможно. Прод 2026-08-13: заголовок
# «TITLE: Агатовые сны» уехал первой строкой титров.
_BARE_TITLE = re.compile(r"^\s*title\s*[:：].*$", re.IGNORECASE)
_MD_RULE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")


def _lyric_lines(lyrics: str) -> list[str]:
    """Отбрасывает служебную разметку Suno и LLM, а также пустые строки.

    Args:
        lyrics: текст песни с разметкой Suno (`[chorus]`) и/или
            Markdown-пометками секций от LLM (`**Припев:**`).

    Returns:
        Только поющиеся строки, без разметки и пустых.
    """
    out: list[str] = []
    for raw in lyrics.splitlines():
        line = raw.strip()
        if not line or _MARKER.match(line) or _MD_RULE.match(line):
            continue
        line = re.sub(r"\[[^\]]*\]", "", line).strip()
        # Заголовок секции целиком — строка не поётся, выбрасываем.
        if (_MD_SECTION.match(line) or _MD_TITLED.match(line)
                or _BARE_TITLE.match(line)):
            continue
        # Выделение ВНУТРИ поющейся строки («наш **бриллиант**») — снимаем
        # только разметку: сами слова звучат в песне и нужны в титрах.
        line = re.sub(r"(\*{1,3}|_{1,3})(.+?)\1", r"\2", line)
        out.append(line.strip(" *_#").strip())
    return [x for x in out if x]


def _strip_markers(words: list[tuple[float, float, str]]
                   ) -> list[tuple[float, float, str]]:
    """Вырезает разметку Suno из ПОТОКА слов, сохраняя тайминги.

    Метки приезжают из таймкодов двумя способами: приклеенной к слову
    (`'[intro]\\nДогорал '`) и РАЗОРВАННОЙ между соседними словами
    (`'летит...\\n\\n['` + `'drop]\\n\\n\\n('`). Второй случай нельзя
    вычистить ни пословно, ни построчно: открывающая скобка попадает в одну
    строку, закрывающая — в следующую. Поэтому режем по склейке всего
    потока, а потом раскладываем очищенный текст обратно по словам.

    Args:
        words: слова как `(start, end, text)` по возрастанию времени.

    Returns:
        Те же слова с вычищенным текстом; слова, состоявшие из одной
        разметки, получают пустой текст (а не выбрасываются — они всё ещё
        несут переносы строк).
    """
    joined = "".join(w[2] for w in words)
    # Метка целиком заменяется пробелами ОДИН-В-ОДИН по длине: так границы
    # слов не съезжают и текст режется обратно точно по своим местам.
    cleaned = re.sub(r"\[[^\]]*\]", lambda m: " " * len(m.group()), joined)
    out: list[tuple[float, float, str]] = []
    pos = 0
    for start, end, text in words:
        out.append((start, end, cleaned[pos:pos + len(text)]))
        pos += len(text)
    return out


def _clean_line(text: str) -> str:
    """Схлопывает пробелы собранной строки субтитра.

    Args:
        text: склеенный текст строки (разметка уже вырезана).

    Returns:
        Строку без лишних пробелов; может быть пустой.
    """
    return re.sub(r"\s+", " ", text).strip()


def _finite(value: object) -> float | None:
    """Приводит значение к секундам, отбраковывая всё недоверенное.

    Числа приходят от стороннего API и уходят прямо в тайм-код ASS: строка,
    None, NaN или inf дают невалидный файл, и клип падает на ПОСЛЕДНЕМ шаге,
    после всех оплаченных генераций.

    Args:
        value: значение startS/endS из ответа.

    Returns:
        Неотрицательное конечное число секунд или None, если значение
        непригодно.
    """
    # bool — подкласс int, но временем быть не может.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    if not math.isfinite(num) or num < 0:
        return None
    return num


def timings_to_lines(aligned: list[dict]) -> list[dict] | None:
    """Собирает пословные таймкоды Suno в строки субтитров.

    Слова группируются по переносам строк внутри `word` — Suno сохраняет в
    них исходную разбивку текста. Начало строки — `startS` первого слова,
    конец — `endS` последнего.

    Порядок слов в массиве не гарантирован, поэтому сортируем по `startS`
    сами, а не верим порядку ответа.

    Args:
        aligned: элементы `alignedWords` из `fetch_lyric_timings`.

    Returns:
        Список `{"start", "end", "text"}` по возрастанию времени или None,
        если ни одной пригодной строки не собралось — тогда вызывающий
        уходит в равномерный фолбэк целиком.
    """
    words: list[tuple[float, float, str]] = []
    for item in aligned:
        if not isinstance(item, dict):
            continue
        text = item.get("word")
        start = _finite(item.get("startS"))
        end = _finite(item.get("endS"))
        if not isinstance(text, str) or start is None or end is None:
            continue
        words.append((start, end, text))
    words.sort(key=lambda w: w[0])
    words = _strip_markers(words)

    lines: list[dict] = []
    dropped = 0
    buf: list[tuple[float, float, str]] = []

    def _flush() -> None:
        nonlocal dropped
        if not buf:
            return
        text = _clean_line("".join(w[2] for w in buf))
        start, end = buf[0][0], max(w[1] for w in buf)
        buf_snapshot = list(buf)
        buf.clear()
        # Строка без единой буквы и цифры — не текст песни, а осколок
        # вырезанной метки (после `[drop]` остаётся одинокая скобка `(`).
        # На экране это видимый мусор, в кадр такое пускать нельзя.
        if not re.search(r"\w", text):
            return
        if end <= start:
            # Нулевой или обратный интервал: ffmpeg отверг бы весь файл.
            dropped += 1
            return
        # Слова с их таймингами едут вместе со строкой — из них строится
        # караоке-подсветка (ASS-теги \k). Без этого пословная разбивка,
        # которую Suno уже прислала, терялась бы при склейке в строку.
        words_out = [{"text": w[2].strip(), "start": round(w[0], 3),
                      "end": round(w[1], 3)}
                     for w in buf_snapshot if w[2].strip()]
        lines.append({"start": round(start, 3), "end": round(end, 3),
                      "text": text, "words": words_out})

    for word in words:
        buf.append(word)
        if "\n" in word[2]:
            _flush()
    _flush()

    if dropped:
        logger.warning("таймкоды: отброшено {} строк с битым интервалом",
                       dropped)
    if not lines:
        logger.warning("таймкоды: ни одной пригодной строки — фолбэк")
        return None
    return lines


def _cache_get(cache_dir: str | None, index: int) -> dict | None:
    """Читает готовую сцену из кэша прогона.

    Args:
        cache_dir: папка кэша задачи или None.
        index: номер сцены.

    Returns:
        Словарь `{"path", "status"}` или None, если сцены в кэше нет.
    """
    if not cache_dir:
        return None
    f = Path(cache_dir) / f"scene_{index}.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("битый кэш сцены {}, генерю заново", index)
        return None


def _cache_put(cache_dir: str | None, index: int, result: dict) -> None:
    """Сохраняет готовую сцену, чтобы повтор прогона за неё не платил."""
    if not cache_dir or result.get("status") != "done":
        return
    try:
        d = Path(cache_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"scene_{index}.json").write_text(
            json.dumps({"path": result["path"], "status": "done"}),
            encoding="utf-8")
    except OSError as exc:
        logger.warning("не удалось закэшировать сцену {}: {}", index, exc)


# Цены выверены живыми прогонами (память clip-grok-probe-facts, KIE-кабинет):
# кадр Qwen 2K ~8 кр., оживление Grok 15 с — 45 кр. Держим здесь, а не в
# media_config: это стоимость СЦЕНЫ КЛИПА, у контент-фабрики свой расчёт.
# Тариф ПОСЕКУНДНЫЙ, поэтому цена сцены считается из её длины, а не
# зашивается числом: `bytedance/seedance-2-mini` на 480p — 3.8 кр/с
# (живой прайс kie.ai 08.09.2026). Отдельной статьи «кадр» больше НЕТ —
# сборщик кадра убран, фото идут прямо в видеомодель.
#
# До 2026-09-14 здесь стояло 57 — те же 3.8 кр/с, но за 15-секундную
# сцену. Когда сцену укоротили до 10 с, зашитое число осталось бы ценой
# полутора сцен: смета прогона выросла бы с 590 до 918 кредитов на ровном
# месте, и `ensure_budget` отбивал бы клипы, на которые денег хватает.
CREDITS_PER_SEC = 3.8
CREDITS_PER_SCENE = math.ceil(CREDITS_PER_SEC * cfg.CLIP_SCENE_SEC)
# Сцена без фото идёт в text-to-video: 2.4 кр/с (Grok, вдвое дешевле).
CREDITS_PER_TEXT_SEC = 2.4
CREDITS_PER_TEXT_SCENE = math.ceil(CREDITS_PER_TEXT_SEC * cfg.CLIP_SCENE_SEC)
COST_SAFETY_MARGIN = 1.15


def scene_cost(scenes: int) -> int:
    """Считает стоимость прогона в кредитах, с запасом на сбои.

    Считается по САМОЙ дорогой ветке — сцене с фото (57 кр.): сцен без
    фото в клипе-поздравлении почти не бывает, а занижать смету опаснее,
    чем завышать. Прод 13.08.2026: баланса хватило на 5 сцен из 7, ~370
    кредитов ушло впустую — недособранный клип бесполезен целиком.

    Args:
        scenes: число сцен раскадровки.

    Returns:
        Ожидаемый расход в кредитах, округлённый вверх.
    """
    return math.ceil(scenes * CREDITS_PER_SCENE * COST_SAFETY_MARGIN)


async def ensure_budget(*, scenes: int) -> None:
    """Отказывает ДО первой платной сцены, если денег заведомо не хватит.

    Прод 13.08.2026: баланса хватило на 5 сцен из 7 — заплатили ~370
    кредитов и получили ноль. Недособранный клип бесполезен целиком,
    поэтому дешевле не начинать и назвать сумму, которой не хватает.

    Сбой чтения баланса прогон НЕ останавливает: это удобство, а не
    гарантия. Настоящая защита от перерасхода — остановка по 402 в
    `render_scenes`; отбирать клип из-за недоступной справки нельзя.

    Args:
        scenes: число сцен предстоящего прогона.

    Raises:
        OutOfCreditsError: остаток заведомо меньше стоимости прогона.
    """
    need = scene_cost(scenes)
    try:
        have = await fetch_credits()
    except Exception as exc:  # noqa: BLE001 — справка не вправе ронять прогон
        logger.warning("баланс KIE не прочитан ({}) — идём как есть", exc)
        return
    logger.info("clip: баланс {} кр., нужно ~{} кр. на {} сцен",
                have, need, scenes)
    if have < need:
        raise OutOfCreditsError(
            f"на счету KIE {have} кредитов, а на {scenes} сцен нужно ~{need}. "
            f"Пополните баланс — недособранный клип бесполезен целиком")


def _role_name(role: str, name: str = "") -> str:
    """Как звать участника в промпте: имя из черновика либо роль.

    Args:
        role: роль участника ("hero", "guest:0", "place:0").
        name: имя из черновика песни; пусто — берётся ролевое обозначение.

    Returns:
        Имя для промпта («Сергей», «главный герой», «гость №1»).

    Повод НЕ зашивается в имена ролей: прод-ревью 13.08.2026 — клип на
    годовщину свадьбы получил сюжет про день рождения, потому что здесь
    стояло «именинник». Драматургию задаёт раскадровка, знающая настоящий
    повод; сцене достаточно знать, КТО есть кто.
    """
    if name.strip():
        return name.strip()
    if role == "hero":
        return "главный герой"
    if role.startswith("guest:"):
        return f"гость №{int(role.split(':')[1]) + 1}"
    return "участник"


def _role_title(role: str, ordinal: int, *, name: str = "") -> str:
    """Привязка участника к слоту референса: «Сергей references @Image1».

    Args:
        role: роль участника ("hero", "guest:0", "place:0").
        ordinal: номер СЛОТА `@ImageN`, с 1. Обязан совпадать с индексом
            URL в `image_urls` — см. инвариант в `build_scene_prompt`.
        name: имя из черновика песни; пусто — берётся ролевое обозначение.

    Returns:
        Строка вида «Сергей references @Image1: сохрани лицо…».

    `@ImageN` — не текст, а ссылка на элемент `reference_image_urls` по
    позиции. Прежняя форма «Фото 1 — главный герой» для модели была
    обычным русским текстом, и привязки лица к слоту не было вовсе: кого
    куда ставить, модель решала сама — отсюда прод-дефект 10.09.2026
    (посторонние в кадре и продублированный герой). Живая проба 10.09
    (`scripts/probe_seedance_refs.py`, 114 кр.) подтвердила, что ссылка
    читается: заданная расстановка слева/справа была соблюдена.

    Именованная роль рядом со слотом — рекомендация вендорских гайдов:
    голый индекс держит лицо хуже, похожие лица усредняются в гибрид.

    Слово ТОЛЬКО не украшение: без него модель копирует референс целиком.
    Проба 08.09.2026 — папа играл с дочкой дома в уличной куртке, потому
    что в ней снят на исходном фото; со словом переоделся под сцену.
    """
    if role.startswith("place:"):
        # Место — не участник: у него нет лица, зато есть обстановка,
        # которую надо узнать. Говорим прямо, иначе модель ищет на фото
        # человека и дорисовывает его.
        return (f"@Image{ordinal} — МЕСТО без людей: сохрани его "
                f"узнаваемость — постройки, ландшафт, характерные детали и "
                f"цвета; людей на это фото не добавляй.")
    # Слот остаётся короткой привязкой «кто где», а перечень черт стоит
    # ОДИН раз общим требованием (_IDENTITY_RULE): повторённый у каждого
    # участника, он раздувал промпт вдвое и размывал остальные запреты.
    # Род не указываем: «его лицо» при женском имени модель читает
    # буквально, а пол участника задаётся отдельно в раскадровке.
    return (f"{_role_name(role, name)} references @Image{ordinal} — лицо "
            f"брать ТОЛЬКО с этого референса.")


# Что именно значит «сохранить лицо». Прод-ревью 2026-09-21: у людей
# увеличились носы, черты сползли к усреднённо привлекательным — общее
# «сохрани лицо и черты» оставляло модели свободу «улучшить» внешность, и
# она ею пользовалась. Аудит KIE 24.09.2026 (вендорские гайды) советует
# перечислять черты явно: eye shape, skin texture.
#
# Стоит ОДИН раз на промпт, а не у каждого участника: повторённый блок
# раздувал текст вдвое при двух лицах и размывал остальные запреты.
# Слово «каждого» обязано быть во множественном числе — формулировка в
# единственном («the same man») в пробе 03.08.2026 разрешала переписать
# всех, кроме одного.
_IDENTITY_RULE = (
    "У каждого из них с референса сохраняются: форма и разрез глаз, форма "
    "носа, овал лица, линия губ, текстура кожи, причёска. Возраст не "
    "меняй, внешность НЕ улучшай и не приукрашивай — лицо должно остаться "
    "узнаваемым, а не стать красивее. "
)

# Операторский приём и свет. Прод-ревью 2026-09-21: «клип не очень
# интересный, мало эффектов». Прежняя формулировка «мягкое движение
# камеры» была просьбой ничего не делать — ни одного приёма модель из неё
# не извлекала, и сцены выходили статичными.
#
# Приёмы выбраны МЕДЛЕННЫЕ намеренно. Аудит KIE 24.09.2026 прямо
# предупреждает: «face identity changes during larger movement» — быстрый
# облёт или рывок камеры ломает лицо ровно там, где мы его чиним. Поэтому
# наезд/отъезд/проводка, а не динамичный монтаж внутри сцены.
#
# Склейки внутри сцены запрещены: монтаж наш, на стыках стоят переходы
# (CLIP_TRANSITIONS), и вторая склейка внутри кадра дала бы рывок.
_CAMERA_AND_LIGHT = (
    "Камера работает: медленный наезд на лицо, или плавный отъезд, или "
    "мягкая проводка за движением — один приём на сцену, без рывков. "
    "Кинематографичный свет: направленный источник, мягкие тени, объём, "
    "размытый задний план. Внутри сцены НЕ монтируй: один непрерывный "
    "кадр без склеек и смены ракурса. "
)


def build_scene_prompt(scene_prompt: str, cast: list[str], *,
                       names: dict[str, str] | None = None) -> str:
    """Собирает промпт сцены для видеомодели, принимающей фото напрямую.

    Каждый блок закрывает дефект, выверенный живой пробой:
    - привязка `@ImageN` + именованная роль — иначе привязки лица к слоту
      референса нет вовсе и модель дорисовывает посторонних либо дублирует
      героя (прод-дефект 10.09, снят пробой 10.09);
    - расстановка слева/справа — разводит людей в кадре и снижает шанс
      гибрида; её соблюдение в пробе 10.09 и доказало, что `@ImageN`
      прочитан как ссылка на слот, а не как мусор;
    - «сохрани ТОЛЬКО лицо» + «одежду перерисуй» — иначе копируется весь
      референс вместе с уличной курткой (проба 08.09);
    - место помечено как «без людей» и «человек В ЭТОМ МЕСТЕ» — иначе
      место становится плоским задником либо обрастает людьми (проба 08.09);
    - запрет коллажа — на смешанном составе модель однажды вернула две
      картинки, склеенные в одну (проба 23.08);
    - запрет посторонних с явным числом людей и поимённым списком —
      негативного поля у модели нет (контракт `generate_video_seedance`),
      запрет живёт ТОЛЬКО текстом промпта;
    - запрет текста ПОСЛЕДНЕЙ строкой: мягкую формулировку эта линейка
      игнорирует, был пойман кадр с надписью (проба 20.07). Текст в кадре
      брак: поверх него ляжет ещё и субтитр.

    ИНВАРИАНТ: слот `@ImageN` нумеруется по позиции роли в `cast`, а
    `render_scenes` строит `refs` тем же проходом по тому же `cast` —
    значит N-й слот и есть N-й URL. Связь неявная, и разорвать её молча
    может любая будущая сортировка: обращение к несуществующему слоту
    модель выкидывает ВМЕСТЕ СО ВСЕЙ ФРАЗОЙ, и участник пропадает из
    промпта целиком. Держится тестами в `tests/test_clip_image_refs.py`.

    Args:
        scene_prompt: описание сцены из раскадровки (сюжет по песне).
        cast: роли участников в том же порядке, что и референсы.
        names: имена участников из черновика (`{"hero": "Сергей"}`);
            None или отсутствующий ключ — берётся ролевое обозначение.

    Returns:
        Готовый промпт для cfg.CLIP_VIDEO_MODEL.
    """
    names = names or {}
    faces = [r for r in cast if not r.startswith("place:")]
    roster = " ".join(_role_title(r, i + 1, name=names.get(r, ""))
                      for i, r in enumerate(cast))
    who = [_role_name(r, names.get(r, "")) for r in faces]

    head = ""
    if len(faces) == 2:
        # Расстановка задаётся ДЕФОЛТОМ, а не раскадровкой: раскадровщик
        # пишет сюжет, а не мизансцену, и своего мнения о том, кто где
        # стоит, у него нет. Достаточно того, что люди разведены по кадру:
        # именно это в пробе 10.09 держало лица раздельно.
        head = f"{who[0]} слева, {who[1]} справа. "
    if faces:
        head += _IDENTITY_RULE
        head += ("Лица разных людей НЕ смешивай и черты одного на другого "
                 "НЕ переноси. ")
    if len(cast) > len(faces) and faces:
        # Ради этого сценария фича мест и делалась: «вы на фоне того самого
        # перевала». Место должно быть пространством вокруг человека.
        head += ("Люди находятся В ЭТОМ МЕСТЕ: оно пространство вокруг них, "
                 "а не плоский задник. ")

    if faces:
        # Число и поимённый список — прямо против прод-дефекта 10.09:
        # у костра модель дорисовала юношу и блондинку, а в другой сцене
        # показала героя трижды из двух референсов.
        crowd_ban = (
            f"В КАДРЕ РОВНО {len(faces)} "
            f"{'ЧЕЛОВЕК' if len(faces) == 1 else 'ЧЕЛОВЕКА'} — "
            f"{', '.join(who)}. ЗАПРЕЩЕНО добавлять любых других людей: "
            f"посторонних, массовку, прохожих, фигуры и силуэты на заднем "
            f"плане. ЗАПРЕЩЕНО показывать одного и того же человека дважды. "
            f"Держи лицо каждого неизменным до конца сцены, avoid identity "
            f"drift. ")
    else:
        # «В кадре ровно 0 человек» — формулировка бессмысленная:
        # перечислять некого, а ноль модель читает как приглашение
        # поспорить. Сцене из одних мест говорим прямо.
        crowd_ban = ("В кадре нет ни одного человека: людей не добавляй "
                     "вообще — ни героев, ни посторонних, ни массовку, ни "
                     "силуэты на заднем плане. ")

    return (
        f"{scene_prompt}. "
        f"{roster} "
        f"{head}"
        f"Одежду перерисуй под сцену, одежду с референс-фото не копируй. "
        f"Живая реалистичная съёмка, вертикальный кадр, крупный план. "
        f"{_CAMERA_AND_LIGHT}"
        f"ЗАПРЕЩЕНО: коллаж, сетка изображений, несколько кадров в одном, "
        f"склейка двух картинок — результат ровно ОДНО цельное видео. "
        f"{crowd_ban}"
        f"Без текста, надписей и титров в кадре."
    )


async def render_scenes(
    scenes: list, *, photos: dict[str, str],
    names: dict[str, str] | None = None,
    video_fn: Callable | None = None,
    text_video_fn: Callable | None = None,
    concurrency: int | None = None,
    retries: int = 3, backoff_sec: float = 4.0,
    cache_dir: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[dict]:
    """Снимает сцены клипа: фото участников идут ПРЯМО в видеомодель.

    Сборщика кадра нет. Дефект «лицо не удержано» жил в звене
    «фото → кадр → видео», где подряд сломались пять моделей; разведка
    08.09.2026 (4 живые пробы) показала, что видеомодель с прямыми
    референсами держит лица — в том числе вместе с фото места.

    Сцена без единого фото (клип про город, путешествие) идёт в
    text-to-video: пустые референсы дали бы случайных людей, а
    text-to-video ещё и вдвое дешевле.

    Упавшая сцена повторяется `retries` раз с нарастающей паузой; исчерпав
    попытки, отдаётся без видео (`status="failed"`) — клип собирается
    целым, оплаченные соседние сцены не пропадают. Прод 04.09.2026: залп
    из 11 запросов получил рейт-лимит, и одна ошибка в `asyncio.gather`
    убила весь прогон.

    Args:
        scenes: сцены раскадровки (ClipScene) с составом участников.
        photos: пути к фото по ролям (`{"hero": "/m/h.jpg"}`).
        names: имена участников из черновика (`{"hero": "Сергей"}`) —
            привязываются к слотам `@ImageN` в промпте сцены; None
            оставляет ролевые обозначения, как было до правки 10.09.
        video_fn: корутина съёмки по фото `(prompt, *, image_urls)`.
        text_video_fn: корутина съёмки без фото `(prompt)`.
        concurrency: предел одновременных задач.
        retries: число попыток на сцену.
        backoff_sec: базовая пауза между попытками, растёт линейно.
        cache_dir: папка кэша прогона; None отключает кэш.
        on_progress: вызывается как `(готово, всего)` по мере завершения.

    Returns:
        Список `{"index", "path", "status"}`, отсортированный по index.
    """
    from .media_clients import (generate_video_seedance as _seedance,
                                generate_video_text as _text)
    video_fn = video_fn or _seedance
    text_video_fn = text_video_fn or _text
    sem = asyncio.Semaphore(concurrency or cfg.CLIP_VIDEO_CONCURRENCY)
    total = len(scenes)
    done_count = 0
    lock = asyncio.Lock()
    broke = asyncio.Event()
    # Один файл переиспользуется многими сценами — заливаем каждый ровно
    # раз, иначе платим хостингу по разу на сцену.
    uploaded: dict[str, str] = {}
    up_lock = asyncio.Lock()

    async def _url_for(path: str) -> str:
        async with up_lock:
            if path not in uploaded:
                uploaded[path] = await upload_file(path)
            return uploaded[path]

    async def one(scene) -> dict:
        nonlocal done_count
        if broke.is_set():
            raise OutOfCreditsError("прогон остановлен: кончились кредиты")
        cached = _cache_get(cache_dir, scene.index)
        if cached is not None:
            out = {"index": scene.index, **cached}
        else:
            # Роли без фото молча пропускаем: раскадровка могла сослаться на
            # участника, чьё фото не дошло, — не повод ронять клип.
            # Один проход по cast даёт и роли, и URL: слот @ImageN в
            # промпте нумеруется по этому же порядку, иначе ссылка уедет
            # на чужое фото. Инвариант закреплён тестами.
            cast = [r for r in scene.cast if r in photos]
            refs = [await _url_for(photos[r]) for r in cast]
            prompt = (build_scene_prompt(scene.prompt_ru, cast, names=names)
                      if cast else scene.prompt_ru)
            out = {"index": scene.index, "path": None, "status": "failed"}
            for attempt in range(1, retries + 1):
                # Слот берётся на КАЖДУЮ попытку: иначе сцена, висящая в
                # таймауте, держит его и на повторе.
                async with sem:
                    try:
                        url = (await video_fn(prompt, image_urls=refs) if refs
                               else await text_video_fn(prompt))
                        out = {"index": scene.index, "path": url,
                               "status": "done"}
                        _cache_put(cache_dir, scene.index, out)
                        break
                    except OutOfCreditsError:
                        logger.error("сцена {}: кончились кредиты — "
                                     "останавливаем прогон", scene.index)
                        broke.set()
                        raise
                    except Exception as exc:
                        logger.warning("сцена {} попытка {}/{}: {}",
                                       scene.index, attempt, retries, exc)
                if attempt < retries:
                    # Пауза вне семафора: рейт-лимит лечится ожиданием.
                    await asyncio.sleep(backoff_sec * attempt)
        async with lock:
            done_count += 1
            if on_progress:
                on_progress(done_count, total)
        return out

    results = await asyncio.gather(*(one(s) for s in scenes),
                                   return_exceptions=True)
    # Нехватка денег — единственная причина оборвать весь прогон: она
    # относится ко всему клипу, а не к одной сцене.
    for res in results:
        if isinstance(res, OutOfCreditsError):
            raise res
    for res in results:
        if isinstance(res, BaseException):
            raise res
    return sorted(results, key=lambda r: r["index"])


def build_still_scene_cmd(png: str, dur: float, dest: str) -> list[str]:
    """Делает видеофрагмент из одного кадра с медленным наездом.

    Нужен там, где генерация сцены не удалась: клип должен остаться
    целым, а не получить дыру или битый фрагмент.

    Args:
        png: путь к старт-кадру.
        dur: длительность фрагмента, секунды.
        dest: путь результата.

    Returns:
        Команда ffmpeg списком аргументов.
    """
    zoom = f"zoompan=z='min(zoom+0.0006,1.10)':d={int(dur * 25)}:s=720x1280:fps=25"
    return ["ffmpeg", "-y", "-loop", "1", "-i", png, "-t", f"{dur}",
            "-vf", zoom, "-c:v", "libx264", "-pix_fmt", "yuv420p", dest]


def build_last_frame_cmd(src: str, dest: str) -> list[str]:
    """Вынимает последний кадр сцены в PNG.

    Args:
        src: путь к видеофайлу сцены.
        dest: путь PNG-результата.

    Returns:
        Команда ffmpeg списком аргументов.
    """
    # sseof=-0.2 — отступ от конца: ровно последний кадр ffmpeg иногда не
    # отдаёт (усечённый пакет в конце файла), и на выходе получается пусто.
    return ["ffmpeg", "-y", "-sseof", "-0.2", "-i", src,
            "-update", "1", "-frames:v", "1", dest]


def build_tail_scene_cmd(png: str, dur: float, dest: str) -> list[str]:
    """Достраивает хвост клипа медленным наездом по готовому кадру.

    Число сцен ограничено потолком (`CLIP_SCENES_HARD_MAX`), поэтому на
    длинной песне видео кончается раньше музыки. Купить ещё сцену — 57
    кредитов за то, что зритель воспримет как продолжение той же сцены;
    вместо этого берётся последний кадр УЖЕ ОПЛАЧЕННОЙ сцены и медленно
    наезжает камера. Кредитов это не стоит.

    Наезд медленнее, чем у `build_still_scene_cmd` (0.0004 против 0.0006 за
    кадр): тот закрывает 15 секунд вместо упавшей сцены, а этот тянет хвост
    произвольной длины — на длинном отрезке быстрый зум упёрся бы в потолок
    масштаба и картинка встала бы совсем.

    Args:
        png: путь к кадру (из `build_last_frame_cmd`).
        dur: длительность хвоста, секунды.
        dest: путь результата.

    Returns:
        Команда ffmpeg списком аргументов.
    """
    zoom = (f"zoompan=z='min(zoom+0.0004,1.12)':d={int(dur * 25)}"
            f":s=720x1280:fps=25")
    return ["ffmpeg", "-y", "-loop", "1", "-i", png, "-t", f"{dur}",
            "-vf", zoom, "-c:v", "libx264", "-pix_fmt", "yuv420p", dest]


def build_slowdown_cmd(src: str, factor: float, dest: str) -> list[str]:
    """Растягивает готовую сцену во времени — без покупки новой.

    Песня длиннее, чем покрывают десять сцен (145.5 с), а хвост-наезд
    ограничен `CLIP_TAIL_MAX_SEC`: остаток надо закрыть чем-то живым.
    Замедление УЖЕ оплаченной сцены через setpts кредитов не стоит и
    сохраняет движение в кадре — в отличие от застывшей картинки, которую
    прод 2026-09-11 и показал браком.

    Звук пересобирается тишиной, а не растягивается: сцены и так немые
    (`build_norm_cmd(muted=True)`), а atempo на факторах свыше 1.35 звучал
    бы провалом.

    Args:
        src: путь к нормализованной сцене.
        factor: во сколько раз растянуть (1.2 — на 20% длиннее).
        dest: путь результата.

    Returns:
        Команда ffmpeg списком аргументов.
    """
    return ["ffmpeg", "-y", "-i", src, "-f", "lavfi",
            "-i", "anullsrc=r=48000:cl=stereo",
            "-filter:v", f"setpts={factor}*PTS",
            "-map", "0:v", "-map", "1:a", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", dest]


def _stretch_last_scenes(norm_paths: list[str], durations: list[float],
                         gap: float, workdir) -> float:
    """Замедляет последние сцены, чтобы закрыть недостачу сверх хвоста.

    Правит `norm_paths` и `durations` на месте: сцена подменяется своей
    растянутой копией, её длительность растёт.

    Args:
        norm_paths: пути нормализованных сцен; правятся на месте.
        durations: длительности сцен; правятся на месте.
        gap: сколько секунд надо добрать.
        workdir: папка прогона.

    Returns:
        Сколько секунд фактически добрано замедлением.
    """
    # Тянем с конца: развязка клипа выдерживает замедление лучше завязки,
    # где действие только набирает темп.
    idxs = list(range(len(norm_paths)))[-cfg.CLIP_SLOWDOWN_SCENES:]
    gained = 0.0
    for i in idxs:
        if gained >= gap:
            break
        need = gap - gained
        factor = min(1.0 + need / durations[i], cfg.CLIP_SLOWDOWN_MAX)
        if factor <= 1.01:
            continue
        dest = str(workdir / f"slow_{i}.mp4")
        _run_ffmpeg(build_slowdown_cmd(norm_paths[i], factor, dest))
        gained += durations[i] * (factor - 1.0)
        norm_paths[i] = dest
        durations[i] = round(durations[i] * factor, 3)
    return gained


def _run_ffmpeg(cmd: list[str]) -> None:
    """Запускает ffmpeg-команду (подменяется в тестах)."""
    subprocess.run(cmd, check=True, capture_output=True, timeout=600)


async def _download(url: str, dest: str) -> str:
    """Скачивает сцену и оставляет в ней ровно одну видеодорожку.

    Grok отдаёт mp4 с вложенной обложкой-mjpeg рядом с видео и звуком.
    Монтаж берёт дорожки как `0:v`, что захватывает и обложку — фильтр
    падает с Invalid argument. Kling такого не отдавал, поэтому в
    контент-фабрике проблема не возникала; чиним у себя, не трогая общий
    assembler.

    Args:
        url: ссылка на готовый фрагмент.
        dest: куда положить файл.

    Returns:
        Локальный путь к очищенному файлу.
    """
    raw = f"{dest}.raw.mp4"
    async with httpx.AsyncClient(timeout=300) as http:
        resp = await http.get(url)
        resp.raise_for_status()
        Path(raw).write_bytes(resp.content)
    # -map 0:v:0 — первая видеодорожка; -map 0:a? — звук, если он есть.
    _run_ffmpeg(["ffmpeg", "-y", "-i", raw, "-map", "0:v:0", "-map", "0:a?",
                 "-c", "copy", dest])
    Path(raw).unlink(missing_ok=True)
    return dest


def _fit_timings(timings: list[dict], total: float) -> list[dict]:
    """Подрезает строки таймкодов по длительности клипа.

    Главные грабли задачи. Раньше субтитры по построению не могли вылезти
    за клип: они делили ту же величину `scenes * 15`. С таймкодами шкала
    становится ЧУЖОЙ — они идут по длине ПЕСНИ. Замерено на живой пробе:
    вокал до 95.027 с, клип из 6 сцен длится 90 с — 7 слов за границей.
    Раскадровку даёт LLM (6-8 сцен недетерминированно), поэтому полагаться
    на запас нельзя, а без обрезки хвост лёг бы за пределы видео и молча
    пропал.

    Args:
        timings: строки `{"start", "end", "text"}` по шкале песни.
        total: длительность клипа, секунды.

    Returns:
        Строки в пределах клипа; у пограничной строки `end` подрезан.
    """
    fitted: list[dict] = []
    for line in timings:
        if line["start"] >= total:
            continue
        fitted.append({**line, "end": min(line["end"], total)})
    dropped = len(timings) - len(fitted)
    if dropped:
        # Молчаливая потеря хвоста песни выглядела бы как норма.
        logger.warning("субтитры: {} строк за границей клипа ({} с) отброшено",
                       dropped, total)
    return fitted


def subtitle_lines(lyrics: str, *, scenes: int,
                   timings: list[dict] | None = None,
                   video_sec: float = 0.0) -> list[dict]:
    """Раскладывает строки песни субтитрами по хронометражу клипа.

    Есть таймкоды Suno — субтитры идут по ФАКТИЧЕСКОМУ пению: первая строка
    ждёт конца проигрыша, длинная висит дольше короткой. Нет (старая песня
    без идентификаторов, отказ эндпоинта) — прежняя равномерная раскладка:
    строки делят между собой всю длительность клипа.

    Равномерная ветка не переписывается сознательно: она рабочий фолбэк, а
    не мёртвый код.

    Args:
        lyrics: текст песни, возможно с разметкой Suno.
        scenes: число сцен клипа — запасной способ задать хронометраж,
            когда фактическая длина не передана.
        timings: строки `{"start", "end", "text"}` из `timings_to_lines`
            или None.
        video_sec: фактическая длина склеенного видео. Задавать её обязательно,
            когда клип достроен хвостом-наездом: «сцены × 15» его не учитывает,
            и на песне 135 с строки уехали бы на полминуты вперёд.

    Returns:
        Список `{"start", "end", "text"}` в пределах длины клипа.
    """
    total = video_sec or float(scenes * cfg.CLIP_SCENE_SEC)
    if timings:
        fitted = _fit_timings(timings, total)
        if fitted:
            # Последняя строка держится до конца картинки. Прод 2026-09-11:
            # текст пропал на 129-й секунде, музыка играла до 130.8 — почти
            # две секунды зритель смотрел клип без титров, и это читается
            # как оборванный файл. Таймкоды Suno кончаются на последнем
            # СПЕТОМ слове, а после него в треке ещё идёт проигрыш.
            fitted[-1] = {**fitted[-1], "end": round(total, 3)}
            return fitted
        # Все строки за границей клипа: остаться совсем без титров хуже,
        # чем показать их с рассинхроном, — уходим в равномерную раскладку.
        logger.warning("субтитры: таймкоды целиком за границей клипа — фолбэк")

    lines = _lyric_lines(lyrics)
    if not lines:
        return []
    span = total / len(lines)
    return [{"start": round(i * span, 3), "end": round((i + 1) * span, 3),
             "text": line}
            for i, line in enumerate(lines)]


async def assemble_clip(videos: list[dict], *, music_path: str | None,
                        lyrics: str, job_id: str,
                        timings: list[dict] | None = None,
                        song_sec: float = 0.0) -> str:
    """Склеивает сцены в клип, кладёт трек и прожигает субтитры.

    Статичные сцены (`status="still"`) — это PNG, а не видео: они сперва
    превращаются в фрагмент с наездом, иначе склейка получит картинку там,
    где ждёт видео, и развалится именно на неудачной сцене.

    Args:
        videos: результаты render_scenes.
        music_path: путь к треку Suno; None — клип без музыки.
        lyrics: текст песни — ложится субтитрами по хронометражу сцен.
        job_id: идентификатор задачи — имя файла, чтобы прогоны не затирались.
        timings: строки по таймкодам пения из `timings_to_lines`; None —
            равномерная раскладка (старая песня или отказ эндпоинта).
        song_sec: длительность трека. Если сцены её не покрывают, хвост
            достраивается наездом по последнему кадру — без покупки сцены.
            0.0 — длина неизвестна, хвост не достраивается.

    Returns:
        Путь к готовому mp4.

    Raises:
        ValueError: не уцелело ни одной сцены.
    """
    if not videos:
        raise ValueError("ни одной сцены не собралось — клип не из чего собрать")

    workdir = cfg.MEDIA_DIR / "clip" / job_id
    workdir.mkdir(parents=True, exist_ok=True)
    scene_sec = float(cfg.CLIP_SCENE_SEC)

    norm_paths: list[str] = []
    durations: list[float] = []
    for v in videos:
        idx = v["index"]
        # Имя исходника несёт расширение (ffmpeg разбирает PNG-заглушку и mp4
        # разными фильтрами) и префикс индекса — KIE отдаёт разным сценам
        # одинаковые имена вроде 0.mp4, и без префикса они затрут друг друга.
        name = Path(v["path"]).name or "scene.mp4"
        src = await _download(v["path"], str(workdir / f"{idx}_{name}"))
        if v.get("status") == "still":
            still = str(workdir / f"still_{idx}.mp4")
            _run_ffmpeg(build_still_scene_cmd(src, scene_sec, still))
            src = still
        dest = str(workdir / f"norm_{idx}.mp4")
        _run_ffmpeg(asm.build_norm_cmd(src, dest, muted=True))
        norm_paths.append(dest)
        durations.append(scene_sec)

    # Хвост: песня длиннее, чем покрывают сцены (их число ограничено
    # потолком). Достраиваем наездом по последнему кадру уже оплаченной
    # сцены — 0 кредитов вместо 57 за сцену, которую зритель всё равно
    # воспримет как продолжение предыдущей.
    #
    # Порядок важен: хвост идёт ДО аутро, иначе эмблема окажется в
    # середине клипа. И считается ДО музыки — `total` ниже должен уже
    # включать хвост, иначе трек обрежется по старому хронометражу.
    if song_sec and norm_paths:
        covered = sum(durations) - (len(durations) - 1) * asm.XF
        gap = song_sec - covered
        # Наездом тянем не больше потолка: прод 2026-09-11 — песня 130.8 с,
        # покрытие 102 с, 28.8 с застывшей картинки. Зритель читал это не
        # как выдержанную концовку, а как зависший клип.
        if gap > cfg.CLIP_TAIL_MAX_SEC:
            over = gap - cfg.CLIP_TAIL_MAX_SEC
            gained = _stretch_last_scenes(norm_paths, durations, over, workdir)
            gap -= gained
            logger.info("clip: замедлением последних сцен добрано {:.1f} с "
                        "из {:.1f} — сцену не покупаем", gained, over)
            if gap > cfg.CLIP_TAIL_MAX_SEC:
                # Деградация, а не отказ: песня настолько длиннее покрытия,
                # что и замедление её не закрыло. Клип обязан быть не короче
                # музыки, поэтому хвост всё-таки тянем — но видно это должно
                # быть в логе, а не только в готовом файле.
                logger.warning("clip: хвост {:.1f} с сверх потолка {} — песня "
                               "длиннее покрытия {} сцен", gap,
                               cfg.CLIP_TAIL_MAX_SEC, len(videos))
        if gap >= cfg.CLIP_TAIL_MIN_SEC:
            frame = str(workdir / "tail_frame.png")
            _run_ffmpeg(build_last_frame_cmd(norm_paths[-1], frame))
            tail = str(workdir / "tail.mp4")
            # +XF: хвост склеивается с предыдущей сценой через xfade, и
            # переход съедает полсекунды перекрытием. Без добавки клип
            # снова оказался бы короче песни — ровно на длину перехода.
            _run_ffmpeg(build_tail_scene_cmd(frame, gap + asm.XF, tail))
            dest = str(workdir / "norm_tail.mp4")
            _run_ffmpeg(asm.build_norm_cmd(tail, dest, muted=True))
            norm_paths.append(dest)
            durations.append(gap + asm.XF)
            logger.info("clip: хвост {:.1f} с наездом по кадру — сцену не "
                        "покупаем", gap)

    # Длина картинки без аутро — по ней раскладываются субтитры: эмблема
    # идёт уже после песни, и растягивать на неё строки нельзя.
    body_sec = round(sum(durations) - (len(durations) - 1) * asm.XF, 3)

    # Аутро — последней немой сценой в concat (как в assembly_nodes), не
    # пост-проходом: иначе хронометраж музыки его не учтёт.
    if cfg.CLIP_OUTRO_ENABLED and cfg.OUTRO_EMBLEM_PATH.exists():
        raw = str(workdir / "outro_raw.mp4")
        _run_ffmpeg(asm.build_outro_cmd(str(cfg.OUTRO_EMBLEM_PATH),
                                        cfg.OUTRO_DURATION_SEC, "9:16", raw))
        outro = str(workdir / "outro_norm.mp4")
        _run_ffmpeg(asm.build_norm_cmd(raw, outro, muted=True))
        norm_paths.append(outro)
        durations.append(cfg.OUTRO_DURATION_SEC)

    concat = str(workdir / "concat.mp4")
    _run_ffmpeg(asm.build_concat_cmd(norm_paths, durations, concat,
                                     transitions=cfg.CLIP_TRANSITIONS))
    total = round(sum(durations) - (len(durations) - 1) * asm.XF, 3)
    current = concat

    if music_path:
        with_music = str(workdir / "music.mp4")
        _run_ffmpeg(asm.build_music_overlay_cmd(current, music_path, total,
                                                with_music))
        current = with_music

    ass_path = workdir / "subs.ass"
    # Субтитры считаются по ФАКТИЧЕСКОЙ длине картинки (`body_sec`), а не
    # по раскадровке: упавшая сцена занимает свои 15 секунд заглушкой, хвост
    # добавляет произвольный кусок, а аутро идёт уже после песни — иначе
    # строки уехали бы относительно музыки.
    # Караоке-версия: слово подсвечивается в момент, когда его поют
    # (ревью 2026-08-13). Строки без пословных таймингов — старые песни без
    # alignedWords — она отдаёт обычными титрами, клип собирается всё равно.
    ass_path.write_text(asm.build_karaoke_ass(subtitle_lines(lyrics,
                                                             scenes=len(videos),
                                                             timings=timings,
                                                             video_sec=body_sec)),
                        encoding="utf-8")
    final = str(cfg.MEDIA_DIR / "clip" / f"{job_id}.mp4")
    _run_ffmpeg(asm.build_subtitles_cmd(current, str(ass_path), final))
    return final


def _tg_chat_of(job_id: str) -> str | None:
    """Возвращает чат заказчика, если он нажимал deep link бота.

    Отдельной функцией — чтобы `deliver_clip` не тащил сессию БД в свои
    тесты: подменяется одной строкой.

    Args:
        job_id: идентификатор ClipJob.

    Returns:
        chat_id строкой или None, если чат неизвестен или запрос не удался.
    """
    import uuid

    from backend.db.models import ClipJob
    from backend.db.session import SessionLocal
    try:
        with SessionLocal() as db:
            job = db.get(ClipJob, uuid.UUID(job_id))
            return job.tg_chat_id if job else None
    except Exception as exc:  # noqa: BLE001 — доставка важнее справки
        logger.warning("clip {}: чат не прочитан ({})", job_id, exc)
        return None


async def deliver_clip(job_id: str, *, contact: str, kind: str) -> None:
    """Отправляет подписанную ссылку на клип в Telegram или почтой.

    Args:
        job_id: идентификатор ClipJob (он же идентификатор клипа).
        contact: адрес доставки.
        kind: "telegram" или "email".
    """
    link = f"{settings.api_base_url}{clip_signing.sign_clip_url(job_id)}"
    text = f"Клип готов! Скачать (ссылка живёт 3 дня): {link}"
    try:
        if kind == "email":
            await get_email_channel().send(
                ChannelRecipient(email=contact), "Ваш клип готов", text)
            logger.info("clip {}: ссылка отправлена на {}", job_id, contact)
            return

        # Telegram: пишем ЗАКАЗЧИКУ, если он нажал deep link и бот узнал его
        # chat_id. По @username адресовать нельзя — Telegram не позволяет.
        chat_id = _tg_chat_of(job_id)
        if chat_id:
            buttons = None
            if settings.telegram_channel_url:
                buttons = [[{"text": "📣 Новости и продукты",
                             "url": settings.telegram_channel_url}]]
            await send_telegram_message(chat_id, text, buttons=buttons)
            logger.info("clip {}: ссылка отправлена в чат {}", job_id, chat_id)
            return

        # Чата нет — заказчик не нажимал кнопку. Клип не теряем: он лежит в
        # «Мои клипы», а админу шлём алерт, чтобы можно было передать руками.
        await send_telegram(f"{text}\nЗаказчик: {contact} (чат неизвестен)")
        logger.warning(
            "clip {}: чат заказчика {} неизвестен — ссылка ушла админу, "
            "клип забирать из «Мои клипы»", job_id, contact)
    except Exception as exc:
        # Клип уже собран и лежит на диске — провал доставки не должен
        # ронять задачу: ссылку пользователь заберёт из Studio.
        logger.warning("не удалось доставить ссылку на клип {}: {}",
                       job_id, exc)
