"""Вход в Studio и заявка «узнать о запуске» с лендинга.

Регистрации с паролем здесь нет намеренно: вход в продукт платный,
аккаунт рождается из оплаты, а входят по одноразовой ссылке из письма.
Это снимает хранение паролей, восстановление, подтверждение адреса и
защиту от перебора — адрес подтверждён тем, что письмо дошло. Спека:
docs/superpowers/specs/2026-09-18-access-after-payment-design.md

- `GET /auth/enter` — гасит ссылку из письма, ставит cookie сессии
- `GET /auth/me` — кто вошёл и сколько осталось по квоте
- `POST /auth/free` — бесплатная песня с лендинга (06.10.2026): согласия
  → тариф free и сессия СРАЗУ, без письма
- `POST /auth/email` — почта анонима, когда он хочет скачать или сохранить
- `POST /auth/request` — заявка «узнать о запуске», осталась с поры,
  когда оплаты ещё не было: человек оставляет почту, доступ Михаил
  открывает руками. Убрать, когда платёжка заработает.
"""
from __future__ import annotations

import hashlib
import os
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from loguru import logger
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.api.payments import DOCS_VERSION
from backend.core import access, quotas, usage
from backend.core.access_email import send_access_email
from backend.core.settings import settings
from backend.db.models import InboundLead, SongDraft, Subscriber, User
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
# С одного адреса — 10 в сутки, мягко: у мобильных операторов сотни людей
# выходят в сеть через один адрес. Деньги держит общий потолок выше.
FREE_PER_IP_DAILY = int(os.environ.get("FREE_PER_IP_DAILY", "10"))
# На один ящик — три письма в сутки: чужую почту не завалить ссылками.
FREE_PER_MAIL_DAILY = 3


class FreeIn(BaseModel):
    """Кнопка «Сделать песню бесплатно»: три отдельных согласия, без почты."""

    consent_oferta: bool = False
    consent_pd: bool = False
    consent_cross_border: bool = False


class EmailIn(BaseModel):
    """Почта, которую человек даёт, чтобы скачать или сохранить песню."""

    email: str

    @field_validator("email")
    @classmethod
    def _похоже_на_почту(cls, v: str) -> str:
        """Приводит адрес к нижнему регистру и отбивает явный мусор."""
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("нужен адрес почты")
        return v


class EmailOut(BaseModel):
    """attached — почта записана; sent_link — она чужая, ушло письмо."""

    status: str


def _счётчик(prefix: str, value: str) -> str:
    """Ключ суточного счётчика по адресу или почте — хешем, не открытым текстом.

    В `usage_events.kind` 32 символа, и хранить там IP или почту незачем:
    для счёта хватает отпечатка.
    """
    return f"{prefix}:{hashlib.sha256(value.encode()).hexdigest()[:16]}"


