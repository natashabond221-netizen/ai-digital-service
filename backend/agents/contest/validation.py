"""Детерминированный валидатор блока конкурсов (паттерн script_validation).

LLM решает, ЧТО придумать; backend проверяет, годится ли это для зала.
Ошибки — списком строк для переспроса модели, а не исключением: один
слабый конкурс из шести не повод выбрасывать весь блок, его переписывают
адресно.

Здесь ловится ровно то, что модель нарушает сама, без подсказки:
шаблонность (конкурс «про кого угодно»), рассыпанный хронометраж и
«баяны» — конкурсы, которые профессиональные ведущие считают позором.
Проверка структурная и по словарю, смысл конкурса машина не оценивает.
"""
from __future__ import annotations

import re

from backend.agents.contest.schemas import ContestProgram, ProgramSlot

# Минимум и максимум конкурсов в блоке. Меньше трёх — не программа, а
# горсть идей: ведущему нужна последовательность вечера. Больше восьми
# гости не выдерживают физически, конкурсы начинают мешать застолью.
MIN_SLOTS = 3
MAX_SLOTS = 8

# Потолок на конкурс. Дольше 15 минут активность рассыпается: гости,
# которые не участвуют, теряют интерес и возвращаются к разговорам за
# столом — вернуть их внимание потом стоит дороже, чем сам конкурс.
MAX_SLOT_MINUTES = 15
MIN_SLOT_MINUTES = 2

# Роли в драматургии вечера. Свободной строкой модель писала что попало
# («весёлый», «интерактив»), и по такому полю нельзя проверить порядок.
KINDS = {"разогрев", "застольный", "активный", "финал"}


def _norm(text: str) -> str:
    """Готовит текст к сверке по словарю: регистр, ё, пробелы.

    Args:
        text: исходная строка.

    Returns:
        Строка в нижнем регистре, «ё»→«е», лишние пробелы убраны.
    """
    return re.sub(r"\s+", " ", (text or "").lower().replace("ё", "е")).strip()


def validate_program(program: ContestProgram, *, banned: list[str]) -> list[str]:
    """Проверяет блок конкурсов по правилам ремесла ведущего.

    Args:
        program: блок от LLM.
        banned: запрещённые приёмы-«баяны» из конфига (подстроки, уже
            нормализованные вызывающим кодом или сырые — сверка идёт по
            нормализованному виду).

    Returns:
        Список человекочитаемых ошибок; пустой = блок годен.
    """
    errors: list[str] = []

    if not (program.event_summary or "").strip():
        errors.append("event_summary пуст: ведущий не увидит, как понят бриф")

    count = len(program.slots)
    if count < MIN_SLOTS:
        errors.append(f"нужно ≥{MIN_SLOTS} конкурсов, получено {count}")
    if count > MAX_SLOTS:
        errors.append(
            f"нужно ≤{MAX_SLOTS} конкурсов, получено {count}: гости не "
            "выдержат столько активностей за вечер")

    for pos, slot in enumerate(program.slots, start=1):
        errors.extend(_slot_errors(slot, pos, banned))

    errors.extend(_program_errors(program))
    return errors


def _slot_errors(slot: ProgramSlot, pos: int, banned: list[str]) -> list[str]:
    """Проверяет один слот программы.

    Args:
        slot: слот блока.
        pos: ожидаемая позиция (с 1).
        banned: запрещённые приёмы.

    Returns:
        Ошибки по этому слоту.
    """
    errors: list[str] = []
    c = slot.contest
    label = f"конкурс {pos} ({c.title or 'без названия'})"

    if slot.position != pos:
        errors.append(
            f"{label}: position={slot.position}, а по порядку должен быть {pos}")

    if slot.kind not in KINDS:
        errors.append(
            f"{label}: kind={slot.kind!r} — допустимо только "
            f"{', '.join(sorted(KINDS))}")

    if not MIN_SLOT_MINUTES <= slot.minutes <= MAX_SLOT_MINUTES:
        errors.append(
            f"{label}: {slot.minutes} мин вне рамок "
            f"{MIN_SLOT_MINUTES}–{MAX_SLOT_MINUTES}")

    # Подводка — то, ради чего ведущий и пришёл: её произносят вслух.
    # Модель норовит вернуть пересказ правил («ведущий объявляет конкурс»),
    # а не живую речь, поэтому проверяется длина.
    if len((c.announce or "").strip()) < 40:
        errors.append(
            f"{label}: подводка короче 40 симв. — это пометка, а не речь "
            "ведущего")

    for field, human in (("idea", "идея"), ("who_plays", "кто участвует"),
                         ("rules", "правила"), ("judging", "кто судит"),
                         ("finish", "чем закончить")):
        if not (getattr(c, field) or "").strip():
            errors.append(f"{label}: поле «{human}» пусто")

    # Главная проверка на шаблон. Хук — единственное поле, которое нельзя
    # написать, не прочитав бриф: в нём факт про этих людей.
    if len((c.personal_hook or "").strip()) < 15:
        errors.append(
            f"{label}: personal_hook пуст или общий — конкурс подойдёт "
            "кому угодно, это и есть шаблон")

    haystack = _norm(" ".join([
        c.title, c.idea, c.who_plays, c.announce, c.rules, c.finish,
        " ".join(c.props),
    ]))
    for phrase in banned:
        needle = _norm(phrase)
        if needle and needle in haystack:
            errors.append(
                f"{label}: запрещённый приём «{phrase}» — такие конкурсы "
                "профессиональные ведущие считают позором")

    return errors


def _program_errors(program: ContestProgram) -> list[str]:
    """Проверяет программу целиком: хронометраж и драматургию.

    Args:
        program: блок от LLM.

    Returns:
        Ошибки уровня программы.
    """
    errors: list[str] = []
    if not program.slots:
        return errors

    stated = sum(s.minutes for s in program.slots)
    if program.total_minutes != stated:
        errors.append(
            f"total_minutes={program.total_minutes}, а сумма по конкурсам "
            f"{stated}")

    kinds = [s.kind for s in program.slots]
    # Порядок вечера, а не набор: гости в начале трезвые и стесняются —
    # начинать с активности, где надо выйти в центр зала, значит получить
    # пустой круг и неловкую тишину.
    if kinds and kinds[0] == "активный":
        errors.append(
            "первым идёт активный конкурс: гости ещё не разогрелись, "
            "выходить в центр никто не захочет — начните с застольного "
            "или разогрева")
    if "финал" in kinds and kinds[-1] != "финал":
        errors.append("конкурс с kind=финал стоит не последним")

    titles = [_norm(s.contest.title) for s in program.slots]
    dupes = {t for t in titles if t and titles.count(t) > 1}
    if dupes:
        errors.append(f"повторяются названия конкурсов: {', '.join(sorted(dupes))}")

    return errors
