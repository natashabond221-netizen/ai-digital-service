"""Все ручки Studio закрыты: сессия оплатившего либо общий код.

До этой правки проверку имела ОДНА ручка из девяти — `generate`.
Остальные держались исключительно на пароле nginx, и среди них те, что
тратят деньги: сочинение текста песни (LLM), разбор лица на фото,
распознавание речи, генерация обложки.

Это выяснилось 22.09 при попытке снять пароль, чтобы пустить покупателя:
снятие открыло бы платные вызовы всему интернету.
"""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.core import access
from backend.db.models import Base, SongDraft

КОД = "letmein"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.db import session as sm
    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)
    monkeypatch.setattr(sm, "get_session", Session_, raising=False)
    from backend.api import leads as leads_api, studio as studio_api
    from backend.main import app
    monkeypatch.setattr(studio_api, "SONG_PHOTO_DIR", tmp_path / "photo")

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[leads_api.get_db] = _db
    app.dependency_overrides[studio_api.get_db] = _db
    with TestClient(app) as c:
        c._session_factory = Session_
        yield c
    app.dependency_overrides.clear()


def _черновик(client) -> str:
    db = client._session_factory()
    try:
        d = SongDraft(event="день рождения", genre="поп")
        db.add(d)
        db.commit()
        return str(d.id)
    finally:
        db.close()


def _картинка() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (600, 600), "white").save(buf, format="JPEG")
    return buf.getvalue()


def _запросы(draft_id: str):
    """Все ручки Studio: (название, метод, адрес, чем слать)."""
    return [
        ("сочинение текста (LLM, платно)", "post", "/studio/song/lyrics",
         {"json": {"event": "ДР", "heroes": [{"name": "Анна", "bio": "горы"}],
                   "guests": [], "theme": "счастья", "genre": "pop"}}),
        ("чтение черновика (ПДн)", "get", f"/studio/song/{draft_id}", {}),
        ("список песен (ПДн)", "get", f"/studio/songs?ids={draft_id}", {}),
        ("поток событий", "get", f"/studio/song/{draft_id}/events", {}),
        ("распознавание речи (платно)", "post", "/studio/stt",
         {"files": {"file": ("a.webm", b"\x00\x01", "audio/webm")}}),
        ("загрузка фото (ПДн)", "post", "/studio/photo",
         {"files": {"file": ("a.jpg", _картинка(), "image/jpeg")}}),
        ("разбор лица (платно)", "post", "/studio/photo/portrait",
         {"json": {"photo_path": "нет.jpg", "photo_sig": "подпись",
                   "mood": "тёплое"}}),
        ("обложка (платно)", "post", f"/studio/song/{draft_id}/cover",
         {"json": {}}),
        # Конкурсы: LLM-вызов и чтение брифа с фактами о живых людях.
        ("сборка конкурсов (LLM)", "post", "/studio/contests",
         {"json": {"event": "birthday"}}),
        ("чтение программы (ПДн)", "get",
         "/studio/contests/00000000-0000-0000-0000-000000000000", {}),
        ("печатный лист программы (ПДн)", "get",
         "/studio/contests/00000000-0000-0000-0000-000000000000/pdf", {}),
        ("поздравления (LLM)", "post",
         "/studio/contests/00000000-0000-0000-0000-000000000000/toasts",
         {"json": {}}),
        ("чат-помощник (LLM)", "post", "/studio/contests/ask",
         {"json": {"messages": [{"role": "user", "content": "как быть?"}]}}),
    ]


def test_без_доступа_все_ручки_отбиваются(client):
    """Ни одна ручка не должна работать без сессии и без кода.

    401 везде: платные вызовы не жгут деньги, чужие черновики с именами
    и биографиями живых людей не читаются.
    """
    draft_id = _черновик(client)
    пропустили = []
    for имя, метод, адрес, kw in _запросы(draft_id):
        r = getattr(client, метод)(адрес, **kw)
        if r.status_code != 401:
            пропустили.append(f"{имя}: {метод.upper()} {адрес} → {r.status_code}")
    assert not пропустили, "пускают без доступа:\n" + "\n".join(пропустили)


def test_общий_код_пускает(client):
    """Свои и демо входят прежним кодом — их вход не сломан."""
    draft_id = _черновик(client)
    r = client.get(f"/studio/song/{draft_id}?invite={КОД}")
    assert r.status_code == 200


def test_сессия_пускает(client):
    """Покупатель ходит по cookie, кода он не знает."""
    db = client._session_factory()
    try:
        _, token = access.grant_access(
            db, email="a@b.ru", name="Иван", tariff="bundle",
            consents={"oferta": True, "pd": True, "cross_border": True})
    finally:
        db.close()
    cookie = client.get(f"/auth/enter?token={token}",
                        follow_redirects=False).cookies["studio_session"]
    draft_id = _черновик(client)

    r = client.get(f"/studio/song/{draft_id}",
                   cookies={"studio_session": cookie})
    assert r.status_code == 200


def test_доступ_проверяется_ДО_разбора_тела(client):
    """Кривое тело без доступа обязано давать 401, а не 422.

    Прод 24.09: `POST /studio/song/lyrics` с неполным телом отдавал 422 с
    текстом ошибки валидации. Значит FastAPI разбирал тело РАНЬШЕ, чем
    выполнялась проверка внутри функции, — посторонний видел устройство
    запроса и сообщения об ошибках.

    Проверка доступа должна стоять в зависимости, а она выполняется до
    разбора тела.
    """
    плохие = [
        ("post", "/studio/song/lyrics", {"json": {"событие": "мусор"}}),
        ("post", "/studio/stt", {}),
        ("post", "/studio/photo", {}),
        ("post", "/studio/photo/portrait", {"json": {}}),
    ]
    пропустили = []
    for метод, адрес, kw in плохие:
        r = getattr(client, метод)(адрес, **kw)
        if r.status_code != 401:
            пропустили.append(f"{метод.upper()} {адрес} → {r.status_code}")
    assert not пропустили, ("разбор тела случился раньше проверки доступа:\n"
                            + "\n".join(пропустили))
