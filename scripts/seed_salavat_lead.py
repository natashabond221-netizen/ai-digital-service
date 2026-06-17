"""Разовый seed тёплого лида Салавата (ИНН 5957013158) в прод-БД.

Контекст: Салават — знакомый, тёплый контакт (продаёт торговое оборудование,
ведёт клиентов в Контуре). Стандартный Hunter UI работает только через
поиск по ОКВЭД+регион (холодный массовый поиск), завести конкретный ИНН
им нельзя. Для тёплого лида заводим напрямую с известными данными.

Idempotent: повторный запуск НЕ создаёт дубль и НЕ перетирает стадию,
если лид уже продвинулся. Только дозаполняет пустые контакты.

Стадия QUALIFIED: контакт известен, ниша подтверждена роутером
(_classify → Авто-Помощник). Это позволяет сразу генерить pitch через
scripts.dry_run_pitch, минуя Hunter/Researcher (они для холодного поиска).

enrichment кладём непустым (site_reality по rs-soft.ru) — иначе
dry_run_pitch.py:98 скипнет лид как «нет enrichment».

Запуск (внутри docker-контейнера backend на VPS):
    docker compose -f docker-compose.prod.yml exec -T backend \
        python -m scripts.seed_salavat_lead
"""
from __future__ import annotations

from loguru import logger

from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal

INN = "5957013158"
NAME = "РС-Софт"  # рабочее имя; если в ЕГРЮЛ иное — поправить здесь
OKVED_MAIN = "95.11"  # ремонт компьютеров — один из 7 ОКВЭДов, все → Авто-Помощник
EMAIL = "rs-soft@yandex.ru"
REGION_NAME = "Пермский край"  # ИНН 59... = Пермский край

# Минимальный непустой enrichment: фиксируем то, что знаем о лиде живьём.
# Это НЕ выдача DaData/Researcher — это наше знание из встречи. Pain-Mapper
# использует enrichment мягко (.get(...) or {}), пустые поля его не ломают.
ENRICHMENT = {
    "seed_source": "manual_warm_contact",
    "seed_note": (
        "Тёплый контакт. Продаёт торговое оборудование (терминалы, кассы), "
        "ведёт клиентов в Контуре, продление договоров. Боль: 2 менеджера на "
        "звонках по продлению, собственник не видит содержание разговоров."
    ),
    "http_probe": {"site_alive": True},  # сайт есть; не гоняем реальную пробу
}


def main() -> None:
    db = SessionLocal()
    try:
        lead = db.query(Lead).filter(Lead.inn == INN).first()

        if lead is not None:
            logger.info("Лид {} уже существует (stage={}) — не дублирую.", INN, lead.stage)
            # Дозаполняем только пустые контакты, стадию НЕ трогаем.
            changed = False
            if not lead.email:
                lead.email = EMAIL
                changed = True
            if not lead.enrichment:
                lead.enrichment = ENRICHMENT
                changed = True
            if changed:
                db.commit()
                logger.info("Дозаполнил пустые поля лида {}.", INN)
            return

        lead = Lead(
            inn=INN,
            name=NAME,
            okved_main=OKVED_MAIN,
            email=EMAIL,
            region_name=REGION_NAME,
            stage=LeadStage.QUALIFIED,
            source="manual",
            features={},
            enrichment=ENRICHMENT,
        )
        db.add(lead)
        db.commit()
        logger.info(
            "Создан тёплый лид {} ({}), stage=QUALIFIED, ниша → Авто-Помощник.",
            NAME, INN,
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
