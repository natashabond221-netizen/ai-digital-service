import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.pool import StaticPool

from backend.db.models import SongDraft, SongJob
from backend.db.session import Base
from backend.main import app


def _mem_session():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    from backend.db import session as sm
    return sm.sessionmaker(bind=engine, expire_on_commit=False)()


def test_song_draft_and_job_persist():
    s = _mem_session()
    d = SongDraft(event="день рождения", genre="pop",
                  heroes=[{"name": "Анна", "surname": "", "bio": "горы"}],
                  guests=[{"name": "Пётр", "audio_path": "/m/p.mp3", "transcript": "ура"}])
    s.add(d); s.commit()
    assert d.id and d.status == "draft"
    j = SongJob(status="running", draft_id=d.id, stage="lyrics")
    s.add(j); s.commit()
    assert j.id and j.status == "running"


@pytest.fixture()
def client(monkeypatch):
    """Строит TestClient с SQLite in-memory и подменяет SessionLocal."""
    from backend.db import session as sm

    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    # Генерация песни закрыта: пускает либо сессия оплатившего, либо общий
    # код (для своих и демо). Здесь проверяется сама ручка, а не допуск, —
    # входим общим кодом, как это делает Михаил.
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    from tests.conftest import впустить
    return впустить(TestClient(app), Session_)


def test_post_lyrics_creates_draft_and_returns_text(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "[chorus] ура"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "heroes": [{"name": "Анна", "bio": "горы"}],
            "guests": [], "theme": "счастья", "genre": "pop"})
    assert r.status_code == 200
    body = r.json()
    assert body["draft_id"] and "[chorus]" in body["lyrics"]

    r2 = client.get(f"/studio/song/{body['draft_id']}")
    assert r2.status_code == 200 and r2.json()["genre"] == "pop"


def test_post_lyrics_theme_audio_path_roundtrip(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "[chorus] ура"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "heroes": [{"name": "Анна", "bio": "горы"}],
            "guests": [], "theme": "счастья",
            "theme_audio_path": "/media/song_voice/x.mp3", "genre": "pop"})
    assert r.status_code == 200
    draft_id = r.json()["draft_id"]

    r2 = client.get(f"/studio/song/{draft_id}")
    assert r2.status_code == 200
    assert r2.json()["theme_audio_path"] == "/media/song_voice/x.mp3"


def test_lyrics_requires_event_and_genre_and_hero(client):
    # пустой event → 422
    r = client.post("/studio/song/lyrics", json={
        "event": "", "heroes": [{"name": "Анна"}], "genre": "pop"})
    assert r.status_code == 422
    # нет героев → 422
    r2 = client.post("/studio/song/lyrics", json={
        "event": "ДР", "heroes": [], "genre": "pop"})
    assert r2.status_code == 422
    # герои есть, но у всех имя пустое/пробельное → 422 (field_validator _heroes_named)
    r3 = client.post("/studio/song/lyrics", json={
        "event": "ДР", "heroes": [{"name": ""}, {"name": "   "}], "genre": "pop"})
    assert r3.status_code == 422


def test_post_lyrics_llm_down_returns_503(client):
    from backend.core.llm_router import LLMChainExhaustedError

    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(side_effect=LLMChainExhaustedError("content", "all down"))):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "heroes": [{"name": "Анна", "bio": "горы"}],
            "guests": [], "theme": "счастья", "genre": "pop"})
    assert r.status_code == 503


def test_get_draft_not_found_returns_404(client):
    r = client.get(f"/studio/song/{uuid.uuid4()}")
    assert r.status_code == 404


def test_get_draft_invalid_id_returns_404(client):
    r = client.get("/studio/song/not-a-uuid")
    assert r.status_code == 404


def test_post_generate_starts_job_and_returns_job_id(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "[chorus] ура"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "heroes": [{"name": "Анна", "bio": "горы"}],
            "guests": [], "theme": "счастья", "genre": "pop"})
    draft_id = r.json()["draft_id"]

    with patch("backend.api.studio.run_song_job", new=AsyncMock(return_value=None)):
        r2 = client.post(f"/studio/song/{draft_id}/generate?invite=letmein", json={})
    assert r2.status_code == 200
    assert r2.json()["job_id"]


