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
import math
import re
from dataclasses import dataclass, field

from loguru import logger

from . import media_config as cfg
from .assembler import XF

# Больше двух лиц в кадре не собираем. Причина — identity blending: вендорские
# гайды видеомодели прямо называют свыше двух персонажей зоной отказа, где лица
# смешиваются и путаются местами. Прод-ревью 2026-09-10 это подтвердило: в сцене
# с тремя лицами герой оказался продублирован — три человека из двух референсов.
# Прежний потолок 3 стоял по пробе 03.08 и по другой причине («лицо занимает мало
# пикселей» на кадре seedream); сборщика кадра больше нет, а проблема осталась.
# CLIP_MAX_GUESTS этим не задет: гостей в клипе теперь до восьми (всего до
# девяти лиц), просто в ОДНОМ кадре их одновременно максимум двое (считая
# героя) — девять человек показываются в РАЗНЫХ сценах, а не сразу.
MAX_CAST_PER_SCENE = 2


@dataclass
class ClipScene:
    """Одна смысловая сцена клипа.

    Attributes:
        index: порядковый номер сцены с нуля.
        beat: драматургия сцены («гости собираются», «тост»).
        prompt_ru: описание кадра для seedream.
        cast: роли участников — "hero", "guest:0", "together".
        duration: длина сцены в склейке, секунды, ВМЕСТЕ с переходом XF
            к следующей; None — прежняя фиксированная CLIP_SCENE_SEC.
    """

    index: int
    beat: str
    prompt_ru: str
    cast: list[str] = field(default_factory=list)
    duration: float | None = None


# Фиксированная раскадровка на случай отказа LLM. Повод НЕ зашивается:
# прод-ревью 2026-08-13 — клип на годовщину свадьбы получил сюжет про день
# рождения. Сцены нейтральные и годятся любому поводу; конкретику даёт
# LLM, знающая событие. Обрезается под фактическое число гостей.
_FALLBACK: list[tuple[str, str, list[str]]] = [
    ("сборы",
     "Близкие приходят, снимают верхнюю одежду в прихожей, "
     "улыбаются и переговариваются в ожидании",
     ["guest:0"]),
    ("герой входит",
     "Главный герой входит в комнату, его встречают и хлопают в ладоши, "
     "радостные лица", ["hero", "guest:0"]),
    ("застолье",
     "Накрытый стол: главный герой и близкие сидят рядом, разговаривают и "
     "смеются, тарелки и бокалы на столе", ["hero", "guest:0"]),
    ("тост",
     "Гость поднимает бокал и говорит тост, главный герой слушает и "
     "улыбается, оба лица крупно в кадре", ["guest:0", "hero"]),
    ("тёплый момент",
     "Главный герой растроган, лицо освещено радостью, средний план",
     ["hero"]),
    ("веселье",
     "Главный герой и близкие танцуют и веселятся под музыку, тёплый свет "
     "гирлянд", ["hero", "guest:0"]),
    ("тёплый финал",
     "Главный герой смотрит в камеру и тепло улыбается, мягкий вечерний свет, "
     "крупный план", ["hero"]),
]


# Фолбэк для песни БЕЗ героев («Что у тебя на душе»): застолье и тост там
# невозможны — поздравлять некого. Сцены нейтральные и держатся на дороге,
# природе и смене света: годятся и путешествию, и песне о городе, и о
# настроении. Конкретику даёт LLM, знающая текст.
_FALLBACK_PLACES: list[tuple[str, str]] = [
    ("рассвет",
     "Пустая дорога на рассвете, туман над обочиной, первые лучи солнца, "
     "широкий кинематографичный кадр"),
    ("движение",
     "Вид из окна едущей машины: пейзаж смазан движением, солнце мелькает "
     "между деревьями"),
    ("простор",
     "Панорама открытого пространства до горизонта, высокое небо с облаками, "
     "глубина кадра"),
    ("остановка",
     "Тихое место для привала: следы недавнего присутствия людей, но людей в "
     "кадре нет, мягкий дневной свет"),
    ("вода",
     "Вода вблизи: блики на поверхности, отражение неба, медленное движение"),
    ("закат",
     "Тёплый закатный свет заливает пейзаж, длинные тени, спокойствие"),
    ("ночь",
     "Ночное небо со звёздами над тёмным силуэтом пейзажа, огни вдалеке, "
     "глубокий синий тон"),
]


def clip_coverage_sec(scenes: int) -> float:
    """Сколько секунд закрывают `scenes` сцен после склейки.

    Сцены сшиваются через xfade, и каждый стык съедает `XF` секунд
    перекрытием: «сцены × 15» завышает хронометраж на полсекунды за стык.
    Считать это в одном месте обязательно — и раскадровка, и сборка
    опираются на одну и ту же величину.

    Args:
        scenes: число сцен.

    Returns:
        Длительность склеенной картинки в секундах.
    """
    return scenes * cfg.CLIP_SCENE_SEC - max(scenes - 1, 0) * XF


