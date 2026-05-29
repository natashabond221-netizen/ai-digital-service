"""Sborka promtpa dlya Site Reality Check.

Versiya zafiksirovana v SITE_REALITY_PROMPT_VERSION i propisyvaetsya v
SiteRealityResult.prompt_version (i v enrichment.site_reality.prompt_version).
Pri lyubom izmenenii formulirovok -- bump versii.
"""
from __future__ import annotations

from backend.agents.site_reality.niche_descriptions import NICHE_DESCRIPTIONS

SITE_REALITY_PROMPT_VERSION = "v1.0"


def build_prompt(*, name: str, inn: str, website: str, niche: str) -> str:
    """Sobrat' user-prompt dlya Perplexity Sonar.

    Args:
        name: nazvanie kompanii (iz DaData).
        inn: ИНН (10/12 simvolov).
        website: polnyy URL sayta s skhemoy.
        niche: identifikator niche-preseta (klyuch v NICHE_DESCRIPTIONS).

    Raises:
        KeyError: esli niche otsutstvuet v NICHE_DESCRIPTIONS.
    """
    niche_description = NICHE_DESCRIPTIONS[niche]
    return (
        "Ты бизнес-аналитик. Изучи сайт компании и ответь СТРОГО в формате JSON.\n\n"
        f"Компания: {name}\n"
        f"ИНН: {inn}\n"
        f"Сайт: {website}\n\n"
        "Наша целевая ниша для этой кампании:\n"
        f"{niche_description}\n\n"
        f"Открой сайт {website}. Прочитай главную страницу и раздел "
        "«О компании»/«Услуги».\n"
        "Изучи сайт на любом языке (даже если он на английском), но все "
        "ответы в JSON пиши строго на русском языке.\n\n"
        "Ответь на 5 вопросов:\n\n"
        "1. site_summary: 2-3 предложения о том, чем компания РЕАЛЬНО "
        "занимается (по сайту, не по реестру). На русском.\n\n"
        "2. network_type: одно из:\n"
        '   - "hq"          — головной офис или самостоятельная компания\n'
        '   - "branch"      — региональный филиал сети с HQ в другом городе\n'
        '   - "independent" — невозможно определить, либо одиночный офис малого бизнеса\n'
        '   Если "branch" — отдельно укажи branch_of_name: имя сети.\n\n'
        "3. is_matched: true/false — соответствует ли реальная деятельность "
        "компании нашей целевой нише, описанной выше? Сравнивай ПО СМЫСЛУ, "
        "не по кодам. Пример: если ниша «юристы», а на сайте «юр.услуги "
        "для бизнеса» — true, даже если в реестре ОКВЭД 70.22 «консалтинг».\n\n"
        "4. confidence: 0.0..1.0 — насколько ты уверен в is_matched.\n"
        "   <0.7 если сайт пустой, ботозащищён, не открылся, или активность не ясна.\n\n"
        "5. evidence: 1-3 коротких цитаты с сайта (≤80 символов каждая), "
        "на которых основан вывод. Пустой список если сайт не открылся.\n\n"
        "Ответ — РОВНО ОДИН JSON-объект, без markdown-блоков и комментариев.\n"
        "Пример формата (значения подставь свои — НЕ копируй буквально):\n"
        "{\n"
        '  "site_summary": "Компания N делает то-то и то-то.",\n'
        '  "network_type": "hq",\n'
        '  "branch_of_name": null,\n'
        '  "is_matched": true,\n'
        '  "confidence": 0.85,\n'
        '  "evidence": ["Цитата с сайта"]\n'
        "}\n"
    )
