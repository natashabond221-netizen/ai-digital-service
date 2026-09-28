"""Промпт агента-конкурсника: бриф вечера → блок программы в JSON.

Чистые функции, как в song_prompts: собирают текст инструкции и ничего не
вызывают. Правила ремесла приходят из YAML-конфига, поэтому промпт умнеет
правкой конфига, а не кода.

Просим JSON, но НЕ полагаемся на `response_format`: на проде цепочка идёт
через ProxyAPI на нативном эндпоинте Anthropic, где структурный вывод не
поддерживается (см. llm_router._call_anthropic_native). Поэтому формат
описан словами и проверяется разбором.
"""
from __future__ import annotations

from backend.agents.contest.config import ContestConfig

SYSTEM = (
    "Ты — опытный ведущий торжеств с двадцатилетней практикой: свадьбы, "
    "юбилеи, корпоративы. Ты придумываешь конкурсы под конкретный вечер и "
    "конкретных людей, а не пересказываешь подборки из интернета. Ты "
    "отвечаешь только валидным JSON без пояснений до и после."
)

# Ровно та структура, что разбирает parse_program. Описана словами, потому
# что response_format на проде недоступен.
_JSON_SHAPE = """{
  "event_summary": "как ты понял событие, одна фраза",
  "total_minutes": 0,
  "warnings": ["что ведущему проверить самому"],
  "slots": [
    {
      "position": 1,
      "moment": "момент вечера словами: «после первого тоста», «после горячего»",
      "minutes": 7,
      "kind": "застольный",
      "contest": {
        "title": "название конкурса",
        "idea": "что происходит, 2-3 фразы",
        "who_plays": "кто участвует и сколько человек",
        "props": ["реквизит", "пусто — если не нужен"],
        "announce": "ГОТОВАЯ речь ведущего, которой он объявляет конкурс — её прочтут с листа вслух",
        "rules": "правила так, как их объявляют гостям",
        "judging": "кто и как определяет победителя",
        "finish": "чем закончить: награда и переход дальше",
        "personal_hook": "какой факт из брифа делает конкурс про ЭТИХ людей"
      }
    }
  ]
}"""


def build_brief_block(brief: dict) -> str:
    """Собирает человекочитаемое описание вечера из брифа.

    Args:
        brief: {event, event_label, guests_count, venue, venue_label,
            hours, ages, heroes, facts, taboo, style}.

    Returns:
        Текстовый блок с данными вечера.
    """
    lines: list[str] = []
    if brief.get("event_label") or brief.get("event"):
        lines.append(f"Повод: {brief.get('event_label') or brief['event']}")
    if brief.get("heroes"):
        lines.append(f"Герои вечера: {brief['heroes']}")
    if brief.get("guests_count"):
        lines.append(f"Гостей: {brief['guests_count']}")
    if brief.get("ages"):
        lines.append(f"Возраст гостей: {brief['ages']}")
    if brief.get("venue_label") or brief.get("venue"):
        lines.append(f"Площадка: {brief.get('venue_label') or brief['venue']}")
    if brief.get("hours"):
        lines.append(f"Длительность вечера: {brief['hours']} ч")
    if brief.get("style"):
        lines.append(f"Стиль/настроение: {brief['style']}")

    facts = [f.strip() for f in (brief.get("facts") or []) if f and f.strip()]
    if facts:
        lines.append(
            "ФАКТЫ О ГЕРОЯХ И ГОСТЯХ — на них обязаны опираться конкурсы "
            "(используй каждый хотя бы раз, не выдумывай вместо них своё):")
        lines.extend(f"- {f}" for f in facts)

    guests = [g for g in (brief.get("guests") or [])
              if (g.get("name") or "").strip()]
    if guests:
        lines.append(
            "ГОСТИ ПОИМЁННО — этих людей можно звать в конкурс лично, "
            "по имени, а не «доброволец от стола». Задействуй хотя бы "
            "половину из них:")
        for g in guests:
            кусочки = [g["name"]]
            if g.get("role"):
                кусочки.append(f"({g['role']})")
            if g.get("about"):
                кусочки.append(f"— {g['about']}")
            lines.append("- " + " ".join(кусочки))

    if brief.get("taboo"):
        lines.append(
            f"ЗАПРЕЩЕНО ЗАКАЗЧИКОМ (не трогай ни намёком): {brief['taboo']}")
    return "\n".join(lines)


