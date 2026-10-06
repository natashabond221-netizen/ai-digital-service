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
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as DbSession

from backend.core import quotas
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
    # Бесплатная песня с лендинга (решение Михаила 06.10.2026): одна
    # песня с голосовой меткой, клипа нет — клип стоит нам ~306 ₽, его
    # бесплатно не раздаём. Оплата той же почтой переводит в song
    # (правило «разовая поверх разовой» ниже): чистая версия + ещё одна.
    "free": {"songs": 1, "clips": 0},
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


# Служебный адрес анонимного человека с лендинга: почта в `users`
# обязательна и уникальна, а спрашиваем мы её позже — в момент, когда
# человек захотел скачать или сохранить песню. Домен .invalid
# зарезервирован (RFC 2606): письмо туда не уйдёт ни при какой ошибке.
ANON_DOMAIN = "anon.invalid"


def anonymous_email() -> str:
    """Новый служебный адрес для человека, который почту ещё не дал."""
    return f"anon-{uuid.uuid4().hex}@{ANON_DOMAIN}"


def is_anonymous(user: User) -> bool:
    """Почту человек ещё не указал — у него служебный адрес."""
    return user.email.endswith("@" + ANON_DOMAIN)


def is_free(sub: Subscriber | None) -> bool:
    """Бесплатный ли доступ: песня такому слышна только с голосовой меткой.

    Args:
        sub: подписчик; None — вход по общему коду (свои и демо).

    Returns:
        True только для тарифа free.
    """
    return sub is not None and sub.tariff == "free"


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

    raw = issue_login_token(db, user)
    db.commit()
    return user, raw


def issue_login_token(db: DbSession, user: User) -> str:
    """Заводит новую одноразовую ссылку входа; коммит — за вызывающим.

    Нужна и без оплаты: человек с бесплатной песней, потерявший письмо,
    просит ссылку заново той же формой лендинга.

    Args:
        db: сессия БД.
        user: кому ссылка.

    Returns:
        Сырой токен — в базе лежит только его хеш.
    """
    raw = secrets.token_urlsafe(32)
    db.add(LoginToken(token_hash=_hash(raw), user_id=user.id,
                      expires_at=datetime.now(timezone.utc) + LOGIN_TOKEN_TTL))
    return raw