def scenes_for_song(duration_s: float) -> int:
    """Сколько сцен нужно, чтобы после клипа не осталось стоп-кадра.

    Прод-ревью 2026-08-13: хронометраж считался как «число сцен × 15 с» и
    о длине песни не знал ничего — клип обрывался раньше музыки.

    Прод-ревью 2026-09-11: песня 130.8 с, семь сцен покрыли 102 с, а
    оставшиеся 28.8 с добивались наездом по последнему кадру — четверть
    клипа зритель смотрел застывшую картинку. Поэтому сцен заказывается
    столько, чтобы НЕПОКРЫТЫЙ остаток уложился в `CLIP_TAIL_MAX_SEC`, а не
    просто «не меньше длины трека».

    Компромисс принят сознательно: прежний инвариант «одна секунда песни не
    покупает целую сцену» полностью не сохраняется — точка разрыва просто
    переезжает (теперь она у 131.0 с вместо 105 с). Гистерезис не вводим:
    он сделал бы цену клипа непредсказуемой, а стоп-кадр в четверть клипа
    хуже одной лишней сцены у песен ровно на границе.

    Args:
        duration_s: длительность трека в секундах; 0.0 — неизвестна
            (ffprobe не смог), тогда берётся прежний минимум.

    Returns:
        Число сцен в пределах [CLIP_SCENES_MIN, CLIP_SCENES_HARD_MAX].
    """
    if duration_s <= 0:
        return cfg.CLIP_SCENES_MIN
    # Решаем coverage(n) >= duration - TAIL_MAX относительно n:
    # n*15 - (n-1)*XF >= need  ->  n >= (need - XF) / (15 - XF).
    need = duration_s - cfg.CLIP_TAIL_MAX_SEC
    scenes = math.ceil((need - XF) / (cfg.CLIP_SCENE_SEC - XF))
    return max(cfg.CLIP_SCENES_MIN, min(scenes, cfg.CLIP_SCENES_HARD_MAX))


def fallback_storyboard(*, guests: int, has_together: bool,
                        has_hero: bool = True, places: int = 0,
                        scenes: int | None = None) -> list[ClipScene]:
    """Фиксированная раскадровка на случай, когда LLM не дал годного ответа.

    Args:
        guests: фактическое число гостей (0 — только герой).
        has_together: есть ли совместное фото.
        has_hero: есть ли фото героя. False — берётся ветка без людей:
            застолье и тост там невозможны, в кадре только места.
        places: число фото мест.
        scenes: сколько сцен нужно под длину песни; None — прежний
            потолок CLIP_SCENES_MAX. Фолбэк берётся при ЛЮБОМ отказе LLM,
            и, игнорируя эту величину, он возвращал бы клип короче
            музыки — с тем самым хвостом-стоп-кадром, против которого
            `scenes_for_song` и считается.

    Returns:
        Запрошенное число сцен с `cast`, обрезанным под фактических
        участников; при нехватке заготовок они повторяются по кругу —
        показать драматургию дважды лучше, чем показать стоп-кадр.
    """
    want = max(scenes or cfg.CLIP_SCENES_MAX, cfg.CLIP_SCENES_MIN)
    if not has_hero:
        picked = [_FALLBACK_PLACES[i % len(_FALLBACK_PLACES)]
                  for i in range(want)]
        return _renumber([
            ClipScene(index=i, beat=beat, prompt_ru=prompt,
                      cast=([f"place:{i % places}"] if places else []))
            for i, (beat, prompt) in enumerate(picked)
        ])

    built: list[ClipScene] = []
    for beat, prompt, cast in (_FALLBACK[i % len(_FALLBACK)]
                               for i in range(want)):
        fixed = _fix_cast(cast, guests=guests, has_together=False,
                          has_hero=has_hero, places=places)
        if not fixed:
            # Сцена держалась только на госте, которого нет: заменяем героем,
            # а не выбрасываем — иначе клип не доберёт до шести сцен.
            fixed = ["hero"]
        built.append(ClipScene(index=len(built), beat=beat,
                               prompt_ru=prompt, cast=fixed))
    if has_together:
        built[2] = ClipScene(index=2, beat="общий кадр",
                             prompt_ru="Все вместе, тёплый общий кадр",
                             cast=["together"])
    # Фолбэк написан на одном «guest:0»: без раздачи гости №2 и дальше не
    # появились бы в клипе никогда, а фолбэк берётся при любом отказе LLM.
    _spread_guests(built, guests=guests)
    # Мест в заготовках `_FALLBACK` нет вовсе (они писались под застолье),
    # поэтому без раздачи загруженное фото места терялось бы при каждом
    # отказе LLM — прод-ревью 2026-09-14.
    _spread_places(built, places=places)
    return _renumber(built)


