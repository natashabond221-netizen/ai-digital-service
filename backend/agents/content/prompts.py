"""Промпт генерации текста Instagram-поста по (рубрика, ниша).

Тон — живой коллега-предприниматель, без рекламных штампов (паттерн
pain_mapper v9.7). Боль ниши берётся напрямую из NICHE_PAIN_HINT
pain_mapper через явный маппинг ниша → ключ-пакет (П4).
"""
from __future__ import annotations

from backend.agents.pain_mapper.prompts import NICHE_PAIN_HINT

SYSTEM_PROMPT = (
    "Ты ведёшь Instagram-аккаунт AI Digital Service — мы собираем команды "
    "AI-агентов для малого бизнеса. Пиши как живой коллега-предприниматель, "
    "а не реклама. Никаких штампов «революция ИИ», «под ключ», «инновации». "
    "Конкретика, цифры, человеческий голос. Один пост = один смысл."
)

RUBRIC_BRIEF: dict[str, str] = {
    "agent_in_action": "реальный пример работы агента в нише (диалог/лог)",
    "before_after": "сравнение: процесс руками vs агентом (время, ошибки, деньги)",
    "how_it_works": "простое объяснение, как устроена команда агентов, без хайпа",
    "meta_case": "этот контент сделал наш агент — показываем, как",
    "niche_pain": "одна конкретная боль владельца бизнеса и как агент её снимает",
}

# П4: маппинг ниша (ключ конфига) → ключ NICHE_PAIN_HINT (название пакета).
# Ключи pain_mapper проверены в файле напрямую; для каждой ниши взят
# ближайший по смыслу пакет с точным совпадением ключа.
NICHE_TO_PAIN_KEY: dict[str, str] = {
    "sto":         "Авто-Сервис",    # СТО/автосервис
    "wholesale":   "Авто-Сейлз",    # опт/снабжение
    "furniture":   "Авто-Пилорама", # производство (мебель = производство)
    "legal":       "Авто-Юрист",    # юридические услуги
    "seller":      "Авто-Селлер",   # маркетплейс-селлеры (WB/Ozon)
    "accountant":  "Авто-Бухгалтер",# бухгалтерия/налоги
}

# Человекочитаемые названия ниш для промпта.
_NICHE_DESC: dict[str, str] = {
    "sto":         "автосервис/СТО",
    "wholesale":   "оптовая торговля",
    "furniture":   "мебельное производство",
    "legal":       "юридические услуги",
    "seller":      "селлеры на WB/Ozon",
    "accountant":  "бухгалтерские услуги",
}


def build_post_prompt(rubric: str, niche: str) -> str:
    """Собирает user-промпт для генерации текста Instagram-поста.

    Использует NICHE_PAIN_HINT из pain_mapper через NICHE_TO_PAIN_KEY.
    Неизвестные рубрики и ниши обрабатываются через .get() с fallback —
    KeyError не бросается.

    Args:
        rubric: ключ из RUBRIC_BRIEF (например, ``"niche_pain"``).
        niche: ключ из NICHE_TO_PAIN_KEY (например, ``"sto"``).

    Returns:
        Готовый user-промпт для llm_router.acomplete.
    """
    brief = RUBRIC_BRIEF.get(rubric, "пост о пользе AI-агентов для бизнеса")
    niche_human = _NICHE_DESC.get(niche, niche)
    pain_key = NICHE_TO_PAIN_KEY.get(niche)
    pain_hint = NICHE_PAIN_HINT.get(pain_key, "") if pain_key else ""
    pain_block = (
        f"\nТипичная боль ниши (опирайся на неё): {pain_hint}"
        if pain_hint
        else ""
    )
    return (
        f"Напиши текст поста для Instagram.\n"
        f"Рубрика: {brief}.\n"
        f"Ниша: {niche_human} ({niche}).{pain_block}\n"
        f"Длина — до 600 знаков. В конце добавь строку "
        f"«⚙️ собрано AI-агентом AI Digital Service». Без хэштегов-простыней "
        f"(максимум 3 по теме)."
    )
