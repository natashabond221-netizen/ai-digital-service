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
from backend.services.kie_client import KieClient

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
CREDITS_PER_FRAME = 13
CREDITS_PER_VIDEO = 68
# Оценка обязана быть ПЕССИМИСТИЧНОЙ. Смысл ensure_budget — не пустить
# прогон, которому не хватит денег: недособранный клип бесполезен целиком,
# а деньги за него уже списаны. Ошибка «отказали зря» стоит одного
# пополнения баланса, ошибка «пустили и не доехали» — всей суммы прогона.
# Запас покрывает повтор упавшей сцены (retries=2 в render_scenes) и рост
# цен у KIE между выкатами.
COST_SAFETY_MARGIN = 1.15


def scene_cost(scenes: int) -> int:
    """Считает стоимость прогона в кредитах, с запасом на сбои.

    Цены сверены с кабинетом KIE 2026-09-03 по живому прогону на 10 сцен:
    `qwen3/pro-image-to-image` — 13 кр., `grok-imagine-video-1-5-preview`
    (15 с, 9:16) — 67.5 кр. Прежние 8 и 45 остались с июльской выверки и
    занижали смету в полтора раза: обещали 530 кр., списалось 791.

    Args:
        scenes: число сцен раскадровки.

    Returns:
        Ожидаемый расход в кредитах, округлённый вверх.
    """
    raw = scenes * (CREDITS_PER_FRAME + CREDITS_PER_VIDEO)
    return math.ceil(raw * COST_SAFETY_MARGIN)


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