def build_craft_block(cfg: ContestConfig, brief: dict) -> str:
    """Собирает блок правил ремесла: общие + по поводу + по площадке.

    Args:
        cfg: конфиг со знанием о ремесле.
        brief: бриф вечера (нужны event и venue, чтобы выбрать правила).

    Returns:
        Текстовый блок правил.
    """
    parts = ["ПРАВИЛА РЕМЕСЛА (нарушение — брак):"]
    parts.extend(f"- {r}" for r in cfg.craft.rules)

    event_rules = cfg.by_event.get(brief.get("event") or "", [])
    if event_rules:
        parts.append("\nПРАВИЛА ЭТОГО ПОВОДА:")
        parts.extend(f"- {r}" for r in event_rules)

    venue_rules = cfg.by_venue.get(brief.get("venue") or "", [])
    if venue_rules:
        parts.append("\nПРАВИЛА ЭТОЙ ПЛОЩАДКИ:")
        parts.extend(f"- {r}" for r in venue_rules)

    if cfg.craft.banned:
        parts.append(
            "\nЗАПРЕЩЁННЫЕ ПРИЁМЫ — не предлагай их ни под какими "
            "названиями, даже «в мягком варианте»:")
        parts.extend(f"- {b}" for b in cfg.craft.banned)
    if cfg.craft.banned_why:
        parts.append("\nПОЧЕМУ они запрещены (чтобы не обошёл синонимом):")
        parts.extend(f"- {w}" for w in cfg.craft.banned_why)
    return "\n".join(parts)


def build_program_prompt(brief: dict, cfg: ContestConfig, *,
                         count: int = 5) -> str:
    """Строит промпт: бриф + правила → блок программы в JSON.

    Args:
        brief: бриф вечера.
        cfg: конфиг знания о ремесле.
        count: сколько конкурсов просить.

    Returns:
        Готовый промпт для LLM.
    """
    return "\n\n".join([
        "Собери блок конкурсов на конкретный вечер.",
        build_brief_block(brief),
        build_craft_block(cfg, brief),
        (f"ЗАДАНИЕ: {count} конкурсов, выстроенных ПО ПОРЯДКУ ВЕЧЕРА. Это не "
         "список идей, а программа: каждый конкурс стоит в своём моменте и "
         "знает, сколько минут занимает. Первым — застольный или разогрев, "
         "последним — финал на объединение.\n"
         "Значения kind только такие: разогрев, застольный, активный, финал.\n"
         "total_minutes — сумма minutes всех конкурсов, посчитай её точно.\n"
         "В warnings положи то, что ведущему стоит проверить самому: "
         "реквизит, особенности гостей, риски площадки."),
        f"ФОРМАТ ОТВЕТА — только этот JSON, без markdown-обёртки:\n{_JSON_SHAPE}",
    ])


def build_retry_prompt(raw: str, errors: list[str]) -> str:
    """Строит промпт переспроса: тот же блок, но с перечнем брака.

    Переспрос адресный: модель получает свой прошлый ответ и список
    претензий, а не задание с нуля — иначе она теряет удачные конкурсы
    вместе с забракованными.

    Args:
        raw: прошлый ответ модели.
        errors: ошибки от валидатора.

    Returns:
        Промпт переспроса.
    """
    problems = "\n".join(f"- {e}" for e in errors)
    return "\n\n".join([
        "Твой прошлый ответ забракован. Вот он:",
        raw,
        f"ЧТО НЕ ТАК:\n{problems}",
        ("Исправь ТОЛЬКО перечисленное, остальные конкурсы оставь как были. "
         "Верни целиком тот же JSON с исправлениями, без пояснений."),
    ])
