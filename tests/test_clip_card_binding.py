"""Привязка «фото ↔ карточка» по стабильному card_id.

Пока фото грузились одним пакетом на экране клипа, порядковый `ord`
пересчитывался в момент отправки и держал связь. Теперь фото живёт в
карточке героя всё время, а карточку можно удалить — и `ord` перестаёт
быть надёжным идентификатором. Ключ раскадровки берётся из ПОЗИЦИИ
карточки в черновике, найденной по `card_id`.
"""
import uuid as _uuid

from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import clip_job as cj
from backend.db.models import Base, ClipPhoto, SongDraft


def _factory():
    """SQLite in-memory с внешними ключами."""
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    from backend.db import session as sm
    return sm.sessionmaker(bind=engine, expire_on_commit=False)


def _draft(fac, *, heroes: list, guests: list) -> str:
    """Черновик с заданными карточками героев и гостей."""
    s = fac()
    d = SongDraft(event="день рождения", genre="pop", lyrics="[verse]\nx\n",
                  heroes=heroes, guests=guests)
    s.add(d)
    s.commit()
    return str(d.id)


def _files(tmp_path, n: int) -> list[str]:
    """n настоящих файлов на диске — copyfile в create_clip_job не мокаем."""
    out = []
    for i in range(n):
        p = tmp_path / f"p{i}.jpg"
        p.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")
        out.append(str(p))
    return out


def test_card_id_written_to_clip_photo(tmp_path):
    """create_clip_job сохраняет card_id рядом с ролью и порядком."""
    Session_ = _factory()

    def fac():
        return Session_()

    did = _draft(fac, heroes=[{"card_id": "h-1", "name": "Сергей"}],
                 guests=[{"card_id": "g-1", "name": "Аня"}])
    paths = _files(tmp_path, 2)
    jid = cj.create_clip_job(
        did, contact="@m", contact_kind="telegram",
        photos=[(paths[0], "hero", 0, "h-1"), (paths[1], "guest", 0, "g-1")],
        session_factory=fac)

    rows = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
    ).scalars().all()
    assert {r.card_id for r in rows} == {"h-1", "g-1"}


def test_keys_follow_card_position_not_photo_ord(tmp_path):
    """Ключ раскадровки берётся из позиции карточки в черновике.

    Фото гостя приехало с `ord=0`, а его карточка в черновике вторая —
    ключ обязан быть `guest:1`, иначе имя из `_photo_names` (оно тоже по
    позиции карточки) сядет на чужое лицо.
    """
    Session_ = _factory()

    def fac():
        return Session_()

    did = _draft(fac, heroes=[{"card_id": "h-1", "name": "Сергей"}],
                 guests=[{"card_id": "g-A", "name": "Аня"},
                         {"card_id": "g-B", "name": "Борис"}])
    paths = _files(tmp_path, 1)
    jid = cj.create_clip_job(
        did, contact="@m", contact_kind="telegram",
        photos=[(paths[0], "guest", 0, "g-B")], session_factory=fac)

    rows = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
    ).scalars().all()
    keys = cj._photo_keys(rows, heroes=[{"card_id": "h-1", "name": "Сергей"}],
                          guests=[{"card_id": "g-A", "name": "Аня"},
                                  {"card_id": "g-B", "name": "Борис"}])
    assert set(keys) == {"guest:1"}, "Борис второй в списке — ключ guest:1"


