"""Доступ после оплаты: человек → подписчик с квотой → ссылка для входа.

Закрывает разрыв «человек заплатил, деньги пришли, доступ не открылся».
Спека: docs/superpowers/specs/2026-09-18-access-after-payment-design.md

Регистрации до оплаты нет намеренно: вход в продукт платный, а аккаунт
без оплаты — это возможность жечь кредиты за наш счёт. Поэтому паролей
тоже нет: вход по одноразовой ссылке из письма, и адрес подтверждается
самим фактом того, что письмо дошло.

Модуль НЕ отправляет письмо и не ходит в сеть — только считает и пишет в
базу. Отправку делает вызывающий код, иначе сбой почты откатывал бы уже
совершённую оплату.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from backend.db.models import LoginToken, Session, Subscriber, User

# Ссылка живёт неделю: письмо открывают не сразу, а лежит оно долго.
LOGIN_TOKEN_TTL = timedelta(days=7)
# Сессия — квартал: разовый подарочный продукт, человек возвращается
# редко, и просить его лезть в почту каждый месяц незачем.
SESSION_TTL = timedelta(days=90)

# Что даёт каждый тариф. Источник истины — блок тарифов на лендинге
# (frontend/landing/index.html) и docs/product/unit-economics-ads.md.
# Цифры продублированы здесь, а не вычитываются из HTML: цена ошибки —
# деньги, и молчаливое расхождение хуже явного дубля.
TARIFFS: dict[str, dict[str, int]] = {
    # 490 ₽ — одна песня, клипа нет.
    "song": {"songs": 1, "clips": 0},
    # 3 490 ₽ — песня и клип к ней.
    "bundle": {"songs": 1, "clips": 1},
    # 1 490 ₽ — клип к уже готовой песне.
    "clip": {"songs": 0, "clips": 1},
    # 7 900 ₽/мес — пакет ведущего: восемь праздников в месяц.
    "host": {"songs": 8, "clips": 8},
    # Доступ владельца: не продаётся, выдаётся руками через
    # scripts/grant_access. Нужен, чтобы Михаил мог пользоваться
    # студией и показывать её — общий код (CLIP_INVITE_CODE) фронт
    # умеет слать только на экране клипа, песни его не знают.
    #
    # ⚠ Числа большие, но НЕ бесконечные: счёт расхода всё равно
    # ведётся, и по нему видно, сколько потрачено своими руками.
    # Настоящий безлимит скрыл бы это от нас самих.
    "owner": {"songs": 9999, "clips": 9999},
}


def _hash(token: str) -> str:
    """Считает хеш токена для хранения в базе.

    Токен здесь не пароль, но ведёт себя как он: кто знает строку — тот
    входит. Поэтому в базе лежит хеш, и утечка дампа не даёт входа.
    Соль не нужна: токен длинный и случайный, словарь по нему не подобрать.

    Args:
        token: сырой токен из письма или cookie.

    Returns:
        Шестнадцатеричный SHA-256.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(dt: datetime) -> datetime:
    """Приводит дату к timezone-aware UTC.

    SQLite (тесты) отдаёт naive, PostgreSQL — aware; сравнение разнотипных
    дат падает TypeError. Тот же приём, что в `backend/core/quotas.py`.

    Args:
        dt: дата из БД.

    Returns:
        Та же дата с UTC-таймзоной.
    """
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def grant_access(
    db: DbSession,
    *,
    email: str,
    name: str,
    tariff: str,
    consents: dict[str, bool],
    ip: str = "",
    docs_version: str = "",
) -> tuple[User, str]:
    """Открывает доступ после оплаты: человек, квота и ссылка для входа.

    Повторный вызов с тем же адресом НЕ плодит второго человека: он тот
    же, ему продлевается квота. Иначе купивший дважды терял бы свои
    прошлые песни вместе со старым аккаунтом.

    Args:
        db: сессия БД.
        email: адрес из платежа; нормализуется к нижнему регистру.
        name: как обращаться в письме.
        tariff: ключ из `TARIFFS`.
        consents: отметки формы — ключи `oferta`, `pd`, `cross_border`.
        ip: адрес, с которого приняты согласия.
        docs_version: редакция оферты и политики, которую принял человек.

    Returns:
        Пара (человек, сырой токен для ссылки). Токен возвращается ОДИН
        раз — в базе лежит только его хеш.

    Raises:
        ValueError: нет согласия на обработку ПД или на трансграничную
            передачу, либо тариф неизвестен.
    """
    if tariff not in TARIFFS:
        raise ValueError(f"неизвестный тариф {tariff!r}; есть: "
                         f"{', '.join(TARIFFS)}")

    # 152-ФЗ: без согласия обрабатывать нельзя, и «принимаю оферту» за
    # него не считается — с 01.09.2025 нужны отдельные согласия.
    # Проверяем ДО создания строк: иначе отказ оставил бы за собой
    # запись, которую мы не имели права делать.
    if not consents.get("pd"):
        raise ValueError("нет согласия на обработку персональных данных")
    # Без согласия на передачу за рубеж песню и клип сделать нечем:
    # и текст, и фотографии уходят за пределы РФ.
    if not consents.get("cross_border"):
        raise ValueError("нет согласия на трансграничную передачу")

    email = (email or "").strip().lower()
    if not email:
        raise ValueError("адрес почты обязателен")

    now = datetime.now(timezone.utc)
    limits = TARIFFS[tariff]

    user = db.execute(
        select(User).where(func.lower(User.email) == email)).scalars().first()
    if user is None:
        user = User(email=email, name=(name or "").strip())
        db.add(user)
        db.flush()
        logger.info("доступ: новый человек {}", email)
    else:
        logger.info("доступ: повторная оплата {}", email)

    # Согласия перезаписываем при каждой оплате: человек принимает
    # действующую редакцию документов, а она могла измениться.
    if consents.get("oferta"):
        user.consent_oferta_at = now
    user.consent_pd_at = now
    user.consent_cross_border_at = now
    user.consent_ip = ip or ""
    user.consent_docs_version = docs_version or ""

    _apply_tariff(db, user, tariff=tariff, limits=limits, now=now)

    raw = secrets.token_urlsafe(32)
    db.add(LoginToken(token_hash=_hash(raw), user_id=user.id,
                      expires_at=now + LOGIN_TOKEN_TTL))
    db.commit()
    return user, raw


