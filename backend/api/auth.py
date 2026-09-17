"""Заявка «узнать о запуске» с лендинга Studio.

Настоящей регистрации в проекте пока нет: ни таблицы пользователей, ни
сессий, ни отправки писем. Лендинг при этом выкатывается — платёжная
система принимает анкету только с работающего сайта с описанием и
тарифами. Формы вели на несуществующий /auth/signup и отдавали 404, что
для проверяющего модератора выглядит сломанным сайтом.

Поэтому вместо регистрации — заявка: человек оставляет имя и почту,
строка ложится в `inbound_leads`, доступ Михаил открывает руками. Пароля
не спрашиваем: нечем его проверять, а обещать вход, которого нет, нечестно.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from loguru import logger
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.db.models import InboundLead

router = APIRouter(prefix="/auth", tags=["auth"])

# Помечаем источник: на старую витрину (мультиагентные системы) приходят
# совсем другие люди с другим разговором, и смешивать их в одном списке
# нельзя.
UTM_SOURCE = "landing_studio"

# Своя проверка вместо pydantic.EmailStr: тот требует пакет email-validator,
# которого в зависимостях нет, а ставить его ради одного поля незачем.
# Строгость здесь и не нужна — адрес всё равно проверяется тем, что человек
# отвечает на письмо.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RequestIn(BaseModel):
    """Заявка с лендинга: только имя и почта."""

    name: str
    email: str

    @field_validator("name")
    @classmethod
    def _не_пустое(cls, v: str) -> str:
        """Отбивает имя из одних пробелов (required в HTML их пропускает)."""
        v = v.strip()
        if not v:
            raise ValueError("имя обязательно")
        return v

    @field_validator("email")
    @classmethod
    def _похоже_на_почту(cls, v: str) -> str:
        """Приводит адрес к нижнему регистру и отбивает явный мусор."""
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("нужен адрес почты")
        return v


class RequestOut(BaseModel):
    status: str


@router.post("/request", response_model=RequestOut)
def request_access(body: RequestIn, db: Session = Depends(get_db)) -> RequestOut:
    """Принимает заявку на доступ и кладёт её в `inbound_leads`.

    Args:
        body: имя и почта из формы лендинга.
        db: сессия БД.

    Returns:
        RequestOut: всегда `ok` — человеку не за что извиняться, даже если
            он нажал кнопку второй раз.
    """
    email = body.email

    # Повторное нажатие не должно плодить строки: человек жмёт кнопку
    # дважды чаще, чем кажется, а список заявок читает живой человек.
    existing = db.scalars(
        select(InboundLead).where(func.lower(InboundLead.email) == email)
    ).first()
    if existing is not None:
        logger.info("Повторная заявка с лендинга: {}", email)
        return RequestOut(status="ok")

    db.add(
        InboundLead(
            email=email,
            name=body.name,
            # Ключ ИМЕННО utm_source: вкладка «Входящие холодные» читает
            # его (streamlit_app.py, source_badge). С ключом "source"
            # заявка молча показывалась как «🌐 Витрина», и отличить её
            # от лида со старого сайта было нельзя.
            utm={"utm_source": UTM_SOURCE},
        )
    )
    db.commit()
    logger.info("Заявка с лендинга: {}", email)
    return RequestOut(status="ok")