def _apply_tariff(db: DbSession, user: User, *, tariff: str,
                  limits: dict[str, int], now: datetime) -> None:
    """Создаёт подписчика с квотой тарифа или добавляет покупку к прежней.

    Правила повторной покупки (аудит 02.10.2026 — раньше любая оплата
    ПЕРЕЗАПИСЫВАЛА тариф и лимиты, и неиспользованное сгорало):

    * разовая поверх разовой — лимиты ПРИБАВЛЯЮТСЯ, `activated_at` не
      трогается. Лимит накопительный, расход считается с первой покупки
      (`quotas.period_start` у разовых не сдвигается), поэтому остаток =
      все купленные − все сделанные;
    * разовая поверх живого помесячного (host, owner, старые коды) —
      тариф и лимиты НЕ меняются, покупка записывается в `note`. Прибавить
      нельзя: лимит host обновляется каждый месяц, и +1 песня превратилась
      бы в +1 песню ежемесячно навсегда. Понизить тоже нельзя — человек
      потерял бы пакет. Оплату такого случая разбираем руками по заметке;
    * host поверх живого host — срок продлевается от max(сейчас, текущий
      срок), помесячный цикл (`activated_at`) не сбивается;
    * host поверх разового или истёкшего host — новый помесячный цикл с
      сегодняшнего дня. Неистраченный разовый остаток не переносится
      (помесячная квота host его не выражает) — пишется в `note`.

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
        _set_fresh(sub, tariff, limits, now)
        return

    sub.is_active = True
    one_off_now = tariff in quotas.ONE_OFF_TARIFFS
    alive = sub.expires_at is None or _aware(sub.expires_at) > now
    monthly_alive = not quotas.is_one_off(sub) and alive

    if one_off_now and quotas.is_one_off(sub):
        sub.tariff = tariff
        sub.songs_limit += limits["songs"]
        sub.clips_limit += limits["clips"]
        logger.info("доступ: {} докупил {} — остаток накоплен", user.email, tariff)
    elif one_off_now and monthly_alive:
        _note(sub, now, f"оплачен {tariff} поверх {sub.tariff} — квота не "
                        f"изменена, разобрать руками")
        logger.warning("доступ: {} купил {} поверх {} — квота не изменена",
                       user.email, tariff, sub.tariff)
    elif tariff == "host" and sub.tariff == "owner" and alive:
        _note(sub, now, "оплачен host поверх owner — не изменено")
        logger.warning("доступ: владелец {} оплатил host", user.email)
    elif tariff == "host" and sub.tariff == "host" and alive:
        sub.songs_limit = limits["songs"]
        sub.clips_limit = limits["clips"]
        sub.expires_at = _aware(sub.expires_at) + timedelta(days=31)
        logger.info("доступ: {} продлил host до {}", user.email, sub.expires_at)
    else:
        if quotas.is_one_off(sub) and tariff == "host":
            left_songs = sub.songs_limit - quotas.songs_used(db, sub)
            left_clips = sub.clips_limit - quotas.clips_used(db, sub)
            if left_songs > 0 or left_clips > 0:
                _note(sub, now, f"переход на host: сгорел разовый остаток "
                                f"песен {left_songs}, клипов {left_clips}")
        _set_fresh(sub, tariff, limits, now)


def _set_fresh(sub: Subscriber, tariff: str, limits: dict[str, int],
               now: datetime) -> None:
    """Начинает подписчику новый цикл тарифа с момента оплаты.

    Args:
        sub: подписчик.
        tariff: ключ тарифа.
        limits: лимиты песен и клипов.
        now: момент оплаты.
    """
    sub.tariff = tariff
    sub.songs_limit = limits["songs"]
    sub.clips_limit = limits["clips"]
    sub.activated_at = now
    sub.is_active = True
    # Пакет ведущего — месячный, разовые покупки не истекают: человек
    # заплатил за подарок и вправе сделать его тогда, когда праздник.
    sub.expires_at = now + timedelta(days=31) if tariff == "host" else None


def _note(sub: Subscriber, now: datetime, text: str) -> None:
    """Дописывает в заметку подписчика строку для ручного разбора.

    Args:
        sub: подписчик.
        now: момент события.
        text: что случилось.
    """
    line = f"{now:%Y-%m-%d} {text}"
    sub.note = f"{sub.note}\n{line}" if sub.note else line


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
    # Гасим условным UPDATE, а не присвоением: проверка `used_at` выше
    # читала строку ДО параллельного перехода, и два одновременных клика
    # по пересланной ссылке получали две сессии. Победитель — тот, чей
    # UPDATE нашёл строку ещё непогашенной.
    hit = db.execute(
        update(LoginToken)
        .where(LoginToken.id == row.id, LoginToken.used_at.is_(None))
        .values(used_at=now)).rowcount
    if hit != 1:
        db.rollback()
        logger.warning("вход: ссылку погасил параллельный переход, user={}",
                       row.user_id)
        return None
    raw = open_session(db, row.user_id)
    db.commit()
    logger.info("вход: сессия выдана, user={}", row.user_id)
    return raw


def open_session(db: DbSession, user_id) -> str:
    """Заводит сессию входа; коммит — за вызывающим.

    Args:
        db: сессия БД.
        user_id: кому.

    Returns:
        Сырой токен для cookie — в базе только хеш.
    """
    raw = secrets.token_urlsafe(32)
    db.add(Session(token_hash=_hash(raw), user_id=user_id,
                   expires_at=datetime.now(timezone.utc) + SESSION_TTL))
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
