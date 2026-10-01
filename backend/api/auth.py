"""Вход в Studio и заявка «узнать о запуске» с лендинга.

Регистрации с паролем здесь нет намеренно: вход в продукт платный,
аккаунт рождается из оплаты, а входят по одноразовой ссылке из письма.
Это снимает хранение паролей, восстановление, подтверждение адреса и
защиту от перебора — адрес подтверждён тем, что письмо дошло. Спека:
docs/superpowers/specs/2026-09-18-access-after-payment-design.md

- `GET /auth/enter` — гасит ссылку из письма, ставит cookie сессии
- `GET /auth/me` — кто вошёл и сколько осталось по квоте
- `POST /auth/request` — заявка «узнать о запуске», осталась с поры,
  когда оплаты ещё не было: человек оставляет почту, доступ Михаил
  открывает руками. Убрать, когда платёжка заработает.
"""
from __future__ import annotations

import re
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Depends, HTTPException
from fastapi.responses import RedirectResponse
from loguru import logger
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.core import access, quotas
from backend.core.settings import settings
from backend.db.models import InboundLead, Subscriber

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


# Имя cookie сессии. `studio_` в начале — чтобы не спутать с cookie
# лендинга и аналитики, они живут на том же домене.
SESSION_COOKIE = "studio_session"
# Куда отправляем человека после входа — ПОЛНЫЙ адрес из настроек.
# Studio переехала под /app/ при выкате лендинга 17.09, но живёт она на
# отдельном домене: письмо ведёт на api-домен, и относительный путь
# браузер достроил бы к нему (прод 22.09 — «Not Found» вместо студии).


@router.get("/enter")
def enter(token: str = "", db: Session = Depends(get_db)) -> RedirectResponse:
    """Гасит ссылку из письма и впускает человека в студию.

    Ссылка одноразовая: её могут переслать в общий чат, и по одной оплате
    пришли бы все желающие. Первый перешедший её гасит.

    Args:
        token: токен из ссылки.
        db: сессия БД.

    Returns:
        Перенаправление в студию с выставленной cookie сессии.

    Raises:
        HTTPException: ссылка не найдена, просрочена или уже использована (403).
    """
    session_token = access.redeem_login_token(db, token)
    if session_token is None:
        raise HTTPException(
            status_code=403,
            detail="Ссылка не работает: она одноразовая и живёт семь дней. "
                   "Ответьте на письмо — пришлём новую")

    # Метка первого входа: по ней Studio шлёт цель `first_login` в
    # Метрику. Страховка сигнала покупки — на «Спасибо» возвращаются не
    # все, а по ссылке из письма входят все оплатившие. Ссылка одноразовая,
    # так что метка приходит один раз на покупку.
    user = access.user_by_session(db, session_token)
    sub = db.get(Subscriber, user.subscriber_id) if user and user.subscriber_id else None
    tariff = sub.tariff if sub else ""
    url = f"{settings.studio_base_url}?{urlencode({'first_login': tariff})}"

    response = RedirectResponse(url=url, status_code=303)
    response.set_cookie(
        SESSION_COOKIE, session_token,
        max_age=int(access.SESSION_TTL.total_seconds()),
        httponly=True,   # из JS не читается: защита от кражи через XSS
        samesite="lax",
        # Только по HTTPS — но на dev схема http, и с `secure=True`
        # браузер (и тестовый клиент) такую cookie молча не сохранит.
        secure=settings.environment != "dev",
        # Общий домен, чтобы сессию видели и api-, и studio-поддомен.
        # На dev не ставим совсем: localhost и testserver поддоменов не
        # имеют, и такую cookie браузер (как и тестовый клиент) отбросит.
        domain=(settings.session_cookie_domain or None
                if settings.environment != "dev" else None),
        path="/")
    return response


class MeOut(BaseModel):
    """Кто вошёл и что ему осталось по квоте."""

    email: str
    name: str
    tariff: str
    songs_limit: int
    clips_limit: int
    songs_used: int
    clips_used: int


@router.get("/me", response_model=MeOut)
def me(studio_session: str = Cookie(default=""),
       db: Session = Depends(get_db)) -> MeOut:
    """Отвечает, кто вошёл и сколько у него осталось.

    Args:
        studio_session: cookie сессии.
        db: сессия БД.

    Returns:
        Данные человека и его квота.

    Raises:
        HTTPException: сессии нет или она истекла (401).
    """
    user = access.user_by_session(db, studio_session)
    if user is None:
        raise HTTPException(status_code=401, detail="войдите по ссылке из письма")

    sub = db.get(Subscriber, user.subscriber_id) if user.subscriber_id else None
    if sub is None:
        # Человек есть, подписки нет: квота кончилась или её сняли руками.
        return MeOut(email=user.email, name=user.name, tariff="",
                     songs_limit=0, clips_limit=0, songs_used=0, clips_used=0)

    return MeOut(
        email=user.email, name=user.name, tariff=sub.tariff,
        songs_limit=sub.songs_limit, clips_limit=sub.clips_limit,
        songs_used=quotas.songs_used(db, sub),
        clips_used=quotas.clips_used(db, sub))
