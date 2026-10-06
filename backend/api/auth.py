"""Вход в Studio и заявка «узнать о запуске» с лендинга.

Регистрации с паролем здесь нет намеренно: вход в продукт платный,
аккаунт рождается из оплаты, а входят по одноразовой ссылке из письма.
Это снимает хранение паролей, восстановление, подтверждение адреса и
защиту от перебора — адрес подтверждён тем, что письмо дошло. Спека:
docs/superpowers/specs/2026-09-18-access-after-payment-design.md

- `GET /auth/enter` — гасит ссылку из письма, ставит cookie сессии
- `GET /auth/me` — кто вошёл и сколько осталось по квоте
- `POST /auth/free` — бесплатная песня с лендинга (06.10.2026): почта и
  согласия → тариф free и ссылка входа. Тот же адрес второй раз — только
  новая ссылка.
- `POST /auth/request` — заявка «узнать о запуске», осталась с поры,
  когда оплаты ещё не было: человек оставляет почту, доступ Михаил
  открывает руками. Убрать, когда платёжка заработает.
"""
from __future__ import annotations

import hashlib
import os
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from loguru import logger
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.api.payments import DOCS_VERSION
from backend.core import access, quotas, usage
from backend.core.access_email import send_access_email
from backend.core.settings import settings
from backend.db.models import InboundLead, Subscriber, User
from backend.services.email_mx import has_mx_record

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


# Бесплатных песен в сутки на весь сервис (решение Михаила 06.10.2026):
# песня стоит нам ~7 ₽, потолок держит худший день в ~350 ₽. Меняется
# переменной окружения без выката.
FREE_SONGS_DAILY = int(os.environ.get("FREE_SONGS_DAILY", "50"))
# С одного адреса и на один ящик — по три заявки в сутки: бот с тысячей
# адресов не выберет общий потолок за честных людей, а чужую почту нельзя
# завалить письмами со ссылками.
FREE_PER_IP_DAILY = int(os.environ.get("FREE_PER_IP_DAILY", "3"))
FREE_PER_MAIL_DAILY = 3


class FreeIn(BaseModel):
    """Форма «Сделать песню бесплатно»: почта и три отдельных согласия."""

    email: str
    name: str = ""
    consent_oferta: bool = False
    consent_pd: bool = False
    consent_cross_border: bool = False

    @field_validator("email")
    @classmethod
    def _похоже_на_почту(cls, v: str) -> str:
        """Приводит адрес к нижнему регистру и отбивает явный мусор."""
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("нужен адрес почты")
        return v


def _счётчик(prefix: str, value: str) -> str:
    """Ключ суточного счётчика по адресу или почте — хешем, не открытым текстом.

    В `usage_events.kind` 32 символа, и хранить там IP или почту незачем:
    для счёта хватает отпечатка.
    """
    return f"{prefix}:{hashlib.sha256(value.encode()).hexdigest()[:16]}"


@router.post("/free", response_model=RequestOut)
async def free_song(body: FreeIn, request: Request,
                    db: Session = Depends(get_db)) -> RequestOut:
    """Открывает одну бесплатную песню и шлёт ссылку входа.

    Аккаунт без оплаты — осознанный отход от правила 18.09 «аккаунт
    рождается из оплаты»: бесплатная песня — вход в воронку (решение
    06.10). Кредиты держат три замка: одна песня на почту (тариф free),
    общий суточный потолок и счётчики на адрес и на ящик.

    Ответ одинаковый для новой и уже известной почты: по нему нельзя
    узнать, кто у нас покупал.

    Args:
        body: почта, имя и согласия из формы лендинга.
        request: запрос — нужен адрес клиента для счётчика и согласий.
        db: сессия БД.

    Returns:
        RequestOut со статусом ok.

    Raises:
        HTTPException: 400 — нет согласий или домен почты мёртв;
            429 — исчерпан суточный потолок.
    """
    # 152-ФЗ: без согласий не пишем в базу ни строки.
    if not (body.consent_pd and body.consent_cross_border):
        raise HTTPException(400, "Нужны согласия на обработку данных и на "
                                 "их передачу сервису генерации музыки")
    if not has_mx_record(body.email):
        raise HTTPException(400, "Проверьте адрес почты — на него не дойдёт "
                                 "письмо со ссылкой")
    ip = request.client.host if request.client else ""
    if not usage.try_spend(db, _счётчик("free_ip", ip),
                           limit=FREE_PER_IP_DAILY):
        raise HTTPException(429, "Слишком много заявок с этого адреса — "
                                 "попробуйте завтра")
    if not usage.try_spend(db, _счётчик("free_mail", body.email),
                           limit=FREE_PER_MAIL_DAILY):
        raise HTTPException(429, "Ссылку на эту почту уже отправляли "
                                 "несколько раз — проверьте папку «Спам» "
                                 "или попробуйте завтра")

    known = db.execute(select(User).where(
        func.lower(User.email) == body.email)).scalars().first()
    if known is not None:
        # Вторая бесплатная песня той же почте не положена, а покупателя
        # нельзя понизить до free: просто новая ссылка входа.
        token = access.issue_login_token(db, known)
        db.commit()
        tariff, name = "login", known.name or ""
        logger.info("бесплатная песня: {} уже у нас — новая ссылка", body.email)
    else:
        if not usage.try_spend(db, "free_song", limit=FREE_SONGS_DAILY):
            raise HTTPException(429, "На сегодня бесплатные песни "
                                     "закончились — приходите завтра")
        _, token = access.grant_access(
            db, email=body.email, name=body.name, tariff="free",
            consents={"oferta": body.consent_oferta, "pd": True,
                      "cross_border": True},
            ip=ip, docs_version=DOCS_VERSION)
        tariff, name = "free", body.name
        logger.info("бесплатная песня: открыта для {}", body.email)

    await send_access_email(
        email=body.email, name=name, tariff=tariff,
        link=f"{settings.api_base_url}/auth/enter?token={token}")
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