def test_post_generate_overrides_lyrics_when_provided(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "[chorus] ура"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "heroes": [{"name": "Анна", "bio": "горы"}],
            "guests": [], "theme": "счастья", "genre": "pop"})
    draft_id = r.json()["draft_id"]

    with patch("backend.api.studio.run_song_job", new=AsyncMock(return_value=None)):
        r2 = client.post(f"/studio/song/{draft_id}/generate?invite=letmein",
                         json={"lyrics": "[verse] правленый текст"})
    assert r2.status_code == 200

    r3 = client.get(f"/studio/song/{draft_id}")
    assert r3.json()["lyrics"] == "[verse] правленый текст"


def test_post_generate_draft_not_found_returns_404(client):
    with patch("backend.api.studio.run_song_job", new=AsyncMock(return_value=None)):
        r = client.post(f"/studio/song/{uuid.uuid4()}/generate?invite=letmein", json={})
    assert r.status_code == 404


def test_post_stt_converts_and_returns_transcript(client, tmp_path):
    from pathlib import Path
    out = tmp_path / "conv.mp3"
    out.write_bytes(b"mp3")
    with patch("backend.api.studio._to_mp3", return_value=out), \
         patch("backend.api.studio.transcribe", return_value="привет мир"):
        r = client.post("/studio/stt",
                        files={"file": ("voice.webm", b"webm-bytes", "audio/webm")})
    assert r.status_code == 200
    body = r.json()
    assert body["transcript"] == "привет мир"
    assert body["audio_path"].endswith(".mp3")


def test_post_stt_graceful_none_transcript(client, tmp_path):
    from pathlib import Path
    out = tmp_path / "conv.mp3"; out.write_bytes(b"mp3")
    with patch("backend.api.studio._to_mp3", return_value=out), \
         patch("backend.api.studio.transcribe", return_value=None):
        r = client.post("/studio/stt",
                        files={"file": ("voice.webm", b"webm-bytes", "audio/webm")})
    assert r.status_code == 200
    assert r.json()["transcript"] is None


def test_post_stt_ffmpeg_failure_returns_none(client):
    with patch("backend.api.studio._to_mp3", side_effect=RuntimeError("ffmpeg fail")):
        r = client.post("/studio/stt",
                        files={"file": ("voice.webm", b"bad", "audio/webm")})
    assert r.status_code == 200
    assert r.json()["transcript"] is None
    assert r.json()["audio_path"] == ""


def test_events_stream_reports_stage(client):
    # создаём draft+job напрямую в той же БД, что у client
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event="ДР", genre="pop", heroes=[], guests=[]); s.add(d); s.commit()
    j = SongJob(status="done", draft_id=d.id, stage="done", track_path="/m/a.mp3")
    s.add(j); s.commit()
    r = client.get(f"/studio/song/{d.id}/events")
    assert r.status_code == 200
    assert "done" in r.text     # терминальный статус попал в поток


def test_events_stream_invalid_draft_id_returns_404(client):
    r = client.get("/studio/song/not-a-uuid/events")
    assert r.status_code == 404


def test_expire_all_sees_status_written_by_other_session(client):
    """Регрессия: без db.expire_all() долгоживущая SSE-сессия не видит
    статус job, записанный ОТДЕЛЬНОЙ сессией (как это делает run_song_job).
    SQLAlchemy держит identity-map/snapshot — повторный select теми же
    объектами возвращает закэшированные данные, пока сессию не «протухнуть»
    через expire_all(). Тест воспроизводит корень бага на уровне сессий,
    без риска зависнуть на реальном SSE-поллинге."""
    from backend.db import session as sm

    long_lived = sm.SessionLocal()  # аналог сессии из Depends(get_db) в song_events
    d = SongDraft(event="ДР", genre="pop", heroes=[], guests=[])
    long_lived.add(d); long_lived.commit()
    j = SongJob(status="running", draft_id=d.id, stage="suno")
    long_lived.add(j); long_lived.commit()
    jid = j.id

    def read_status():
        return long_lived.execute(
            select(SongJob).where(SongJob.id == jid)).scalars().first().status

    assert read_status() == "running"

    # ОТДЕЛЬНАЯ сессия (аналог run_song_job) переводит job в done
    other = sm.SessionLocal()
    other.execute(update(SongJob).where(SongJob.id == jid).values(
        status="done", stage="done"))
    other.commit()
    other.close()

    # Без expire_all() долгоживущая сессия всё ещё видит устаревший снапшот
    assert read_status() == "running"

    # db.expire_all() — фикс из song_events: сбрасывает снапшот
    long_lived.expire_all()
    assert read_status() == "done"
    long_lived.close()