def _set_session_cookie(response, token: str) -> None:
    """Ставит cookie сессии — одинаково после письма и с лендинга."""
    response.set_cookie(
        SESSION_COOKIE, token,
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


@router.post("/free", response_model=RequestOut)
def free_song(body: FreeIn, request: Request, response: Response,
              studio_session: str = Cookie(default=""),
              db: Session = Depends(get_db)) -> RequestOut:
    """Открывает студию с одной бесплатной песней — сразу, без письма.

    Решение Михаила 06.10.2026: шаг «оставьте почту и идите в ящик» на
    входе отсекает людей; почту спрашиваем позже (`POST /auth/email`),
    когда человек уже услышал свою песню и хочет её скачать.

    Аккаунт без оплаты — осознанный отход от правила 18.09 «аккаунт
    рождается из оплаты». Кредиты держат: одна песня на сессию (тариф
    free), общий суточный потолок и мягкий счётчик на адрес.

    Args:
        body: согласия с лендинга.
        request: запрос — адрес клиента для счётчика и согласий.
        response: ответ — на него ставится cookie сессии.
        studio_session: cookie, если человек уже внутри.
        db: сессия БД.

    Returns:
        RequestOut со статусом ok и cookie сессии.

    Raises:
        HTTPException: 400 — нет согласий; 429 — исчерпан потолок.
    """
    # 152-ФЗ: текст с именами уходит в генерацию за рубеж — без согласий
    # не пишем в базу ни строки.
    if not (body.consent_pd and body.consent_cross_border):
        raise HTTPException(400, "Нужны согласия на обработку данных и на "
                                 "их передачу сервису генерации музыки")
    if access.user_by_session(db, studio_session) is not None:
        # Уже внутри (вернулся на лендинг и нажал снова): второй бесплатной
        # песни не положено, просто пускаем в студию.
        return RequestOut(status="ok")
    ip = request.client.host if request.client else ""
    if not usage.try_spend(db, _счётчик("free_ip", ip),
                           limit=FREE_PER_IP_DAILY):
        raise HTTPException(429, "Слишком много бесплатных песен с этого "
                                 "адреса — попробуйте завтра")
    if not usage.try_spend(db, "free_song", limit=FREE_SONGS_DAILY):
        raise HTTPException(429, "На сегодня бесплатные песни закончились — "
                                 "приходите завтра")
    user, _ = access.grant_access(
        db, email=access.anonymous_email(), name="", tariff="free",
        consents={"oferta": body.consent_oferta, "pd": True,
                  "cross_border": True},
        ip=ip, docs_version=DOCS_VERSION)
    token = access.open_session(db, user.id)
    db.commit()
    _set_session_cookie(response, token)
    logger.info("бесплатная песня: открыта без почты, user={}", user.id)
    return RequestOut(status="ok")


@router.post("/email", response_model=EmailOut)
async def attach_email(body: EmailIn, studio_session: str = Cookie(default=""),
                       db: Session = Depends(get_db)) -> EmailOut:
    """Записывает почту анонимному человеку — перед оплатой или «сохранить».

    На эту почту придёт оплата (вебхук ищет человека по ней) и письмо со
    ссылкой — чтобы вернуться к песне с другого устройства.

    ⚠ Почта, уже принадлежащая другому аккаунту, НЕ переключает сессию:
    иначе любой, кто знает чужую почту, вошёл бы в чужой кабинет. Песни
    переезжают к владельцу почты, а вход — по письму, которое откроет
    только он.

    Args:
        body: почта.
        studio_session: cookie сессии.
        db: сессия БД.

    Returns:
        attached — записана; sent_link — почта чужая, ушло письмо.

    Raises:
        HTTPException: 401 — не вошёл; 400 — почта уже указана или домен
            мёртв; 429 — на ящик уже ушло три письма за сутки.
    """
    user = access.user_by_session(db, studio_session)
    if user is None:
        raise HTTPException(401, "Войдите в студию")
    if not access.is_anonymous(user):
        raise HTTPException(400, f"Почта уже указана: {user.email}")
    if not has_mx_record(body.email):
        raise HTTPException(400, "Проверьте адрес почты — на него не дойдёт "
                                 "письмо")
    if not usage.try_spend(db, _счётчик("free_mail", body.email),
                           limit=FREE_PER_MAIL_DAILY):
        raise HTTPException(429, "На эту почту уже отправляли несколько "
                                 "писем — проверьте «Спам» или попробуйте "
                                 "завтра")

    owner = db.execute(select(User).where(
        func.lower(User.email) == body.email)).scalars().first()
    if owner is None:
        user.email = body.email
        target, tariff, status = user, "saved", "attached"
    else:
        if owner.subscriber_id and user.subscriber_id:
            db.execute(update(SongDraft)
                       .where(SongDraft.subscriber_id == user.subscriber_id)
                       .values(subscriber_id=owner.subscriber_id))
        target, tariff, status = owner, "login", "sent_link"
        logger.info("почта {} уже у нас — песни перенесены владельцу",
                    body.email)
    token = access.issue_login_token(db, target)
    db.commit()
    await send_access_email(
        email=body.email, name=target.name or "", tariff=tariff,
        link=f"{settings.api_base_url}/auth/enter?token={token}")
    return EmailOut(status=status)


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
    _set_session_cookie(response, session_token)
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
    # Служебный адрес анонима наружу не отдаём: пустая почта и есть
    # сигнал Studio «спроси почту перед оплатой».
    email = "" if access.is_anonymous(user) else user.email
    if sub is None:
        # Человек есть, подписки нет: квота кончилась или её сняли руками.
        return MeOut(email=email, name=user.name, tariff="",
                     songs_limit=0, clips_limit=0, songs_used=0, clips_used=0)

    return MeOut(
        email=email, name=user.name, tariff=sub.tariff,
        songs_limit=sub.songs_limit, clips_limit=sub.clips_limit,
        songs_used=quotas.songs_used(db, sub),
        clips_used=quotas.clips_used(db, sub))