async def render_scenes(
    scenes: list[dict], *, video_fn: Callable, concurrency: int = 4,
    retries: int = 2, backoff_sec: float = 5.0,
    cache_dir: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[dict]:
    """Оживляет старт-кадры сцен, ограничивая число одновременных задач.

    Упавшая сцена повторяется `retries` раз с нарастающей паузой; исчерпав
    попытки, отдаётся как статичный кадр (`status="still"`) — клип
    собирается целым, оплаченные соседние сцены не пропадают.

    Готовые сцены кэшируются в `cache_dir`: повторный запуск после падения
    не платит за то, что уже сгенерировано. Заглушки не кэшируются — при
    повторе имеет смысл попробовать сгенерировать их заново.

    Args:
        scenes: элементы `{"index", "prompt", "frame_url"}`.
        video_fn: корутина генерации, сигнатура `(prompt, *, image_url)`.
        concurrency: предел одновременных задач.
        retries: число попыток на сцену.
        backoff_sec: базовая пауза между попытками, растёт линейно.
        cache_dir: папка кэша прогона; None отключает кэш.
        on_progress: вызывается как `(готово, всего)` по мере завершения.

    Returns:
        Список `{"index", "path", "status"}`, отсортированный по index.
        `status` — `"done"` (видео) или `"still"` (кадр-заглушка).
    """
    sem = asyncio.Semaphore(concurrency)
    total = len(scenes)
    done_count = 0
    lock = asyncio.Lock()
    # Кончились деньги — сцены, ещё не начатые, не идут в KIE вовсе.
    # asyncio.gather не отменяет уже запущенные корутины, поэтому одного
    # `raise` мало: без флага остальные сцены отработали бы полностью
    # (прод 13.08.2026 — платные попытки уже на пустом балансе).
    broke = asyncio.Event()

    async def one(sc: dict[str, Any]) -> dict:
        nonlocal done_count
        if broke.is_set():
            raise OutOfCreditsError("прогон остановлен: кончились кредиты")
        cached = _cache_get(cache_dir, sc["index"])
        if cached is not None:
            out = {"index": sc["index"], **cached}
        else:
            out = {"index": sc["index"], "path": sc["frame_url"],
                   "status": "still"}
            for attempt in range(1, retries + 1):
                # Слот семафора берётся на КАЖДУЮ попытку отдельно: иначе
                # сцена, висящая в таймауте, держит слот и на повторе —
                # четыре таких останавливают весь конвейер.
                async with sem:
                    try:
                        url = await video_fn(sc["prompt"],
                                             image_url=sc["frame_url"])
                        out = {"index": sc["index"], "path": url,
                               "status": "done"}
                        _cache_put(cache_dir, sc["index"], out)
                        break
                    except OutOfCreditsError:
                        # Деньги кончились: ни повторять, ни продолжать
                        # остальные сцены нельзя — упрутся в тот же отказ.
                        # Прогон валится наружу, задача уходит в failed с
                        # честной причиной, оплаченные сцены лежат в кэше.
                        logger.error("сцена {}: кончились кредиты — "
                                     "останавливаем прогон", sc["index"])
                        broke.set()
                        raise
                    except Exception as exc:
                        logger.warning("сцена {} попытка {}/{}: {}",
                                       sc["index"], attempt, retries, exc)
                if attempt < retries:
                    # Пауза вне семафора: KIE отбивает по перегрузке, и
                    # мгновенный повтор отобьётся так же.
                    await asyncio.sleep(backoff_sec * attempt)
        async with lock:
            done_count += 1
            if on_progress:
                on_progress(done_count, total)
        return out

    results = await asyncio.gather(*(one(s) for s in scenes),
                                   return_exceptions=True)
    # Нехватка денег — единственная причина оборвать весь прогон: она
    # относится ко всему клипу, а не к одной сцене. Прочие сбои сцена
    # переживает заглушкой (`still`), как и раньше.
    for res in results:
        if isinstance(res, OutOfCreditsError):
            raise res
    for res in results:
        if isinstance(res, BaseException):
            raise res
    return sorted(results, key=lambda r: r["index"])


# Штатное поле Qwen под «чего в кадре быть не должно» — надёжнее запретов
# внутри основного промпта, где модель их взвешивает наравне с остальным.
# Диспропорция головы — жалоба с прода 2026-08-13; текст в кадре ловили
# ещё на seedream, там мягкая формулировка не срабатывала.
CLIP_NEGATIVE_PROMPT = (
    "непропорционально большая голова, крошечное тело, деформированная "
    "анатомия, кривые пропорции, лишние конечности, искажённые черты лица, "
    "текст, надписи, буквы, титры, субтитры, водяные знаки, логотипы, "
    "мультяшность, рисунок, размытые лица, "
    # Проба 2026-08-23: на смешанном составе (человек + место) модель
    # вернула ДВА кадра, склеенных по вертикали в один файл. Такой кадр
    # уходит в видео как есть и портит сцену. Промпт переформулирован, но
    # запрет держим и здесь — второй рубеж, не зависящий от формулировки.
    "коллаж, сетка изображений, несколько кадров в одном, раскадровка, "
    "разделительная полоса, склейка двух фотографий"
)


def _role_title(role: str, ordinal: int) -> str:
    """Человеческое имя роли для промпта кадра.

    Args:
        role: роль участника ("hero", "guest:0").
        ordinal: номер фото в промпте, с 1.

    Returns:
        Строка вида «Фото 1 — главный герой».

    Повод НЕ зашивается в имена ролей: прод-ревью 2026-08-13 — клип на
    годовщину свадьбы получил сюжет про день рождения, потому что здесь
    стояло «именинник, главный герой праздника», и модель семь сцен
    подряд рисовала именины. Драматургию задаёт раскадровка, знающая
    настоящий повод; кадру достаточно знать, КТО есть кто.
    """
    if role == "hero":
        who = "главный герой"
    elif role.startswith("guest:"):
        who = f"гость №{int(role.split(':')[1]) + 1}"
    elif role.startswith("place:"):
        # Место — не участник: у него нет лица, которое надо сохранить,
        # зато есть обстановка, которую надо узнать. Говорим об этом прямо,
        # иначе модель ищет на фото человека и дорисовывает его.
        return (f"Фото {ordinal} — МЕСТО (без людей): сохрани его "
                f"узнаваемость — постройки, ландшафт, характерные детали и "
                f"цвета.")
    else:
        who = "участник"
    return f"Фото {ordinal} — {who}."


def build_multiface_prompt(scene_prompt: str, cast: list[str]) -> str:
    """Собирает промпт кадра на НЕСКОЛЬКО лиц.

    Каждый блок закрывает свой дефект, выверенный живыми пробами:
    - порядок референсов проговаривается по номерам фото: без этого
      seedream вправе слепить разных людей в одно лицо (проба 2026-08-03);
    - запрет смешения черт — тот же блок, что подтверждён пробой;
    - средний/крупный план вместо общего: на общем плане с тремя людьми у
      гостьи удлинился нос — лицо занимало мало пикселей уже НА КАДРЕ
      seedream, Grok донёс искажение честно;
    - свобода одежды и фона: иначе модель копирует референс буквально и
      тащит в застолье рабочий бейдж с рубашки (проба 2026-07-20);
    - жёсткий запрет текста ПОСЛЕДНЕЙ строкой: мягкую формулировку
      seedream игнорирует — пойман кадр с надписью «Через года, через
      огонь и лёд». Текст в кадре — брак: поверх него ляжет ещё и субтитр.

    Args:
        scene_prompt: описание кадра из раскадровки.
        cast: роли участников в том же порядке, в каком идут референсы.

    Returns:
        Готовый промпт для сборщика кадра (cfg.CLIP_FRAME_MODEL).
    """
    roster = " ".join(_role_title(r, i + 1) for i, r in enumerate(cast))
    faces = [r for r in cast if not r.startswith("place:")]
    n_places = len(cast) - len(faces)

    # Шапка зависит от состава. «На фото РАЗНЫЕ люди» для фото места — прямая
    # ложь модели: она начнёт искать там человека и дорисует его. Три случая:
    # только места, только люди, и смешанный кадр (человек на фоне места) —
    # ради последнего фича и делалась.
    if not faces:
        head = (f"На референс-фото — МЕСТА без людей, в том же порядке, что "
                f"перечислены ниже. Сохрани их узнаваемость: постройки, "
                f"ландшафт, характерные детали и цвета. В кадре НЕТ ЛЮДЕЙ — "
                f"не добавляй ни людей, ни их силуэтов. Ракурс, время суток и "
                f"освещение подбирай под сцену. ")
    elif n_places:
        # «Референс-фото ДВУХ ВИДОВ» модель поняла как «отдай два варианта» и
        # вернула вертикальную склейку двух кадров в одном файле (проба
        # 2026-08-23). Контрольный кадр старым промптом склейки не дал —
        # виновата была формулировка, не модель. Поэтому: ОДИН кадр
        # проговаривается первым словом, а состав перечисляется без слова
        # «виды».
        head = (f"Собери ОДИН цельный кадр (одно изображение, НЕ коллаж, НЕ "
                f"несколько вариантов) из референс-фото, перечисленных ниже "
                f"по порядку: {len(faces)} с людьми, по одному человеку на "
                f"фото, и {n_places} с местом. Людей сохрани по лицам: черты, "
                f"возраст, причёску — каждый должен остаться узнаваемым, НЕ "
                f"смешивай лица. Место сохрани по обстановке. Человек должен "
                f"находиться В ЭТОМ МЕСТЕ: место — не плоский задник, а "
                f"пространство вокруг него. Людей в кадре ровно "
                f"{len(faces)}. Одежду, позу и ракурс подбирай под сцену. ")
    else:
        head = (f"На референс-фото — РАЗНЫЕ люди, по одному человеку на "
                f"каждом фото, в том же порядке, что перечислены ниже. "
                f"Сохрани лицо КАЖДОГО без изменений: черты, возраст, "
                f"причёску, форму головы — каждый должен остаться узнаваемым. "
                f"НЕ смешивай лица разных людей, НЕ переноси черты одного на "
                f"другого, НЕ делай их похожими друг на друга. Людей в кадре "
                f"ровно столько, сколько референс-фото. Всё остальное "
                f"перерисуй заново: одежду, позу, ракурс, освещение и фон "
                f"подбирай под сцену, не копируй их с фото. ")

    # Требование крупного плана — про лица. В кадре без людей оно вредит:
    # вид просят снять широко, иначе от места остаётся кусок стены.
    if faces:
        framing = (
            "Живая реалистичная фотография, вертикальный кадр. Снято средним "
            "или крупным планом, НЕ общим: камера близко к людям, лица видно "
            "отчётливо. Анатомия правильная: голова, шея, плечи и тело в "
            "естественных человеческих пропорциях — голова НЕ увеличена "
            "относительно тела. Крупность даёт близкая камера, а не раздутая "
            "голова. ")
    else:
        framing = ("Живая реалистичная фотография, вертикальный кадр. "
                   "Кинематографичный общий или средний план: место видно "
                   "целиком, с глубиной и воздухом. ")

    # Запреты идут ПОСЛЕДНИМИ и в самом промпте: у Seedream 5 Lite нет
    # штатного negative_prompt, где они жили при Qwen. Потеряй мы их при
    # переезде — вернулись бы разом три прод-дефекта: текст в кадре,
    # раздутая голова и склейка двух кадров в один файл (проба 23.08).
    return (
        f"{head}"
        f"{roster} "
        f"Кадр: {scene_prompt}. "
        f"{framing}"
        f"ЗАПРЕЩЕНО: коллаж, сетка изображений, несколько кадров в одном, "
        f"раскадровка, разделительная полоса, склейка двух фотографий — "
        f"результат ровно ОДНО цельное изображение. "
        f"ЗАПРЕЩЕНО: непропорционально большая голова, крошечное тело, "
        f"деформированная анатомия, лишние конечности, искажённые черты "
        f"лица, мультяшность, рисунок, размытые лица. "
        # Запрет текста держим ПОСЛЕДНИМ: мягкую формулировку seedream
        # игнорирует — пойман кадр с надписью (проба 2026-07-20).
        f"ЗАПРЕЩЕНО: любой текст, надписи, титры, субтитры, слова, буквы, "
        f"логотипы в кадре. Кадр БЕЗ ЕДИНОЙ БУКВЫ."
    )


async def build_frames(storyboard: list, *,
                       photos: dict[str, str],
                       retries: int = 3,
                       backoff_sec: float = 4.0) -> list[dict]:
    """Готовит старт-кадры сцен с лицами всех участников.

    Кадр идёт image→image от фото участников сцены: без референсов модель
    рисует случайные лица, и клип перестаёт быть поздравлением конкретным
    людям. Сцена на совместном фото минует сборщик кадра — лица там
    подлинные, платить за пересборку незачем.

    Grok принимает только публичные URL, поэтому локальные файлы
    выкладываются через upload_file.

    Запросы идут пачками по `cfg.CLIP_FRAME_CONCURRENCY` и переживают
    отказ: сцена повторяется `retries` раз с нарастающей паузой, а
    исчерпав попытки — отдаётся с исходным фото участника вместо
    собранного кадра. Прод 04.09.2026: 11 сцен ушли в модель залпом,
    провайдер отбил по рейт-лимиту, и одна ошибка в `asyncio.gather`
    уронила ВЕСЬ прогон — 0 из 11 сцен, ни одной видеогенерации. Клип
    важнее отдельного кадра, поэтому сбой стоит сцене вида, а не жизни.

    Args:
        storyboard: смысловые сцены (ClipScene) с составом участников.
        photos: пути к фото по ролям, например
            `{"hero": "/m/h.jpg", "guest:0": "/m/g.jpg"}`.
        retries: число попыток сборки одного кадра.
        backoff_sec: базовая пауза между попытками, растёт линейно.

    Returns:
        Список `{"index", "prompt", "frame_url"}` по порядку сцен.
    """
    client = KieClient(base_url=cfg.KIE_BASE_URL,
                       api_key=os.environ["KIE_API_KEY"])
    # Один и тот же файл переиспользуется многими сценами — заливаем каждый
    # ровно раз, иначе платим хостингу за одно фото по разу на сцену.
    uploaded: dict[str, str] = {}
    lock = asyncio.Lock()
    # Залп из 11 сцен ловит рейт-лимит провайдера — держим пачками.
    sem = asyncio.Semaphore(cfg.CLIP_FRAME_CONCURRENCY)

    async def _url_for(path: str) -> str:
        async with lock:
            if path not in uploaded:
                uploaded[path] = await upload_file(path)
            return uploaded[path]

    async def one(scene) -> dict:
        # Роли без фото молча пропускаем: раскадровка могла сослаться на
        # участника, чьё фото не дошло, — это не повод ронять весь клип.
        cast = [r for r in scene.cast if r in photos]

        if cast == ["together"]:
            url = await _url_for(photos["together"])
            return {"index": scene.index, "prompt": scene.prompt_ru,
                    "frame_url": url}

        if not cast:
            cast = ["hero"] if "hero" in photos else list(photos)[:1]

        prompt = build_multiface_prompt(scene.prompt_ru, cast)
        refs = [await _url_for(photos[r]) for r in cast]
        # Контракт seedream/5-lite-image-to-image по её документации:
        # референсы — массив image_urls, ПРОПОРЦИИ — aspect_ratio,
        # разрешение — quality ("basic" = 2K). Поля Qwen (image_size,
        # resolution, prompt_extend, negative_prompt) эта модель не знает:
        # имена у моделей совпадают обманчиво, перенос вслепую даёт 4xx.
        for attempt in range(1, retries + 1):
            async with sem:
                try:
                    url, _ = await client.create_and_wait(
                        model=cfg.CLIP_FRAME_MODEL,
                        input={"prompt": prompt, "image_urls": refs,
                               "aspect_ratio": "9:16",
                               "quality": cfg.CLIP_FRAME_QUALITY},
                        max_wait=cfg.FRAME_MAX_WAIT,
                        poll_interval=cfg.FRAME_POLL)
                    return {"index": scene.index, "prompt": prompt,
                            "frame_url": url}
                except Exception as exc:
                    logger.warning("кадр сцены {} попытка {}/{}: {}",
                                   scene.index, attempt, retries, exc)
            if attempt < retries:
                # Пауза вне семафора: слот держать незачем, а рейт-лимит
                # лечится именно ожиданием — мгновенный повтор отобьётся.
                await asyncio.sleep(backoff_sec * attempt)

        # Кадр не собрался. Отдаём исходное фото участника: сцена потеряет
        # задуманный вид, но клип останется целым, а лицо — подлинным.
        logger.error("кадр сцены {} не собрался — идём с исходным фото",
                     scene.index)
        return {"index": scene.index, "prompt": prompt,
                "frame_url": refs[0]}

    frames = await asyncio.gather(*(one(s) for s in storyboard))
    return sorted(frames, key=lambda f: f["index"])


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
