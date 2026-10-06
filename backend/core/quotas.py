"""Личные квоты подписчиков Studio: период, расход, проверка перед тратой.

Модуль отвечает на два вопроса: «кто пришёл» (по коду доступа) и «сколько
он уже потратил в текущем периоде». Решение о доступе принимает вызывающий
код в API — здесь только счёт.

Почему расход считается запросом, а не счётчиком в колонке: счётчик
разъезжается с фактом при любой нештатной ситуации (упавшая задача, откат
транзакции, ручная правка в БД), и разъезд молчаливый. Пересчёт по
фактическим записям `clip_jobs`/`song_drafts` врать не умеет — ценой
одного индексного запроса на старте генерации.
"""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import ClipJob, SongDraft, Subscriber

# Разовые покупки: квота выдаётся один раз и помесячно НЕ обновляется.
# Лимит на подписчике у них накопительный (`access._apply_tariff`
# прибавляет каждую покупку), расход считается с первой активации. Всё
# остальное — пакет ведущего, доступ владельца и старые коды из
# scripts/subscribers.py — помесячное, как было.
# free — бесплатная песня с лендинга: тоже разовая, иначе оплата поверх
# неё пошла бы по ветке «новый цикл» и съела бы бесплатную песню.
ONE_OFF_TARIFFS = frozenset({"song", "bundle", "clip", "free"})


def is_one_off(sub: Subscriber) -> bool:
    """Разовая ли покупка у подписчика (квота без помесячного сброса).

    Args:
        sub: подписчик.

    Returns:
        True для song/bundle/clip.
    """
    return sub.tariff in ONE_OFF_TARIFFS


def _aware(dt: datetime) -> datetime:
    """Приводит дату к timezone-aware UTC.

    SQLite (тесты) отдаёт naive datetime, PostgreSQL — aware. Сравнение
    разнотипных дат падает TypeError, поэтому все сравнения проходят
    через эту нормализацию.

    Args:
        dt: дата из БД.

    Returns:
        Та же дата с UTC-таймзоной.
    """
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _db_bound(db: Session, dt: datetime) -> datetime:
    """Готовит границу периода к сравнению в конкретной СУБД.

    SQLite (тесты) хранит дату СТРОКОЙ и сравнивает лексикографически:
    aware-граница уезжает в запрос с суффиксом «+00:00» и с микросекундами,
    а сохранённое значение ни того, ни другого не имеет — запись, созданная
    ровно на границе, выпадает из выборки МОЛЧА, без ошибки. PostgreSQL
    сравнивает настоящие `timestamptz` и такого дефекта не имеет.

    Граница сдвигается на секунду назад, а не подгоняется под формат:
    точность до микросекунды здесь не нужна (период — месяц), а цена
    ошибки несимметрична. Лишняя секунда в пользу подписчика не стоит
    ничего; потерянный из подсчёта клип — это оплаченная генерация,
    которую он получает бесплатно.

    Args:
        db: сессия БД (по её диалекту определяется формат).
        dt: граница периода в UTC.

    Returns:
        Границу в том виде, в каком её понимает текущая СУБД.
    """
    dt = dt - timedelta(seconds=1)
    if db.bind is not None and db.bind.dialect.name == "sqlite":
        return dt.replace(tzinfo=None)
    return dt


def find_subscriber(db: Session, code: str) -> Subscriber | None:
    """Ищет активного подписчика по коду доступа.

    Код нормализуется (обрезка пробелов, регистр): человек копирует его из
    письма или диктует по телефону, и «ABC-123 » — это тот же код.

    Args:
        db: сессия БД.
        code: код доступа из формы.

    Returns:
        Подписчик или None, если код пуст, не найден, отключён или истёк.
    """
    normalized = (code or "").strip().lower()
    if not normalized:
        return None
    sub = db.execute(
        select(Subscriber)
        .where(func.lower(Subscriber.invite_code) == normalized)).scalars().first()
    if sub is None or not sub.is_active:
        return None
    if (sub.expires_at is not None
            and _aware(sub.expires_at) <= datetime.now(timezone.utc)):
        logger.info("квоты: код {} истёк {}", sub.name or sub.id, sub.expires_at)
        return None
    return sub


