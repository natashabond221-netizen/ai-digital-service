"""Russkoyazychnye opisaniya niche-presetov dlya promtpa Reality Check.

Klyuchi -- identifikatory presetov iz backend.agents.hunter.niche_presets.
Znacheniya peredayutsya v promtp Perplexity, chtoby model' ponyala, s chem
sravnivat' deyatel'nost' sayta. Opisanie -- semanticheskoe, ne ssylka
na ОКВЭД (sm. spec §1: my sravnivaem niche, ne kody).

Pri dobavlenii novogo presetа v Hunter -- ne zabud' dobavit' opisanie syuda.
Inache Reality Check budet padat' pri vyzove dlya etogo niche.
"""
from __future__ import annotations

NICHE_DESCRIPTIONS: dict[str, str] = {
    "auto_service": (
        "Авто-сервисы и СТО, обслуживающие легковые и грузовые автомобили: "
        "ремонт двигателя и ходовой, шиномонтаж, диагностика, кузовные работы. "
        "Признаки — приём заявок, запись клиентов, работа с гарантиями и страховыми."
    ),
    "furniture": (
        "Производители мебели на заказ или серийно: корпусная и мягкая мебель, "
        "кухни, шкафы. Признаки — цех, склад комплектующих, дизайнерский отдел, "
        "сроки изготовления от 2 недель."
    ),
    "legal": (
        "Юридические и консалтинговые компании, оказывающие правовые услуги "
        "бизнесу: договорное право, споры с ФНС, регистрация и сопровождение "
        "юр.лиц, представительство в судах."
    ),
    "wholesale": (
        "Оптовые поставщики и снабжающие организации: оптовая торговля "
        "непродовольственными товарами и материалами для юрлиц, входящие "
        "заявки и КП, работа со складом и логистикой."
    ),
    "manufacturing": (
        "Производственные компании: цеха, склады материалов, выпуск изделий "
        "по заказу или серийно (металлоизделия, машиностроение). Признаки — "
        "учёт остатков, планирование сроков, работа с подрядчиками."
    ),
    "marketplace_seller": (
        "Селлеры маркетплейсов (Wildberries, Ozon, Яндекс Маркет): "
        "розничная интернет-торговля через платформы. Признаки — "
        "управление карточками товаров, складские остатки, аналитика продаж, "
        "работа с возвратами и рейтингом магазина."
    ),
}
