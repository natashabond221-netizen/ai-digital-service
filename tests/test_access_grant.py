"""Доступ после оплаты: выдача, одноразовая ссылка, сессия.

Разрыв, который закрывают эти тесты: человек платит, деньги приходят, а
доступ не открывается. Проверяем всю цепочку без живой отправки письма —
канал подменён, иначе тесты жгли бы лимит UniSender.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core import access
from backend.db.models import (Base, LoginToken, Session as UserSession,
                               Subscriber, User)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


CONSENTS = {"oferta": True, "pd": True, "cross_border": True}


def test_выдача_создаёт_человека_подписчика_и_токен(db):
    """Оплата прошла — появляется всё нужное для входа."""
    user, token = access.grant_access(
        db, email="Ivan@Example.RU ", name="Иван", tariff="song",
        consents=CONSENTS, ip="1.2.3.4", docs_version="2026-09-16")

    assert user.email == "ivan@example.ru", "адрес нормализуется"
    assert user.subscriber_id is not None, "квота выдана"
    assert user.consent_pd_at is not None, "согласие на ПД записано"
    assert user.consent_cross_border_at is not None, "согласие на США записано"
    assert user.consent_ip == "1.2.3.4"
    assert user.consent_docs_version == "2026-09-16"
    assert token, "ссылка для входа выдана"


def test_в_базе_лежит_хеш_а_не_сам_токен(db):
    """Утечка дампа не должна давать вход в чужой кабинет."""
    _, token = access.grant_access(db, email="a@b.ru", name="А",
                                   tariff="song", consents=CONSENTS)
    rows = db.query(LoginToken).all()
    assert len(rows) == 1
    assert rows[0].token_hash != token, "сырой токен в базе не хранится"
    assert token not in rows[0].token_hash


def test_повторная_оплата_продлевает_а_не_плодит(db):
    """Человек купил второй раз — он тот же самый, а не новый."""
    user1, _ = access.grant_access(db, email="a@b.ru", name="А",
                                   tariff="song", consents=CONSENTS)
    user2, _ = access.grant_access(db, email="a@b.ru", name="А",
                                   tariff="bundle", consents=CONSENTS)

    assert user1.id == user2.id, "тот же человек"
    assert db.query(User).count() == 1, "дублей нет"


def test_вход_по_ссылке_заводит_сессию(db):
    """Переход по ссылке из письма — и человек внутри."""
    user, token = access.grant_access(db, email="a@b.ru", name="А",
                                      tariff="song", consents=CONSENTS)
    session_token = access.redeem_login_token(db, token)

    assert session_token, "сессия выдана"
    assert access.user_by_session(db, session_token).id == user.id


def test_ссылка_одноразовая(db):
    """Переслал ссылку другу — второй раз она не сработает."""
    _, token = access.grant_access(db, email="a@b.ru", name="А",
                                   tariff="song", consents=CONSENTS)
    assert access.redeem_login_token(db, token) is not None
    assert access.redeem_login_token(db, token) is None, "второй раз — отказ"


def test_просроченная_ссылка_не_пускает(db):
    """Письмо нашли через месяц — ссылка уже мертва."""
    _, token = access.grant_access(db, email="a@b.ru", name="А",
                                   tariff="song", consents=CONSENTS)
    row = db.query(LoginToken).one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()

    assert access.redeem_login_token(db, token) is None


def test_чужой_токен_не_пускает(db):
    """Подбор наугад ничего не даёт."""
    access.grant_access(db, email="a@b.ru", name="А", tariff="song",
                        consents=CONSENTS)
    assert access.redeem_login_token(db, "выдуманный-токен") is None
    assert access.user_by_session(db, "выдуманная-сессия") is None


def test_без_согласия_на_пд_доступ_не_выдаётся(db):
    """152-ФЗ: нет согласия — нет обработки. Отказываем до создания строк."""
    with pytest.raises(ValueError):
        access.grant_access(db, email="a@b.ru", name="А", tariff="song",
                            consents={"oferta": True, "pd": False,
                                      "cross_border": True})
    assert db.query(User).count() == 0, "ничего не создано"


def test_протухшая_сессия_не_пускает(db):
    """Сессия живёт 90 дней, потом просит войти заново."""
    _, token = access.grant_access(db, email="a@b.ru", name="А",
                                   tariff="song", consents=CONSENTS)
    session_token = access.redeem_login_token(db, token)
    row = db.query(UserSession).one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()

    assert access.user_by_session(db, session_token) is None


def test_доступ_владельца_не_истекает_и_с_большой_квотой(db):
    """Тариф owner — для Михаила: пользоваться студией и показывать её.

    Общий код (CLIP_INVITE_CODE) не годится: фронт умеет слать его
    только на экране клипа, а песни о нём не знают — владелец упёрся бы
    в 401 на первом шаге.
    """
    user, _ = access.grant_access(db, email="владелец@studio", name="Михаил",
                                  tariff="owner", consents=CONSENTS)
    sub = db.get(Subscriber, user.subscriber_id)

    assert sub.expires_at is None, "подписка владельца не истекает"
    assert sub.songs_limit >= 999 and sub.clips_limit >= 999
    assert sub.is_active


def test_ссылка_гасится_атомарно_при_гонке(db):
    """Два параллельных перехода: второй не получает сессию.

    Гонка воспроизводится устаревшим чтением: сессия A уже держит строку
    токена «не использован», а параллельный переход B успел её погасить.
    Проверка «used_at пуст» в памяти A этого не видит — видит только
    условный UPDATE … WHERE used_at IS NULL.
    """
    from sqlalchemy.orm import sessionmaker
    _, token = access.grant_access(db, email="a@b.ru", name="А",
                                   tariff="song", consents=CONSENTS)
    other = sessionmaker(bind=db.get_bind(), expire_on_commit=False)()
    # A прочитал строку до гонки (ссылка держит объект в карте сессии).
    прочитано = other.query(LoginToken).one()
    assert access.redeem_login_token(db, token) is not None  # B успел
    assert access.redeem_login_token(other, token) is None, \
        "по одной ссылке выданы две сессии"
    assert db.query(UserSession).count() == 1
    del прочитано