def time_scenes(scenes: list[ClipScene], starts: list[int],
                lines: list[dict]) -> list[ClipScene]:
    """Даёт каждой сцене длину её смыслового куска по таймкодам пения.

    Прод-ревью 06.10 (клип родителям): сцены шли по 10 с, а пение — нет;
    «мама Тоня несёт пирог» стояла на экране, пока пели уже про папу Вову.
    Здесь сцена k начинается ровно с первого слова своей первой строки.

    Каждый стык съедает XF секунд перекрытием, поэтому длина сцены — кусок
    плюс XF; у последней перекрытия нет. Первая сцена забирает вступление
    с нуля, последняя держится CLIP_SCENE_END_PAD_SEC после последнего
    слова — остаток трека закрывает сборка, как и раньше.

    Модель видео снимает 4-15 с: кусок короче CLIP_SCENE_MIN_SEC отдаётся
    предыдущей сцене, длиннее — снимается несколькими кадрами с разных
    ракурсов. Сцена без фото идёт в text-to-video, там потолок —
    CLIP_SCENE_SEC.

    Args:
        scenes: смысловые сцены по порядку.
        starts: индекс первой строки каждой сцены в `lines`, по возрастанию.
        lines: строки `{"start", "end", "text"}` из `timings_to_lines`.

    Returns:
        Сцены с заполненным `duration`, пронумерованные заново.
    """
    end = lines[-1]["end"] + cfg.CLIP_SCENE_END_PAD_SEC
    bounds = [0.0] + [lines[i]["start"] for i in starts[1:]]

    # Короткий кусок не снимается отдельно: модель меньше 4 с не делает, а
    # кадр на две секунды зритель читает как мелькание.
    kept: list[tuple[ClipScene, float]] = []
    for k, (scene, t) in enumerate(zip(scenes, bounds)):
        nxt = bounds[k + 1] if k + 1 < len(bounds) else end
        if kept and nxt - t < cfg.CLIP_SCENE_MIN_SEC:
            continue
        kept.append((scene, t))

    out: list[ClipScene] = []
    for k, (scene, t) in enumerate(kept):
        nxt = kept[k + 1][1] if k + 1 < len(kept) else end
        cap = cfg.CLIP_SCENE_MAX_SEC if scene.cast else cfg.CLIP_SCENE_SEC
        parts = math.ceil((nxt - t) / (cap - XF))
        # Границы кадров округляются, а длина берётся их разностью: так
        # ошибка округления не копится от кадра к кадру и сцена следующего
        # куска встаёт ровно на своё слово.
        cuts = [round(t + (nxt - t) * p / parts, 3) for p in range(parts + 1)]
        for p in range(parts):
            last = k == len(kept) - 1 and p == parts - 1
            prompt = (scene.prompt_ru if p == 0 else
                      f"{scene.prompt_ru}. Продолжение того же действия, "
                      f"другой ракурс и крупность плана")
            out.append(ClipScene(
                index=0, beat=scene.beat, prompt_ru=prompt,
                cast=list(scene.cast),
                duration=round(cuts[p + 1] - cuts[p] + (0 if last else XF),
                               3)))
    return _renumber(out)


def _renumber(scenes: list[ClipScene]) -> list[ClipScene]:
    """Проставляет index подряд с нуля — по нему считается хронометраж."""
    for i, s in enumerate(scenes):
        s.index = i
    return scenes


def _fix_cast(cast: list[str], *, guests: int, has_together: bool,
              has_hero: bool = True, places: int = 0) -> list[str]:
    """Оставляет в составе сцены только существующих участников.

    Ссылка на несуществующего гостя («guest:5» при двух гостях) — брак: за
    такой кадр seedream возьмёт деньги, а собирать его будет не из чего.

    Args:
        cast: состав сцены из ответа LLM.
        guests: фактическое число гостей.
        has_together: есть ли совместное фото.
        has_hero: есть ли фото героя.
        places: фактическое число фото мест.

    Returns:
        Отфильтрованный состав, не длиннее MAX_CAST_PER_SCENE.
    """
    out: list[str] = []
    for role in cast:
        if not isinstance(role, str):
            continue
        role = role.strip()
        if role == "hero" and has_hero and "hero" not in out:
            out.append(role)
        elif role == "together" and has_together:
            # Совместное фото идёт в кадр целиком: мешать его с портретами
            # нечем — это готовая сцена, а не референс лица.
            return ["together"]
        elif re.fullmatch(r"guest:\d+", role):
            if int(role.split(":")[1]) < guests and role not in out:
                out.append(role)
        elif re.fullmatch(r"place:\d+", role):
            # Место не человек: в лимит MAX_CAST_PER_SCENE (он про лица) не
            # входит, но и ссылка на несуществующее фото — тот же брак.
            if int(role.split(":")[1]) < places and role not in out:
                out.append(role)
    faces = [r for r in out if not r.startswith("place:")]
    spots = [r for r in out if r.startswith("place:")]
    if len(faces) > MAX_CAST_PER_SCENE:
        # Молчаливое отрезание не разберёшь по логу прод-прогона: при
        # потолке 2 из ответа LLM теперь регулярно выпадает третий гость,
        # и видеть это надо сразу, а не гадать по готовому клипу.
        logger.debug("clip storyboard: состав {} обрезан до {} лиц",
                     faces, MAX_CAST_PER_SCENE)
    # Одно место на сцену: два разных вида в одном кадре собрать нечем.
    return faces[:MAX_CAST_PER_SCENE] + spots[:1]