def _apply_tariff(db: DbSession, user: User, *, tariff: str,
                  limits: dict[str, int], now: datetime) -> None:
    """Создаёт подписчика с квотой тарифа или продлевает существующего.

    Квота НЕ накапливается между оплатами: период начинается заново от
    даты оплаты. Накопление превратило бы разовые покупки в бессрочный
    запас, за который мы уже заплатили генерациями.

    Args:
        db: сессия БД.
        user: кому открываем доступ.
        tariff: ключ тарифа.
        limits: лимиты песен и клипов.
        now: момент оплаты.
    """
    sub = None
    if user.subscriber_id is not None:
        sub = db.get(Subscriber, user.subscriber_id)

    if sub is None:
        # Код доступа остаётся: на нём держится существующая проверка в
        # backend/api/clip.py, и ломать её ради новой модели незачем.
        sub = Subscriber(invite_code=f"u-{uuid.uuid4().hex[:16]}",
                         name=user.name or user.email)
        db.add(sub)
        db.flush()
        user.subscriber_id = sub.id

    sub.tariff = tariff
    sub.songs_limit = limits["songs"]
    sub.clips_limit = limits["clips"]
    sub.activated_at = now
    sub.is_active = True
    # Пакет ведущего — месячный, разовые покупки не истекают: человек
    # заплатил за подарок и вправе сделать его тогда, когда праздник.
    sub.expires_at = now + timedelta(days=31) if tariff == "host" else None


def redeem_login_token(db: DbSession, token: str) -> str | None:
    """Гасит ссылку из письма и заводит сессию.

    Одноразовость — защита от пересылки: ссылку могут кинуть в общий чат
    ведущих, и по одной оплате пришли бы тридцать человек. Первый
    перешедший её гасит.

    Args:
        db: сессия БД.
        token: сырой токен из ссылки.

    Returns:
        Токен сессии для cookie или None, если ссылка не найдена,
        просрочена или уже использована.
    """
    if not token:
        return None
    row = db.execute(select(LoginToken).where(
        LoginToken.token_hash == _hash(token))).scalars().first()
    if row is None:
        logger.info("вход: токен не найден")
        return None
    if row.used_at is not None:
        logger.warning("вход: повторный переход по ссылке, user={}", row.user_id)
        return None
    if _aware(row.expires_at) <= datetime.now(timezone.utc):
        logger.info("вход: ссылка просрочена, user={}", row.user_id)
        return None

    now = datetime.now(timezone.utc)
    row.used_at = now
    raw = secrets.token_urlsafe(32)
    db.add(Session(token_hash=_hash(raw), user_id=row.user_id,
                   expires_at=now + SESSION_TTL))
    db.commit()
    logger.info("вход: сессия выдана, user={}", row.user_id)
    return raw


def user_by_session(db: DbSession, token: str) -> User | None:
    """Возвращает человека по cookie сессии.

    Args:
        db: сессия БД.
        token: сырой токен из cookie.

    Returns:
        Человек или None, если сессии нет или она истекла.
    """
    if not token:
        return None
    row = db.execute(select(Session).where(
        Session.token_hash == _hash(token))).scalars().first()
    if row is None:
        return None
    if _aware(row.expires_at) <= datetime.now(timezone.utc):
        return None
    return db.get(User, row.user_id)
