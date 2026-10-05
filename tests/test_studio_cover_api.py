"""Эндпоинт обложки: идемпотентность, отказ на неготовой песне, размер.

Платных вызовов нет ни одного: KIE подменяется, картинку рисует Pillow.
"""
from __future__ import annotations

import io
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import SongDraft
from backend.db.session import Base
from backend.main import app


@pytest.fixture()
def client(monkeypatch):
    """TestClient на SQLite in-memory (как в test_studio_api)."""
    from backend.db import session as sm

    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    from tests.conftest import впустить
    return впустить(TestClient(app), Session_), Session_


def _draft(Session_, *, track: str | None = "/media/song/x.mp3") -> str:
    """Кладёт черновик песни, при желании уже с готовым треком."""
    s = Session_()
    d = SongDraft(event="день рождения", genre="pop", theme="про маму",
                  heroes=[{"name": "Анна"}], guests=[], track_path=track)
    s.add(d)
    s.commit()
    did = str(d.id)
    s.close()
    return did


def _png_bytes(side: int = 1536) -> bytes:
    """Картинка «от модели»."""
    buf = io.BytesIO()
    Image.new("RGB", (side, side), "teal").save(buf, format="PNG")
    return buf.getvalue()


class _Resp:
    """Ответ httpx с байтами картинки."""

    def __init__(self, content: bytes) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        return None


def _patched_kie(tmp_path, monkeypatch, raw: bytes | None = None):
    """Подменяет KIE и скачивание; обложки уводит в tmp_path."""
    from backend.api import studio as st

    monkeypatch.setattr(st, "COVER_DIR", tmp_path)
    monkeypatch.setenv("KIE_API_KEY", "test")

    http = AsyncMock()
    http.get = AsyncMock(return_value=_Resp(raw if raw is not None
                                            else _png_bytes()))
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=False)
    return (
        patch.object(st.KieClient, "create_and_wait",
                     new=AsyncMock(return_value=("http://kie/cover.png", "t1"))),
        patch.object(st.httpx, "AsyncClient", return_value=http),
    )


def test_cover_returns_square_jpeg(client, tmp_path, monkeypatch):
    """Обложка отдаётся квадратом и лежит на диске как JPG."""
    c, Session_ = client
    did = _draft(Session_)
    kie, http = _patched_kie(tmp_path, monkeypatch)
    with kie, http:
        r = c.post(f"/studio/song/{did}/cover", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["width"] == body["height"]
    with Image.open(body["cover_path"]) as img:
        assert img.format == "JPEG" and img.mode == "RGB"


def test_cover_is_not_paid_twice(client, tmp_path, monkeypatch):
    """Повторный заказ отдаёт УЖЕ оплаченную обложку и не ходит в KIE.

    Прогон стоит кредитов; вторая покупка того же файла — прямая потеря
    денег человека.
    """
    c, Session_ = client
    did = _draft(Session_)
    kie, http = _patched_kie(tmp_path, monkeypatch)
    with kie as kie_mock, http:
        first = c.post(f"/studio/song/{did}/cover", json={})
        second = c.post(f"/studio/song/{did}/cover", json={})
    assert first.status_code == second.status_code == 200
    assert kie_mock.await_count == 1, "за вторую обложку заплатили снова"
    assert second.json()["cost_credits"] == 0
    assert second.json()["cover_path"] == first.json()["cover_path"]


def test_cover_refuses_unfinished_song(client, tmp_path, monkeypatch):
    """Песни ещё нет — обложку не делаем и денег не тратим."""
    c, Session_ = client
    did = _draft(Session_, track=None)
    kie, http = _patched_kie(tmp_path, monkeypatch)
    with kie as kie_mock, http:
        r = c.post(f"/studio/song/{did}/cover", json={})
    assert r.status_code == 409
    assert kie_mock.await_count == 0


def test_cover_unknown_draft_is_404(client, tmp_path, monkeypatch):
    """Несуществующий черновик — 404, без обращения к модели."""
    c, _ = client
    kie, http = _patched_kie(tmp_path, monkeypatch)
    with kie as kie_mock, http:
        r = c.post("/studio/song/not-a-uuid/cover", json={})
    assert r.status_code == 404
    assert kie_mock.await_count == 0


def test_cover_reports_real_size(client, tmp_path, monkeypatch):
    """Размер в ответе — ФАКТИЧЕСКИЙ, апскейла нет.

    Задание прямо запрещает дотягивать маленькую выдачу до 3000: правила
    площадок ловят апскейл. Значит и врать о размере нельзя.
    """
    c, Session_ = client
    did = _draft(Session_)
    kie, http = _patched_kie(tmp_path, monkeypatch, raw=_png_bytes(900))
    with kie, http:
        r = c.post(f"/studio/song/{did}/cover", json={})
    assert r.status_code == 200
    assert r.json()["width"] == 900, "размер завышен — это апскейл"


def test_cover_survives_model_failure(client, tmp_path, monkeypatch):
    """Упавшая модель даёт 502, а не 500: сервис не падает от чужого сбоя."""
    c, Session_ = client
    did = _draft(Session_)
    from backend.api import studio as st

    monkeypatch.setattr(st, "COVER_DIR", tmp_path)
    monkeypatch.setenv("KIE_API_KEY", "test")
    with patch.object(st.KieClient, "create_and_wait",
                      new=AsyncMock(side_effect=RuntimeError("KIE упал"))):
        r = c.post(f"/studio/song/{did}/cover", json={})
    assert r.status_code == 502


def test_cover_text_is_optional_and_verbatim(client, tmp_path, monkeypatch):
    """Заказанный текст меняет картинку; без заказа обложка чистая."""
    c, Session_ = client
    plain_id = _draft(Session_)
    titled_id = _draft(Session_)
    kie, http = _patched_kie(tmp_path, monkeypatch)
    with kie, http:
        plain = c.post(f"/studio/song/{plain_id}/cover", json={})
        titled = c.post(f"/studio/song/{titled_id}/cover",
                        json={"title": "Мама", "artist": "Сергей"})
    assert plain.status_code == titled.status_code == 200
    from pathlib import Path
    assert (Path(plain.json()["cover_path"]).read_bytes()
            != Path(titled.json()["cover_path"]).read_bytes())


def test_cover_без_ключа_kie_503_а_не_500(client, tmp_path, monkeypatch):
    """Аудит 02.10.2026: os.environ["KIE_API_KEY"] без ключа давал 500."""
    c, Session_ = client
    did = _draft(Session_)
    from backend.api import studio as st
    monkeypatch.setattr(st, "COVER_DIR", tmp_path)
    monkeypatch.delenv("KIE_API_KEY", raising=False)
    r = c.post(f"/studio/song/{did}/cover", json={})
    assert r.status_code == 503
    s = Session_()
    from backend.db.models import SongDraft
    import uuid as _u
    assert s.get(SongDraft, _u.UUID(did)).cover_claimed_at is None, \
        "отказ без ключа не должен держать заявку"
