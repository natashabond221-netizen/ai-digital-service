"""Детерминированный валидатор блока поздравлений.

Та же логика, что у конкурсов: LLM решает, ЧТО написать, backend
проверяет, годится ли это для зала. Ошибки — списком строк для переспроса.

Ловится то, что модель нарушает сама: штампы-тосты, отсутствие прямой
передачи слова, разошедшийся хронометраж, перебор поздравлений и
подводка, в которой нет ни одного факта о человеке.
"""
from __future__ import annotations

from backend.agents.contest.schemas import Toast, ToastBlock
from backend.agents.contest.validation import _norm

# Меньше трёх — не блок, а отдельные тосты. Больше двенадцати — вечер
# превращается в бесконечную череду поздравлений, и гости выходят курить.
MIN_TOASTS = 3
MAX_TOASTS = 12

# Тост длится минуту, предел с подводкой и передачей слова — пять.
MIN_MINUTES = 1
MAX_MINUTES = 6


def validate_toasts(block: ToastBlock, *, banned: list[str]) -> list[str]:
    """Проверяет блок поздравлений по правилам ремесла.

    Args:
        block: блок от LLM.
        banned: запрещённые штампы из конфига.

    Returns:
        Список человекочитаемых ошибок; пустой = блок годен.
    """
    errors: list[str] = []

    if not (block.event_summary or "").strip():
        errors.append("event_summary пуст: ведущий не увидит, как понят бриф")

    # Без явного закрытия официальной части зал ждёт вызова, и вечер не
    # переходит в свободную часть — типовая ошибка начинающих ведущих.
    if len((block.closing or "").strip()) < 30:
        errors.append(
            "closing пуст или слишком короткий: без явного закрытия блока "
            "зал ждёт вызова и вечер не переходит в свободную часть")

    count = len(block.toasts)
    if count < MIN_TOASTS:
        errors.append(f"нужно ≥{MIN_TOASTS} поздравлений, получено {count}")
    if count > MAX_TOASTS:
        errors.append(
            f"нужно ≤{MAX_TOASTS} поздравлений, получено {count}: вечер "
            "превратится в бесконечную череду тостов")

    for pos, toast in enumerate(block.toasts, start=1):
        errors.extend(_toast_errors(toast, pos, banned))

    if block.toasts:
        stated = sum(t.minutes for t in block.toasts)
        if block.total_minutes != stated:
            errors.append(
                f"total_minutes={block.total_minutes}, а сумма по "
                f"поздравлениям {stated}")

        speakers = [_norm(t.speaker) for t in block.toasts]
        dupes = {s for s in speakers if s and speakers.count(s) > 1}
        if dupes:
            errors.append(
                f"один и тот же человек говорит дважды: {', '.join(sorted(dupes))}")

    return errors


def _toast_errors(toast: Toast, pos: int, banned: list[str]) -> list[str]:
    """Проверяет одно поздравление.

    Args:
        toast: поздравление.
        pos: ожидаемая позиция (с 1).
        banned: запрещённые штампы.

    Returns:
        Ошибки по этому поздравлению.
    """
    errors: list[str] = []
    label = f"поздравление {pos} ({toast.speaker or 'без имени'})"

    if toast.position != pos:
        errors.append(
            f"{label}: position={toast.position}, а по порядку должен быть {pos}")

    if not MIN_MINUTES <= toast.minutes <= MAX_MINUTES:
        errors.append(
            f"{label}: {toast.minutes} мин вне рамок "
            f"{MIN_MINUTES}–{MAX_MINUTES}")

    # Подводка — то, ради чего ведущий и пришёл: её произносят вслух.
    if len((toast.announce or "").strip()) < 50:
        errors.append(
            f"{label}: подводка короче 50 симв. — это пометка, а не речь "
            "ведущего")

    # Размытый финал оставляет гостя в неуверенности: говорить ему или нет.
    if not (toast.handover or "").strip():
        errors.append(
            f"{label}: нет прямой передачи слова — гость не поймёт, что "
            "его очередь")

    for field, human in (("speaker", "кто говорит"), ("moment", "момент вечера"),
                         ("theme", "о чём сказать")):
        if not (getattr(toast, field) or "").strip():
            errors.append(f"{label}: поле «{human}» пусто")

    # Тот же критерий, что у конкурсов: подводка без факта о человеке
    # подойдёт любому празднику.
    if len((toast.personal_hook or "").strip()) < 15:
        errors.append(
            f"{label}: personal_hook пуст или общий — подводка подойдёт "
            "кому угодно, это шаблон")

    haystack = _norm(" ".join([toast.announce, toast.handover, toast.theme]))
    for phrase in banned:
        needle = _norm(phrase)
        if needle and needle in haystack:
            errors.append(
                f"{label}: запрещённый штамп «{phrase}» — по нему видно, "
                "что ведущий не готовился")

    return errors