def _spread_guests(scenes: list[ClipScene], *, guests: int) -> None:
    """Раздаёт по сценам гостей, не попавших в кадр ни разу.

    Пользователь загрузил фото гостя и платит за клип, где этого человека
    нет вовсе, — продуктовый брак. А выпасть гость может легко: потолок
    лиц в кадре теперь два, LLM охотно ведёт всю раскадровку на первом
    госте, а фолбэк на нём и написан.

    Правится раздачей, а не возвратом потолка обратно: три лица в кадре и
    есть причина прод-дефекта 2026-09-10 (герой продублирован).

    Args:
        scenes: сцены раскадровки; правятся на месте.
        guests: фактическое число гостей с фото.

    Ставим гостя в сцену со свободным слотом лица (герой + один гость —
    уже полный кадр), поэтому сначала берутся сцены с одним лицом.
    Together-сцена не трогается: это готовый кадр, а не набор референсов.
    """
    seen = {r for s in scenes for r in s.cast}
    missing = [f"guest:{i}" for i in range(guests)
               if f"guest:{i}" not in seen]
    if not missing:
        return
    free = [s for s in scenes if s.cast != ["together"]
            and len([r for r in s.cast if not r.startswith("place:")])
            < MAX_CAST_PER_SCENE]
    for role, scene in zip(missing, free):
        scene.cast = scene.cast + [role]
    # Свободных слотов не хватило: подменяем в сцене того гостя, что и так
    # показан в других сценах, — лучше показать всех по разу, чем одного
    # шесть раз, а другого ни разу. Донор берётся с конца, чтобы завязка
    # клипа осталась как задумана.
    donors = [s for s in reversed(scenes) if s.cast != ["together"]
              and any(r.startswith("guest:") for r in s.cast)]
    for role, scene in zip(missing[len(free):], donors):
        first = next(i for i, r in enumerate(scene.cast)
                     if r.startswith("guest:"))
        scene.cast = [role if i == first else r
                      for i, r in enumerate(scene.cast)]
    if missing:
        logger.debug("clip storyboard: гости {} раздобавлены в сцены",
                     missing)


def _spread_places(scenes: list[ClipScene], *, places: int) -> None:
    """Раздаёт по сценам места, не попавшие в кадр ни разу.

    Прод-ревью 2026-09-14 (клип Руслана): пользователь загрузил фото мест,
    и ни одно из них не попало в клип. Для гостей такая страховка есть
    (`_spread_guests`), для мест её не было вовсе: в режиме поздравления
    LLM ведёт раскадровку застольем и про места не вспоминает, хотя блок
    о них в промпте есть. Загруженное и оплаченное фото обязано попасть в
    кадр — это тот же продуктовый брак, что и потерянный гость.

    Место добавляется К составу сцены, а не вместо кого-то: в лимит
    MAX_CAST_PER_SCENE (он про лица) место не входит, и вытеснять им
    героя нельзя. Сцены берутся с конца: завязка клипа остаётся как
    задумана, а места ложатся ближе к середине и финалу.

    Args:
        scenes: сцены раскадровки; правятся на месте.
        places: фактическое число фото мест.
    """
    if not places:
        return
    seen = {r for s in scenes for r in s.cast if r.startswith("place:")}
    missing = [f"place:{i}" for i in range(places)
               if f"place:{i}" not in seen]
    if not missing:
        return
    # Together — готовый кадр целиком, места в него не подмешать.
    free = [s for s in reversed(scenes)
            if s.cast != ["together"]
            and not any(r.startswith("place:") for r in s.cast)]
    for role, scene in zip(missing, free):
        scene.cast = scene.cast + [role]
    if missing:
        logger.debug("clip storyboard: места {} раздобавлены в сцены",
                     missing)