def test_lyrics_accepts_hero_and_guest_new_fields(client):
    from unittest.mock import AsyncMock, patch
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "ok"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР",
            "heroes": [{"name": "Анна", "traits": "добрая",
                        "habits": "варит плов", "phrase": "всё будет хорошо"}],
            "guests": [{"name": "Пётр", "role": "друг", "wish": "счастья тебе"}],
            "theme": "", "genre": "pop"})
    assert r.status_code == 200
    body = r.json()
    d = client.get(f"/studio/song/{body['draft_id']}").json()
    assert d["heroes"][0]["traits"] == "добрая"
    assert d["heroes"][0]["habits"] == "варит плов"
    assert d["heroes"][0]["phrase"] == "всё будет хорошо"
    assert d["guests"][0]["role"] == "друг"
    assert d["guests"][0]["wish"] == "счастья тебе"


# --- Task 2: валидация вокала (enum) + feeling + model_validator герой|feeling ---


def test_lyrics_in_rejects_no_heroes_no_feeling(client):
    r = client.post("/studio/song/lyrics", json={
        "event": "Свадьба", "genre": "pop", "heroes": [], "guests": [],
        "theme": "", "mood": "", "about": "", "special": ""})
    assert r.status_code == 422


def test_lyrics_in_accepts_feeling_without_heroes(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "текст", "title": "Мой город"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "Своя песня", "genre": "pop", "heroes": [], "guests": [],
            "mood": "радость", "about": "про город", "special": ""})
    assert r.status_code == 200


def test_lyrics_in_rejects_bad_vocal_gender(client):
    r = client.post("/studio/song/lyrics", json={
        "event": "Свадьба", "genre": "pop",
        "heroes": [{"name": "Аня"}], "vocal_gender": "hacker"})
    assert r.status_code == 422


def test_lyrics_in_rejects_overlong_about(client):
    r = client.post("/studio/song/lyrics", json={
        "event": "Своя песня", "genre": "pop", "heroes": [],
        "about": "x" * 501})
    assert r.status_code == 422


# --- Task 4: create_lyrics persist title/feeling/vocal + own_lyrics + фолбэк title ---


def test_create_lyrics_persists_title(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "строка песни", "title": "Мой город"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "Своя песня", "genre": "pop", "heroes": [], "about": "город"})
    assert r.status_code == 200
    assert r.json()["title"] == "Мой город"
    d = client.get(f"/studio/song/{r.json()['draft_id']}").json()
    assert d["title"] == "Мой город"


def test_create_lyrics_persists_feeling_and_vocal(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "x", "title": "T"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "Своя песня", "genre": "pop", "heroes": [],
            "mood": "радость", "about": "город", "special": "снег",
            "vocal_gender": "f", "vocal_timbre": "smooth"})
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = s.get(SongDraft, uuid.UUID(r.json()["draft_id"]))
    assert d.mood == "радость" and d.about == "город" and d.special == "снег"
    assert d.vocal_gender == "f" and d.vocal_timbre == "smooth"
    s.close()


def test_own_lyrics_creates_draft_without_llm(client):
    called = {"n": 0}

    async def _spy(payload, *, router):
        called["n"] += 1
        return {"lyrics": "LLM", "title": "LLM"}

    with patch("backend.api.studio.song_lyrics_node", new=_spy):
        r = client.post("/studio/song/lyrics", json={
            "event": "Свадьба", "genre": "pop", "heroes": [{"name": "Аня"}],
            "own_lyrics": True, "lyrics": "Моя первая строка\nвторая строка"})
    assert r.status_code == 200
    assert called["n"] == 0                       # LLM НЕ звался
    d = client.get(f"/studio/song/{r.json()['draft_id']}").json()
    assert d["lyrics"] == "Моя первая строка\nвторая строка"
    assert d["title"] == "Моя первая строка"      # фолбэк по первой строке


def test_generate_sets_title_from_own_lyrics(client):
    # draft без title → своя лирика в /generate → title по первой строке
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "x", "title": ""})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "genre": "pop", "heroes": [{"name": "Аня"}]})
    draft_id = r.json()["draft_id"]
    with patch("backend.api.studio.run_song_job", new=AsyncMock(return_value=None)):
        r2 = client.post(f"/studio/song/{draft_id}/generate?invite=letmein",
                         json={"lyrics": "Первая строка моей песни\nвторая"})
    assert r2.status_code == 200
    d = client.get(f"/studio/song/{draft_id}").json()
    assert d["title"] == "Первая строка моей песни"