def period_start(sub: Subscriber, *, now: datetime | None = None) -> datetime:
    """Возвращает начало текущего расчётного периода подписчика.

    У разовых покупок (`ONE_OFF_TARIFFS`) период один — с активации и
    навсегда: до 02.10.2026 они тоже получали квоту заново каждый месяц,
    то есть песня за 490 ₽ превращалась в подписку на песню в месяц.

    У помесячных тарифов период — месяц ОТ ДАТЫ АКТИВАЦИИ, а не календарный: купивший 28-го
    иначе получил бы месячную квоту на два дня и сразу следующую.

    Считается сдвигом по номеру месяца, а не «минус 30 дней»: у месяцев
    разная длина, и на дистанции в год скользящее окно уехало бы почти на
    неделю. Если в целевом месяце нет такого числа (активация 31-го,
    период в феврале), берётся последний день месяца — так же поступают
    подписочные биллинги.

    Args:
        sub: подписчик.
        now: момент расчёта (для тестов); по умолчанию — сейчас.

    Returns:
        Начало периода в UTC.
    """
    now = now or datetime.now(timezone.utc)
    # Микросекунды срезаются: PostgreSQL пишет `started_at` через
    # server_default=now() с меньшей точностью, чем питоновский
    # `datetime.now()` в `activated_at`. Без среза задача, созданная в ту
    # же секунду, что и активация кода, оказывалась на доли миллисекунды
    # РАНЬШЕ начала своего же периода и в квоту не попадала — то есть
    # первый клип каждого нового подписчика был бесплатным.
    start = _aware(sub.activated_at).replace(microsecond=0)
    if is_one_off(sub) or now <= start:
        return start

    months = (now.year - start.year) * 12 + (now.month - start.month)
    if shift_months(start, months) > now:
        months -= 1
    return shift_months(start, months)


def shift_months(dt: datetime, months: int) -> datetime:
    """Сдвигает дату на N месяцев, прижимая число к длине целевого месяца.

    Args:
        dt: исходная дата.
        months: на сколько месяцев сдвинуть.

    Returns:
        Сдвинутая дата.
    """
    total = dt.month - 1 + months
    year = dt.year + total // 12
    month = total % 12 + 1
    day = min(dt.day, _days_in_month(year, month))
    return dt.replace(year=year, month=month, day=day)


def _days_in_month(year: int, month: int) -> int:
    """Число дней в месяце.

    Args:
        year: год.
        month: месяц (1-12).

    Returns:
        Количество дней.
    """
    return calendar.monthrange(year, month)[1]


def lock_subscriber(db: Session, sub: Subscriber) -> Subscriber:
    """Блокирует строку подписчика до конца текущей транзакции.

    Сериализует траты одного подписчика: без блокировки два параллельных
    запуска при остатке 1 оба видели «потрачено 0» и оба проходили (аудит
    02.10.2026). Блокировку держит транзакция сессии `db`, поэтому
    вызывающий обязан НЕ коммитить её между подсчётом и записью расхода.

    `FOR NO KEY UPDATE`, а не `FOR UPDATE`: задача клипа вставляется
    другой сессией и ссылается на подписчика внешним ключом, а проверка
    ключа берёт `KEY SHARE`, который с `FOR UPDATE` конфликтует, — запрос
    ждал бы сам себя. Друг с другом `NO KEY UPDATE` конфликтуют, этого
    достаточно. SQLite (тесты) блокировку молча опускает.

    Args:
        db: сессия БД запроса.
        sub: подписчик.

    Returns:
        Тот же подписчик с перечитанными из БД полями (лимиты могли
        измениться параллельной оплатой).
    """
    return db.execute(
        select(Subscriber).where(Subscriber.id == sub.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)).scalar_one()


def clips_used(db: Session, sub: Subscriber, *,
               now: datetime | None = None) -> int:
    """Считает клипы подписчика за текущий период.

    Считаются ВСЕ запуски, включая упавшие: сцены уже оплачены, а значит
    квота израсходована. Иначе повторяющийся сбой давал бы бесконечные
    бесплатные попытки за наши деньги.

    Args:
        db: сессия БД.
        sub: подписчик.
        now: момент расчёта (для тестов).

    Returns:
        Число запусков клипа за период.
    """
    since = _db_bound(db, period_start(sub, now=now))
    return db.execute(
        select(func.count()).select_from(ClipJob)
        .where(ClipJob.subscriber_id == sub.id,
               ClipJob.started_at >= since)).scalar_one()


def songs_used(db: Session, sub: Subscriber, *,
               now: datetime | None = None) -> int:
    """Считает песни подписчика за текущий период.

    Args:
        db: сессия БД.
        sub: подписчик.
        now: момент расчёта (для тестов).

    Returns:
        Число черновиков песни за период.
    """
    since = _db_bound(db, period_start(sub, now=now))
    return db.execute(
        select(func.count()).select_from(SongDraft)
        .where(SongDraft.subscriber_id == sub.id,
               SongDraft.created_at >= since)).scalar_one()
