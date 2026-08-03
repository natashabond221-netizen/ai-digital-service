"""Смысловая раскадровка песни на 6-8 сцен для клипа с несколькими лицами.

Раньше клип строил сцену на КАЖДУЮ строку песни: 16-24 сцены, рваный сюжет и
400-590 кредитов за прогон. Здесь песня раскладывается на 6-8 смысловых сцен
по 15 секунд — драматургию события (гости собираются → герой входит → тост →
подарок → финал), а строки песни ложатся субтитрами поверх. Это одновременно
дешевле и связнее.

Раскладывает LLM, а не регулярка: «о чём эта песня и какие сцены её
рассказывают» — смысловая работа. Но платить за клип пользователь уже начал,
поэтому отказ LLM не имеет права ронять задачу: любой брак ответа уводится в
фиксированную раскадровку `fallback_storyboard`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from loguru import logger

from . import media_config as cfg

# Больше трёх лиц в кадре не собираем. Дефект живой пробы 2026-08-03: на общем
# плане с тремя людьми у гостьи удлинился нос — искажение возникло УЖЕ на кадре
# seedream, потому что лицо занимает мало пикселей. Чем больше людей, тем хуже
# каждое лицо, поэтому массовку режем, а не надеемся на промпт.
MAX_CAST_PER_SCENE = 3


@dataclass
class ClipScene:
    """Одна смысловая сцена клипа.

    Attributes:
        index: порядковый номер сцены с нуля.
        beat: драматургия сцены («гости собираются», «тост»).
        prompt_ru: описание кадра для seedream.
        cast: роли участников — "hero", "guest:0", "together".
    """

    index: int
    beat: str
    prompt_ru: str
    cast: list[str] = field(default_factory=list)


# Фиксированная раскадровка на случай отказа LLM: та же драматургия дня
# рождения, что в спеке. Обрезается под фактическое число гостей.
_FALLBACK: list[tuple[str, str, list[str]]] = [
    ("гости собираются",
     "Гости приходят на праздник, снимают верхнюю одежду в прихожей, "
     "улыбаются и переговариваются в ожидании",
     ["guest:0"]),
    ("герой входит",
     "Именинник входит в комнату, гости встречают его и хлопают в ладоши, "
     "радостные лица", ["hero", "guest:0"]),
    ("застолье",
     "Праздничный стол: именинник и гости сидят рядом, разговаривают и "
     "смеются, тарелки и бокалы на столе", ["hero", "guest:0"]),
    ("тост",
     "Гость поднимает бокал и говорит тост, именинник слушает и улыбается, "
     "оба лица крупно в кадре", ["guest:0", "hero"]),
    ("подарок",
     "Именинник разворачивает подарок, лицо освещено радостью, средний план",
     ["hero"]),
    ("веселье",
     "Именинник и гости танцуют и веселятся под музыку, тёплый свет "
     "гирлянд", ["hero", "guest:0"]),
    ("тёплый финал",
     "Именинник смотрит в камеру и тепло улыбается, мягкий вечерний свет, "
     "крупный план", ["hero"]),
]


def fallback_storyboard(*, guests: int,
                        has_together: bool) -> list[ClipScene]:
    """Фиксированная раскадровка на случай, когда LLM не дал годного ответа.

    Args:
        guests: фактическое число гостей (0 — только герой).
        has_together: есть ли совместное фото.

    Returns:
        6-8 сцен с `cast`, обрезанным под фактических участников.
    """
    scenes: list[ClipScene] = []
    for beat, prompt, cast in _FALLBACK:
        fixed = _fix_cast(cast, guests=guests, has_together=False)
        if not fixed:
            # Сцена держалась только на госте, которого нет: заменяем героем,
            # а не выбрасываем — иначе клип не доберёт до шести сцен.
            fixed = ["hero"]
        scenes.append(ClipScene(index=len(scenes), beat=beat,
                                prompt_ru=prompt, cast=fixed))
    if has_together:
        scenes[2] = ClipScene(index=2, beat="общий кадр",
                              prompt_ru="Все вместе на празднике",
                              cast=["together"])
    return _renumber(scenes[:cfg.CLIP_SCENES_MAX])


def _renumber(scenes: list[ClipScene]) -> list[ClipScene]:
    """Проставляет index подряд с нуля — по нему считается хронометраж."""
    for i, s in enumerate(scenes):
        s.index = i
    return scenes


def _fix_cast(cast: list[str], *, guests: int,
              has_together: bool) -> list[str]:
    """Оставляет в составе сцены только существующих участников.

    Ссылка на несуществующего гостя («guest:5» при двух гостях) — брак: за
    такой кадр seedream возьмёт деньги, а собирать его будет не из чего.

    Args:
        cast: состав сцены из ответа LLM.
        guests: фактическое число гостей.
        has_together: есть ли совместное фото.

    Returns:
        Отфильтрованный состав, не длиннее MAX_CAST_PER_SCENE.
    """
    out: list[str] = []
    for role in cast:
        if not isinstance(role, str):
            continue
        role = role.strip()
        if role == "hero" and "hero" not in out:
            out.append(role)
        elif role == "together" and has_together:
            # Совместное фото идёт в кадр целиком: мешать его с портретами
            # нечем — это готовая сцена, а не референс лица.
            return ["together"]
        elif re.fullmatch(r"guest:\d+", role):
            if int(role.split(":")[1]) < guests and role not in out:
                out.append(role)
    return out[:MAX_CAST_PER_SCENE]


def _parse(raw: str, *, guests: int, has_together: bool) -> list[ClipScene]:
    """Разбирает ответ LLM в сцены, отбраковывая всё сомнительное.

    Args:
        raw: сырой ответ LLM.
        guests: фактическое число гостей.
        has_together: есть ли совместное фото.

    Returns:
        Список сцен; пустой, если ответ не годен — вызывающий берёт фолбэк.
    """
    text = (raw or "").strip()
    # LLM охотно оборачивает JSON в ```json — снимаем забор, если он есть.
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except ValueError:
        logger.warning("clip storyboard: ответ LLM не JSON, беру фолбэк")
        return []

    items = data.get("scenes") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []

    scenes: list[ClipScene] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        prompt = str(item.get("prompt_ru") or "").strip()
        if not prompt:
            continue
        cast = _fix_cast(item.get("cast") or [], guests=guests,
                         has_together=has_together)
        if not cast:
            # Сцена без единого узнаваемого участника — не поздравление.
            cast = ["hero"]
        scenes.append(ClipScene(index=len(scenes),
                                beat=str(item.get("beat") or "сцена").strip(),
                                prompt_ru=prompt, cast=cast))

    if not cfg.CLIP_SCENES_MIN <= len(scenes) <= cfg.CLIP_SCENES_MAX:
        logger.warning("clip storyboard: LLM дал {} сцен вместо {}-{}, "
                       "беру фолбэк", len(scenes), cfg.CLIP_SCENES_MIN,
                       cfg.CLIP_SCENES_MAX)
        return []

    # Совместное фото — ОДНА сцена, не весь клип. Инвариант вводится до
    # дописывания героя: тот намеренно не трогает together-сцены, поэтому
    # раскадровка целиком из них проскочила бы обе проверки, и клип вышел
    # бы из одного фото, показанного шесть раз (~270 кр. за такой прогон).
    seen_together = False
    for s in scenes:
        if s.cast != ["together"]:
            continue
        if seen_together:
            s.cast = ["hero"]
        seen_together = True

    # Клип — поздравление конкретному человеку: если героя нет и в половине
    # сцен, раскадровка про кого-то другого. Дописываем его, а не бракуем
    # весь ответ: остальная драматургия может быть хорошей.
    with_hero = sum(1 for s in scenes if "hero" in s.cast)
    if with_hero * 2 < len(scenes):
        for s in scenes:
            if with_hero * 2 >= len(scenes):
                break
            if "hero" not in s.cast and s.cast != ["together"]:
                s.cast = (["hero"] + s.cast)[:MAX_CAST_PER_SCENE]
                with_hero += 1

    if has_together and not any(s.cast == ["together"] for s in scenes):
        # Совместное фото есть, а сцены под него нет: отдаём ему общий план.
        # Кадр подлинный, и seedream за него платить не придётся.
        scenes[len(scenes) // 2].cast = ["together"]

    return _renumber(scenes)


def _build_prompt(lyrics: str, *, event: str, title: str, guests: int,
                  has_together: bool, scenes: int) -> str:
    """Собирает промпт раскадровки для LLM.

    Args:
        lyrics: текст песни.
        event: повод (день рождения, юбилей).
        title: название песни.
        guests: число гостей.
        has_together: есть ли совместное фото.
        scenes: сколько сцен просить.

    Returns:
        Готовый user-промпт.
    """
    cast_lines = ['"hero" — главный герой праздника']
    for i in range(guests):
        cast_lines.append(f'"guest:{i}" — гость №{i + 1}')
    if has_together:
        cast_lines.append('"together" — совместное фото участников; сцена с '
                          'ним идёт ОДНА и только с ним')

    return (
        f"Ты — режиссёр клипа-поздравления. Повод: {event}. "
        f"Песня «{title}»:\n\n{lyrics}\n\n"
        f"Разложи песню на {scenes} СМЫСЛОВЫХ сцен по 15 секунд — это "
        f"драматургия события, а не иллюстрация каждой строки. Сцены должны "
        f"складываться в связный сюжет поздравления: от подготовки к "
        f"кульминации и тёплому финалу.\n\n"
        f"Участники (гостей — {guests}):\n" + "\n".join(cast_lines) + "\n\n"
        f"Правила:\n"
        f"- в кадре не больше {MAX_CAST_PER_SCENE} человек: чем больше людей, "
        f"тем хуже видно каждое лицо;\n"
        f"- предпочитай средний и крупный план общему — лица должны быть "
        f"хорошо видны;\n"
        f"- герой обязан быть минимум в половине сцен;\n"
        f"- prompt_ru — описание того, что ВИДНО в кадре (люди, действие, "
        f"свет, обстановка), без строк песни и без текста на экране;\n"
        f"- ссылайся только на перечисленных участников.\n\n"
        f'Ответь ТОЛЬКО JSON: {{"scenes": [{{"beat": "...", '
        f'"prompt_ru": "...", "cast": ["hero"]}}]}}'
    )


async def build_clip_storyboard(lyrics: str, *, event: str, title: str,
                                guests: int, has_together: bool,
                                router, scenes: int | None = None
                                ) -> list[ClipScene]:
    """Раскладывает песню на 6-8 смысловых сцен через LLM.

    Отказ или брак LLM не роняет задачу: пользователь уже оплатил песню, и
    клип обязан собраться — пусть по фиксированной раскадровке.

    Args:
        lyrics: текст песни.
        event: повод (день рождения, юбилей) — задаёт драматургию.
        title: название песни.
        guests: число гостей с фото.
        has_together: есть ли совместное фото.
        router: LLM-роутер фабрики (метод `acomplete`).
        scenes: желаемое число сцен; None — середина допустимого диапазона.

    Returns:
        6-8 сцен с проверенным составом участников.
    """
    want = scenes or (cfg.CLIP_SCENES_MIN + cfg.CLIP_SCENES_MAX) // 2
    prompt = _build_prompt(lyrics, event=event, title=title, guests=guests,
                           has_together=has_together, scenes=want)
    try:
        raw = await router.acomplete(
            prompt=prompt,
            system_prompt="Ты — режиссёр коротких клипов-поздравлений.",
            task_type="content", max_tokens=2000)
    except Exception as exc:
        # Любой сбой роутера, не только сетевой: раскадровка — не тот шаг,
        # ради которого стоит терять оплаченную песню.
        logger.warning("clip storyboard: LLM недоступен ({}), беру фолбэк", exc)
        raw = ""

    parsed = _parse(raw or "", guests=guests, has_together=has_together)
    if parsed:
        logger.info("clip storyboard: {} сцен от LLM", len(parsed))
        return parsed
    return fallback_storyboard(guests=guests, has_together=has_together)