# --- Task 7: идемпотентность /generate + get_draft track_path_2 ---


def _make_draft_via_api(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "x", "title": "T"})):
        r = client.post("/studio/song/lyrics", json={
            "event": "ДР", "genre": "pop", "heroes": [{"name": "Аня"}]})
    return r.json()["draft_id"]


def test_generate_idempotent(client):
    draft_id = _make_draft_via_api(client)
    with patch("backend.api.studio.run_song_job", new=AsyncMock(return_value=None)):
        r1 = client.post(f"/studio/song/{draft_id}/generate?invite=letmein", json={})
        r2 = client.post(f"/studio/song/{draft_id}/generate?invite=letmein", json={})
    assert r1.json()["job_id"] == r2.json()["job_id"]  # один job
    from backend.db import session as sm
    s = sm.SessionLocal()
    jobs = s.query(SongJob).filter_by(draft_id=uuid.UUID(draft_id)).count()
    assert jobs == 1
    s.close()


def test_get_draft_includes_track_path_2(client):
    draft_id = _make_draft_via_api(client)
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = s.get(SongDraft, uuid.UUID(draft_id))
    d.track_path_2 = "/media/song/2.mp3"
    s.commit(); s.close()
    body = client.get(f"/studio/song/{draft_id}").json()
    assert body["track_path_2"] == "/media/song/2.mp3"


# --- Task 8: GET /studio/songs — история (whitelist, лимит, uuid) ---


def _insert_draft(client, **kw):
    """Создаёт SongDraft напрямую в БД client-а, возвращает id."""
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event=kw.get("event", "ДР"), genre=kw.get("genre", "pop"),
                  heroes=kw.get("heroes", []), guests=kw.get("guests", []),
                  title=kw.get("title"), lyrics=kw.get("lyrics"))
    s.add(d); s.commit()
    did = str(d.id)
    s.close()
    return did


def test_songs_whitelist_no_pii(client):
    did = _insert_draft(client, title="T",
                        heroes=[{"name": "Аня"}], guests=[{"name": "Гость"}],
                        lyrics="секретный текст")
    body = client.get(f"/studio/songs?ids={did}").json()
    assert len(body) == 1
    assert body[0]["title"] == "T"
    assert "heroes" not in body[0]
    assert "guests" not in body[0]
    assert "lyrics" not in body[0]


def test_songs_limit_50(client):
    ids = ",".join(str(uuid.uuid4()) for _ in range(51))
    r = client.get(f"/studio/songs?ids={ids}")
    assert r.status_code == 400


def test_songs_skips_bad_uuid(client):
    did = _insert_draft(client)
    r = client.get(f"/studio/songs?ids=not-a-uuid,{did}")
    assert r.status_code == 200
    assert len(r.json()) == 1


def test_songs_empty_ids(client):
    r = client.get("/studio/songs?ids=")
    assert r.status_code == 200
    assert r.json() == []


# --- Факты: список коротких строк в LyricsIn ---


def test_lyrics_in_accepts_facts(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "x", "title": "T"})) as spy:
        r = client.post("/studio/song/lyrics", json={
            "event": "Свадьба", "genre": "pop", "heroes": [{"name": "Аня"}],
            "facts": ["познакомились на Алтае", "собака Байкал"]})
    assert r.status_code == 200
    assert spy.await_args.args[0]["facts"] == ["познакомились на Алтае", "собака Байкал"]


def test_lyrics_in_facts_optional(client):
    with patch("backend.api.studio.song_lyrics_node",
               new=AsyncMock(return_value={"lyrics": "x", "title": "T"})) as spy:
        r = client.post("/studio/song/lyrics", json={
            "event": "Свадьба", "genre": "pop", "heroes": [{"name": "Аня"}]})
    assert r.status_code == 200
    assert spy.await_args.args[0]["facts"] == []


def test_lyrics_in_rejects_overlong_fact(client):
    r = client.post("/studio/song/lyrics", json={
        "event": "Свадьба", "genre": "pop", "heroes": [{"name": "Аня"}],
        "facts": ["x" * 121]})
    assert r.status_code == 422


def test_lyrics_in_rejects_too_many_facts(client):
    r = client.post("/studio/song/lyrics", json={
        "event": "Свадьба", "genre": "pop", "heroes": [{"name": "Аня"}],
        "facts": ["факт"] * 8})
    assert r.status_code == 422