def test_removing_middle_guest_keeps_faces_with_their_names(tmp_path):
    """ГЛАВНЫЙ РЕГРЕСС: удаление гостя из середины не переставляет лица.

    Аня, Борис, Вера — каждому своё фото. Аню удалили: карточки Бориса и
    Веры сдвинулись на позиции 0 и 1, а `ord` их фото остались 1 и 2.
    Фото обязано ехать за СВОЕЙ карточкой, а не за номером.
    """
    Session_ = _factory()

    def fac():
        return Session_()

    heroes = [{"card_id": "h-1", "name": "Сергей"}]
    # Черновик сохранён уже БЕЗ Ани: карточку удалили до создания песни.
    guests_after = [{"card_id": "g-B", "name": "Борис"},
                    {"card_id": "g-V", "name": "Вера"}]
    did = _draft(fac, heroes=heroes, guests=guests_after)

    paths = _files(tmp_path, 2)
    # ord пришли «старые» — так, как их пронумеровали ДО удаления Ани.
    jid = cj.create_clip_job(
        did, contact="@m", contact_kind="telegram",
        photos=[(paths[0], "guest", 1, "g-B"), (paths[1], "guest", 2, "g-V")],
        session_factory=fac)

    rows = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
    ).scalars().all()
    keys = cj._photo_keys(rows, heroes=heroes, guests=guests_after)
    by_card = {r.card_id: k for r, k in zip(rows, keys)}

    names = cj._photo_names(heroes, guests_after)
    assert names[by_card["g-B"]] == "Борис", "фото Бориса подписано Борисом"
    assert names[by_card["g-V"]] == "Вера", "фото Веры подписано Верой"


def test_old_job_without_card_id_falls_back_to_ord(tmp_path):
    """Старые задачи (card_id = NULL) собираются по ord, как раньше."""
    Session_ = _factory()

    def fac():
        return Session_()

    heroes = [{"name": "Сергей"}]
    guests = [{"name": "Аня"}, {"name": "Борис"}]
    did = _draft(fac, heroes=heroes, guests=guests)
    paths = _files(tmp_path, 2)
    jid = cj.create_clip_job(
        did, contact="@m", contact_kind="telegram",
        photos=[(paths[0], "guest", 0), (paths[1], "guest", 1)],
        session_factory=fac)

    rows = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
    ).scalars().all()
    assert all(r.card_id is None for r in rows)
    keys = cj._photo_keys(rows, heroes=heroes, guests=guests)
    assert sorted(keys) == ["guest:0", "guest:1"]


def test_unknown_card_id_falls_back_to_ord(tmp_path):
    """card_id, которого нет в черновике, не теряет фото — берём ord.

    Карточку могли удалить уже ПОСЛЕ загрузки фото: терять снимок молча
    хуже, чем поставить его по прежнему номеру.
    """
    Session_ = _factory()

    def fac():
        return Session_()

    heroes = [{"card_id": "h-1", "name": "Сергей"}]
    guests = [{"card_id": "g-A", "name": "Аня"}]
    did = _draft(fac, heroes=heroes, guests=guests)
    paths = _files(tmp_path, 1)
    jid = cj.create_clip_job(
        did, contact="@m", contact_kind="telegram",
        photos=[(paths[0], "guest", 0, "g-GONE")], session_factory=fac)

    rows = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
    ).scalars().all()
    assert cj._photo_keys(rows, heroes=heroes, guests=guests) == ["guest:0"]


def test_hero_name_follows_the_card_that_gave_the_photo(tmp_path):
    """Имя героя берётся у карточки, чьё фото поехало, а не у первой.

    Героев в черновике может быть несколько, а лицо в клипе одно: в клип
    отмечают того, кого хотят видеть. Имя обязано ехать за его карточкой,
    иначе «Сергей references @Image1» подпишет чужое лицо.
    """
    Session_ = _factory()

    def fac():
        return Session_()

    heroes = [{"card_id": "h-1", "name": "Сергей"},
              {"card_id": "h-2", "name": "Мария"}]
    did = _draft(fac, heroes=heroes, guests=[])
    paths = _files(tmp_path, 1)
    jid = cj.create_clip_job(
        did, contact="@m", contact_kind="telegram",
        photos=[(paths[0], "hero", 0, "h-2")], session_factory=fac)

    rows = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
    ).scalars().all()
    names = cj._photo_names(heroes, [], rows=rows)
    assert names["hero"] == "Мария"


def test_hero_name_falls_back_to_first_card_without_rows(tmp_path):
    """Без строк фото имя героя берётся у первой карточки, как раньше."""
    heroes = [{"card_id": "h-1", "name": "Сергей"},
              {"card_id": "h-2", "name": "Мария"}]
    assert cj._photo_names(heroes, [])["hero"] == "Сергей"