def _parse(raw: str, *, guests: int, has_together: bool,
           want: int | None = None, has_hero: bool = True,
           places: int = 0,
           first_lines: list | None = None) -> list[ClipScene]:
    """Разбирает ответ LLM в сцены, отбраковывая всё сомнительное.

    Args:
        raw: сырой ответ LLM.
        guests: фактическое число гостей.
        has_together: есть ли совместное фото.
        first_lines: если передан — сюда по порядку принятых сцен
            складывается их `first_line` как есть (проверяет
            `_line_starts`).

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
                         has_together=has_together, has_hero=has_hero,
                         places=places)
        if not cast:
            # Сцена без единого узнаваемого участника — не поздравление.
            cast = ["hero"]
        scenes.append(ClipScene(index=len(scenes),
                                beat=str(item.get("beat") or "сцена").strip(),
                                prompt_ru=prompt, cast=cast))
        if first_lines is not None:
            first_lines.append(item.get("first_line"))

    # Верхняя граница — сколько сцен ЗАПРОСИЛИ: под длинную песню их может
    # быть больше прежнего потолка в 8, и такая раскадровка не брак.
    top = max(want or cfg.CLIP_SCENES_MAX, cfg.CLIP_SCENES_MAX)
    if not cfg.CLIP_SCENES_MIN <= len(scenes) <= top:
        logger.warning("clip storyboard: LLM дал {} сцен вместо {}-{}, "
                       "беру фолбэк", len(scenes), cfg.CLIP_SCENES_MIN, top)
        return []

    # Совместное фото — до трети клипа, но не весь клип.
    #
    # Прежде разрешалась ровно ОДНА такая сцена. Потолок стоял против
    # вырождения: раскадровка целиком из together дала бы клип из одного
    # снимка, показанного шесть раз (~270 кр. за такой прогон). Но само
    # групповое фото — самый НАДЁЖНЫЙ кадр клипа: оно идёт в модель
    # целиком, лица не пересобираются и потому держатся (проверено на
    # проде 2026-09-11). Запирать его в одну сцену из десяти незачем.
    #
    # Треть выбрана как граница, за которой клип перестаёт быть клипом:
    # при десяти сценах это три кадра, при шести — два, а вырождение в
    # «одно фото на весь прогон» по-прежнему отсекается.
    #
    # Инвариант вводится до дописывания героя: тот намеренно не трогает
    # together-сцены, поэтому раскадровка целиком из них проскочила бы обе
    # проверки.
    cap = max(1, len(scenes) // 3)
    togethers = 0
    for s in scenes:
        if s.cast != ["together"]:
            continue
        togethers += 1
        if togethers > cap:
            s.cast = ["hero"]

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

    # После дописывания героя: он важнее, и раздача не имеет права занять
    # слот, который герою ещё понадобится.
    _spread_guests(scenes, guests=guests)
    # Места — последними: слот лица они не занимают, поэтому никому не
    # мешают, но и раздаваться должны по УЖЕ окончательному составу.
    _spread_places(scenes, places=places)

    if has_together and not any(s.cast == ["together"] for s in scenes):
        # Совместное фото есть, а сцены под него нет: отдаём ему общий план.
        # Кадр подлинный, и seedream за него платить не придётся.
        #
        # Сцена ищется БЕЗ места: состав присваивается целиком, и раздача
        # мест выше уже могла занять середину. Прод-разбор 2026-09-14 —
        # на трёх местах и шести сценах `place:2` молча стирался, то есть
        # оплаченное фото в клип не попадало. Отсчёт от середины наружу:
        # общий план в завязке или у самого финала смотрится хуже.
        mid = len(scenes) // 2
        order = sorted(range(len(scenes)), key=lambda i: (abs(i - mid), i))
        free = next((i for i in order
                     if not any(r.startswith("place:")
                                for r in scenes[i].cast)), None)
        # Все сцены с местами — отдаём середину: совместное фото важнее
        # одного из нескольких мест, а места повторяются в клипе не раз.
        scenes[free if free is not None else mid].cast = ["together"]

    return _renumber(scenes)


def _line_starts(first_lines: list, *, scenes: int,
                 lines: int) -> list[int]:
    """Переводит номера первых строк от сценариста в индексы `lines`.

    Номера с единицы, по возрастанию. Брак (не число, вне песни, порядок
    нарушен) — режем поровну по СТРОКАМ: граница сцены и тогда встаёт на
    начало спетой строки, просто без смысловой разметки. Первая сцена
    всегда с первой строки — она забирает и вступление.

    Args:
        first_lines: `first_line` каждой сцены из ответа LLM.
        scenes: число сцен.
        lines: число спетых строк.

    Returns:
        Индексы первых строк сцен с нуля, строго по возрастанию.
    """
    try:
        got = [int(n) - 1 for n in first_lines]
    except (TypeError, ValueError):
        got = []
    if (len(got) == scenes and all(0 <= n < lines for n in got)
            and all(a < b for a, b in zip(got, got[1:]))):
        return [0] + got[1:]
    logger.warning("clip storyboard: номера строк сцен не годны ({}) — режу "
                   "поровну по строкам", first_lines)
    # Сцен не больше строк (вызывающий режет), поэтому границы различны.
    return [i * lines // scenes for i in range(scenes)]


def _numbered_lines(lines: list[dict]) -> str:
    """Спетые строки для сценариста: «5. [0:18] Папа Вова трактор чинит»."""
    return "\n".join(
        f"{i + 1}. [{int(ln['start']) // 60}:{int(ln['start']) % 60:02d}] "
        f"{ln['text']}" for i, ln in enumerate(lines))


_GENDER_WORD = {"m": "мужчина", "f": "женщина"}


def _cast_line(card: dict) -> str:
    """Собирает строку одного участника для промпта раскадровки.

    Формат — «"hero" — Максим, мужчина. Варит кофе по утрам, чинит всё в
    доме.» Имя, пол и привычки стоят рядом со слотом намеренно: общим
    списком в стороне от имён они снова раздались бы наугад
    (прод-ревью 2026-09-14).

    Пустые поля просто не пишутся: карточка без имени — законный случай,
    и роль тогда остаётся безличной, как было до этой правки.

    Args:
        card: участник — `role`, `name`, `gender`, `habits`, `kinship`.

    Returns:
        Строка вида `"guest:0" — Аня, женщина. Поёт на кухне.`
    """
    role = str(card.get("role") or "")
    name = str(card.get("name") or "").strip()
    who = [name] if name else []
    word = _GENDER_WORD.get(str(card.get("gender") or ""))
    if word:
        who.append(word)
    # Привычки — у героя, родство — у гостя: полей `habits` в карточке
    # гостя нет вовсе, зато «брат», «подруга» тоже говорят раскадровщику,
    # кого и как показывать.
    about = str(card.get("habits") or card.get("kinship") or "").strip()

    head = f'"{role}" — ' + (", ".join(who) if who else _role_word(role))
    if about:
        head += f". {about[0].upper() + about[1:]}"
    return head + ("." if not head.endswith(".") else "")


def _role_word(role: str) -> str:
    """Безличное обозначение роли — для карточки без имени (как было раньше)."""
    if role == "hero":
        return "главный герой"
    if role.startswith("guest:"):
        return f"гость №{int(role.split(':')[1]) + 1}"
    return role


def _build_prompt(lyrics: str, *, event: str, title: str,
                  cast: list[dict] | None = None, guests: int | None = None,
                  has_together: bool = False, scenes: int = 0,
                  has_hero: bool = True, places: int = 0,
                  mood: str = "", lines: list[dict] | None = None) -> str:
    """Собирает промпт раскадровки для LLM.

    Состав приходит списком карточек, а не числом гостей. Прод-ревью
    2026-09-14 (демо-клип, Аня и Максим): в раскадровку не доезжало ни
    одного поля участника — только ЧИСЛО, — и раскадровщик раздавал
    действия наугад. Под титром «Он — тихой силой» кофе варила Аня,
    хотя кофе по утрам варит Максим. Модель не ошиблась: ей не сказали,
    кто из них кто.

    Имя, пол и привычки стоят В ОДНОЙ СТРОКЕ со слотом роли. Общим
    списком в стороне от имён они дали бы тот же дефект: раздачу наугад.

    ⚠ ИНВАРИАНТ: порядок ролей в `cast` менять НЕЛЬЗЯ. `build_scene_prompt`
    нумерует слот `@ImageN` по позиции роли, а `render_scenes` строит
    `refs` тем же проходом (`tests/test_clip_image_refs.py`).

    Args:
        lyrics: текст песни.
        event: повод (день рождения, юбилей).
        cast: участники по порядку слотов — `role` («hero», «guest:N»),
            `name`, `gender` («m»/«f»/None), `habits` (привычки героя) и
            `kinship` (кем гость приходится герою). Пустые поля
            пропускаются: роль остаётся безличной, как было раньше.
        guests: ЧИСЛО гостей — прежний вход, когда карточек нет. Состав
            тогда строится безличными слотами, как до правки 2026-09-14.
        has_together: есть ли совместное фото.
        scenes: сколько сцен просить.
        has_hero: есть ли фото героя (False — песня без героев).
        places: число фото мест.
        mood: настроение песни; пусто — блок не добавляется.
        lines: спетые строки с таймкодами Suno. Есть — сценарист делит
            песню на смысловые куски по номерам строк (`first_line`), и
            сцена длится столько, сколько поётся её кусок. None — прежние
            равные сцены по CLIP_SCENE_SEC.

    Returns:
        Готовый user-промпт.
    """
    if cast is None:
        cast = ([{"role": "hero"}] if has_hero else []) + [
            {"role": f"guest:{i}"} for i in range(guests or 0)]
    guests = sum(1 for c in cast if str(c.get("role", "")).startswith("guest:"))
    cast_lines = [_cast_line(c) for c in cast]
    if has_together:
        cast_lines.append('"together" — готовое совместное фото участников: '
                          'оно идёт в кадр ЦЕЛИКОМ, поэтому сцена с ним '
                          'состоит ТОЛЬКО из него, без других участников; '
                          'таких сцен в клипе одна-две, не больше')
    for i in range(places):
        cast_lines.append(
            f'"place:{i}" — МЕСТО №{i + 1} (вид, стоянка, дорога) — там нет '
            f'людей; сцена может состоять из одного места, а может быть '
            f'человеком НА ФОНЕ этого места')

    # Клип без людей — законный режим («Что у тебя на душе»): песня о
    # настроении, городе или природе героев не имеет вовсе. Слово
    # «поздравление» там всё ломает: модель начинает сочинять праздник,
    # которого в песне нет.
    role = ("режиссёр клипа-поздравления" if has_hero
            else "режиссёр музыкального клипа")
    arc = (" поздравления: от подготовки к кульминации и тёплому финалу"
           if has_hero else ": от завязки к кульминации и финалу")
    hero_rule = ("- герой обязан быть минимум в половине сцен;\n" if has_hero
                 else "- в клипе нет людей-героев: веди его местами, природой "
                      "и предметами из текста песни;\n")
    place_rule = ("- место можно снять и без людей, и как фон для человека — "
                  "выбирай по смыслу строки;\n" if places else "")
    # Картинка не должна спорить с музыкой: весёлая песня с меланхоличным
    # клипом — тот же дефект настроения, только визуальный.
    # Прод-ревью 2026-09-14 (клип Руслана): третьей сценой шла пустая дорога
    # без единого человека. Клип — про людей на фото; кадр без них зритель
    # читает как заставку, а не как сцену песни.
    empty_rule = ("- в каждой сцене обязан быть человек: пустых кадров с "
                  "одним пейзажем, дорогой или предметами быть не должно;\n"
                  if has_hero else "")
    # Прод-ревью 2026-09-14 (демо-клип): несколько сцен оказались
    # «говорящими головами» — лицо крупным планом, человек улыбается в
    # камеру и не делает ничего. Правило «в сцене обязан быть человек»
    # такой кадр пропускает: человек-то есть. Требуем именно ДЕЙСТВИЕ, и
    # называем источник — привычки участника из состава.
    # Примеры действий намеренно НЕ из привычек этой анкеты: конкретные
    # «варит кофе, фотографирует» модель охотно копирует дословно, и
    # чужое действие переехало бы в клип, где его никто не называл.
    action_rule = ("- в каждой сцене конкретный человек делает конкретное "
                   "ДЕЙСТВИЕ, занят делом руками. Портрет в камеру, "
                   "«улыбается», «смотрит в кадр» и прочие говорящие головы "
                   "— брак. Действие бери из привычек участника, "
                   "перечисленных в составе, и следи, чтобы оно досталось "
                   "ТОМУ, чья это привычка;\n" if has_hero else "")
    mood_rule = (f"- Настроение песни — {mood.strip()}: этим настроением "
                 f"задаётся свет, темп действия и выражения лиц в кадре;\n"
                 if mood.strip() else "")
    cast_block = "\n".join(cast_lines)
    if lines:
        # Прод-ревью 06.10 (клип родителям): при равных сценах «мама Тоня
        # несёт пирог» шла, пока пели уже про папу Вову. Сценарист делит
        # песню по СМЫСЛУ и называет номер первой строки куска, а секунды
        # считает код по таймкодам: арифметику модели не доверяем.
        song = (f"Песня «{title}» — спетые строки по порядку, в скобках "
                f"время начала строки:\n\n{_numbered_lines(lines)}\n\n")
        split = (
            f"Раздели песню на СМЫСЛОВЫЕ сцены — обычно около {scenes}, но "
            f"решает смысл, от {cfg.CLIP_SCENES_MIN} до "
            f"{cfg.CLIP_SCENES_HARD_MAX}. Одна сцена — одна законченная "
            f"мысль песни: один человек, одно событие, один образ. Пока "
            f"поётся про одного человека — идёт сцена про него; началась "
            f"строка про другого — началась новая сцена. Сцена идёт ровно "
            f"столько, сколько поются её строки, поэтому длина сцен разная. "
            f"Сюжет складывается в связную историю{arc}.\n\n"
            f"Сцены идут ПО ПОРЯДКУ строк и покрывают всю песню без "
            f"пропусков. В поле first_line верни номер ПЕРВОЙ строки сцены: "
            f"у первой сцены это 1 (она забирает и вступление), дальше "
            f"номера строго растут. Сцена короче 4 секунд пения — не "
            f"отдельная сцена, объедини её с соседней. В lyric_ru верни "
            f"первую строку сцены, а в prompt_ru — то, что в её строках "
            f"происходит. Если в строках рыбалка — в кадре рыбалка; если "
            f"застолье — застолье. Придумывать своё вместо того, о чём "
            f"поётся, запрещено.\n\n")
        answer = (f'Ответь ТОЛЬКО JSON: {{"scenes": [{{"first_line": 1, '
                  f'"beat": "...", "lyric_ru": "первая строка сцены", '
                  f'"prompt_ru": "...", "cast": ["hero"]}}]}}')
    else:
        song = f"Песня «{title}»:\n\n{lyrics}\n\n"
        split = (
            f"Разложи песню на {scenes} СМЫСЛОВЫХ сцен по "
            f"{cfg.CLIP_SCENE_SEC} секунд — это "
            f"драматургия события, а не иллюстрация каждой строки. Сцены "
            f"должны складываться в связный сюжет{arc}.\n\n"
            f"Раздели текст песни на {scenes} последовательных кусков ПО "
            f"ПОРЯДКУ и сними каждый кусок отдельной сценой: сцена №1 — про "
            f"начало песни, последняя — про её конец. В поле lyric_ru верни "
            f"ту строку песни, которую эта сцена показывает, а в prompt_ru — "
            f"то, что в этой строке происходит. Если в строке рыбалка — в "
            f"кадре рыбалка; если застолье — застолье. Придумывать своё "
            f"вместо того, о чём поётся, запрещено.\n\n")
        answer = (f'Ответь ТОЛЬКО JSON: {{"scenes": [{{"beat": "...", '
                  f'"lyric_ru": "строка песни, которую показывает сцена", '
                  f'"prompt_ru": "...", "cast": ["hero"]}}]}}')
    return (
        f"Ты — {role}. Повод: {event}. "
        f"{song}"
        f"{split}"
        f"Снимай кинематографично: продуманный свет, глубина кадра, "
        f"осмысленная крупность плана, живое действие в кадре.\n\n"
        f"Участники (гостей — {guests}):\n{cast_block}\n\n"
        f"Правила:\n"
        f"- в кадре не больше {MAX_CAST_PER_SCENE} человек, и это жёсткое "
        f"правило: при трёх и более лицах модель смешивает их между собой и "
        f"дорисовывает посторонних;\n"
        f"- общего плана с толпой быть не должно вовсе: снимай средним и "
        f"крупным планом, лица должны быть хорошо видны;\n"
        f"{hero_rule}"
        f"{place_rule}"
        f"{mood_rule}"
        f"- сцены НЕ должны повторять друг друга: разные места, время суток "
        f"и действия, иначе клип выглядит одним кадром на всю песню;\n"
        f"{empty_rule}"
        f"{action_rule}"
        f"- prompt_ru — описание того, что ВИДНО в кадре (люди, действие, "
        f"свет, обстановка), без строк песни и без текста на экране;\n"
        f"- ссылайся только на перечисленных участников.\n\n"
        f"{answer}"
    )


async def build_clip_storyboard(lyrics: str, *, event: str, title: str,
                                guests: int, has_together: bool,
                                router, scenes: int | None = None,
                                has_hero: bool = True, places: int = 0,
                                mood: str = "",
                                cast: list[dict] | None = None,
                                lines: list[dict] | None = None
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
        has_hero: есть ли фото героя (False — песня без героев, режиссура
            ведётся местами и образами текста, а не поздравлением).
        places: число фото мест.
        mood: настроение песни — чтобы картинка не спорила с музыкой;
            пусто — блок не добавляется, поведение прежнее.
        cast: карточки участников по порядку слотов (`cast_from_draft`) —
            имя, пол, привычки. None — состав строится из одного числа
            `guests`, как до правки 2026-09-14: безличные слоты, действия
            раздаются наугад. Оставлено ради вызовов без черновика.
        lines: спетые строки с таймкодами (`timings_to_lines`). Есть —
            сцены режутся по смыслу и длятся столько, сколько поются
            (`time_scenes`); None — прежние равные сцены.

    Returns:
        Сцены с проверенным составом участников; при `lines` — с
        заполненным `duration`.
    """
    want = scenes or (cfg.CLIP_SCENES_MIN + cfg.CLIP_SCENES_MAX) // 2
    prompt = _build_prompt(lyrics, event=event, title=title, cast=cast,
                           guests=guests, has_together=has_together,
                           scenes=want, has_hero=has_hero, places=places,
                           mood=mood, lines=lines)
    try:
        raw = await router.acomplete(
            prompt=prompt,
            system_prompt=("Ты — режиссёр коротких клипов-поздравлений."
                           if has_hero else
                           "Ты — режиссёр коротких музыкальных клипов."),
            task_type="content", max_tokens=2000)
    except Exception as exc:
        # Любой сбой роутера, не только сетевой: раскадровка — не тот шаг,
        # ради которого стоит терять оплаченную песню.
        logger.warning("clip storyboard: LLM недоступен ({}), беру фолбэк", exc)
        raw = ""

    first_lines: list = []
    # По смыслу сцен может выйти больше, чем просили под равную нарезку:
    # потолок тогда — сколько вообще допустимо, деньги считаются секундами.
    parsed = _parse(raw or "", guests=guests, has_together=has_together,
                    want=cfg.CLIP_SCENES_HARD_MAX if lines else want,
                    has_hero=has_hero, places=places, first_lines=first_lines)
    if parsed:
        logger.info("clip storyboard: {} сцен от LLM", len(parsed))
        board = parsed
    else:
        board = fallback_storyboard(guests=guests, has_together=has_together,
                                    has_hero=has_hero, places=places,
                                    scenes=want)
        first_lines = []
    if not lines:
        return board
    # Строк меньше, чем сцен, — лишние сцены нечем озвучить.
    board = board[:len(lines)]
    starts = _line_starts(first_lines, scenes=len(board), lines=len(lines))
    board = time_scenes(board, starts, lines)
    logger.info("clip storyboard: по пению {} сцен, длины {}", len(board),
                [s.duration for s in board])
    return board
