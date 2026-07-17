# tests/test_song_job.py
import asyncio
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import media_clients as mc
from backend.db.models import SongDraft, SongJob
from backend.db.session import Base


def test_generate_song_suno_custom_mode_body():
    """generate_song_suno шлёт customMode=True, instrumental=False, lyrics/style/title."""
    captured = {}

    class _Resp:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"taskId": "t1"}}

    class _RecResp:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"status": "SUCCESS",
                             "response": {"sunoData": [{"audioUrl": "http://x/a.mp3"}]}}}

    class _Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None):
            captured["body"] = json
            return _Resp()
        async def get(self, url, params=None):
            return _RecResp()

    with patch.object(mc, "_client", lambda: _Client()):
        urls = asyncio.run(mc.generate_song_suno(
            lyrics="[verse] привет", style="pop, energetic", title="ДР",
            callback_url="http://cb", model="V4", max_wait=5, poll_interval=0))
    assert urls == ["http://x/a.mp3"]
    assert captured["body"]["customMode"] is True
    assert captured["body"]["instrumental"] is False
    assert captured["body"]["prompt"] == "[verse] привет"
    assert captured["body"]["style"] == "pop, energetic"
    assert captured["body"]["title"] == "ДР"


def _fake_suno_client(record_response: dict):
    """Строит фейковый httpx-клиент Suno с заданным record-ответом (GET)."""
    captured = {}

    class _Resp:
        def raise_for_status(self): pass
        def json(self): return {"data": {"taskId": "t1"}}

    class _RecResp:
        def raise_for_status(self): pass
        def json(self): return record_response

    class _Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None):
            captured["body"] = json
            return _Resp()
        async def get(self, url, params=None):
            return _RecResp()

    return _Client, captured


def test_generate_song_suno_returns_two():
    _Client, _ = _fake_suno_client(
        {"data": {"status": "SUCCESS", "response": {"sunoData": [
            {"audioUrl": "http://a/1.mp3"}, {"audioUrl": "http://a/2.mp3"}]}}})
    with patch.object(mc, "_client", lambda: _Client()):
        urls = asyncio.run(mc.generate_song_suno(
            lyrics="x", style="pop", title="T", callback_url="cb",
            model="V5", max_wait=5, poll_interval=0))
    assert urls == ["http://a/1.mp3", "http://a/2.mp3"]


def test_generate_song_suno_single_ok():
    _Client, _ = _fake_suno_client(
        {"data": {"status": "SUCCESS", "response": {"sunoData": [
            {"audioUrl": "http://a/1.mp3"}]}}})
    with patch.object(mc, "_client", lambda: _Client()):
        urls = asyncio.run(mc.generate_song_suno(
            lyrics="x", style="pop", title="T", callback_url="cb",
            model="V5", max_wait=5, poll_interval=0))
    assert urls == ["http://a/1.mp3"]  # без IndexError на items[1]


def test_generate_song_suno_sends_vocal_gender():
    _Client, captured = _fake_suno_client(
        {"data": {"status": "SUCCESS", "response": {"sunoData": [
            {"audioUrl": "http://a/1.mp3"}]}}})
    with patch.object(mc, "_client", lambda: _Client()):
        asyncio.run(mc.generate_song_suno(
            lyrics="x", style="pop", title="T", callback_url="cb",
            model="V5", max_wait=5, poll_interval=0, vocal_gender="f"))
    assert captured["body"]["vocalGender"] == "f"


def _factory():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    from backend.db import session as sm
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    return Session_


def test_song_job_lifecycle_done():
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()

    def fac():
        return Session_()

    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="[verse] x",
                  heroes=[], guests=[])
    s.add(d); s.commit()
    draft_id = str(d.id)

    jid = sj.create_song_job(draft_id, session_factory=fac)
    with patch.object(sj, "generate_song_suno", new=AsyncMock(return_value=["http://x/a.mp3"])), \
         patch.object(sj, "_download_track", new=AsyncMock(return_value="/media/song/a.mp3")), \
         patch.object(sj, "song_tagger_node",
                      new=AsyncMock(return_value={"tagged_lyrics": "[verse] x"})):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))

    s2 = fac()
    job = s2.get(SongJob, __import__("uuid").UUID(jid))
    assert job.status == "done"
    assert job.track_path == "/media/song/a.mp3"
    draft = s2.get(SongDraft, __import__("uuid").UUID(draft_id))
    assert draft.track_path == "/media/song/a.mp3"


def test_song_job_lifecycle_failed_keeps_lyrics():
    """Suno падает → status=failed, lyrics в draft НЕ теряется."""
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()

    def fac():
        return Session_()

    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="[verse] x",
                  heroes=[], guests=[])
    s.add(d); s.commit()
    draft_id = str(d.id)

    jid = sj.create_song_job(draft_id, session_factory=fac)

    async def _raise(**k):
        raise sj.MediaClientError("suno boom")

    with patch.object(sj, "song_tagger_node",
                      new=AsyncMock(return_value={"tagged_lyrics": "[verse] x"})), \
         patch.object(sj, "generate_song_suno", side_effect=_raise):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))

    s2 = fac()
    job = s2.get(SongJob, __import__("uuid").UUID(jid))
    assert job.status == "failed"
    assert job.stage == "failed"
    assert job.error_msg
    draft = s2.get(SongDraft, __import__("uuid").UUID(draft_id))
    assert draft.lyrics == "[verse] x"
    assert draft.track_path is None


def test_song_job_tagger_fallback_uses_clean_lyrics():
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()
    def fac(): return Session_()
    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="чистый текст", heroes=[], guests=[])
    s.add(d); s.commit()
    draft_id = str(d.id)
    jid = sj.create_song_job(draft_id, session_factory=fac)

    captured = {}
    async def _suno(**kw):
        captured["lyrics"] = kw["lyrics"]
        return ["http://x/a.mp3"]
    async def _tagger_boom(*a, **k):
        raise RuntimeError("tagger LLM down")

    with patch.object(sj, "song_tagger_node", side_effect=_tagger_boom), \
         patch.object(sj, "generate_song_suno", side_effect=_suno), \
         patch.object(sj, "_download_track", new=AsyncMock(return_value="/m/a.mp3")):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))

    # фолбэк: в Suno ушёл ЧИСТЫЙ текст, job дошёл до done
    assert captured["lyrics"] == "чистый текст"
    s2 = fac()
    job = s2.get(SongJob, __import__("uuid").UUID(jid))
    assert job.status == "done"


# --- Task 6: два трека (partial-safe) + вокал/тембр в style ---


def test_run_song_job_second_download_fails_gracefully():
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()
    def fac(): return Session_()
    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="[verse] x", heroes=[], guests=[])
    s.add(d); s.commit()
    draft_id = str(d.id)
    jid = sj.create_song_job(draft_id, session_factory=fac)

    calls = {"n": 0}
    async def _fake_dl(url):
        calls["n"] += 1
        if calls["n"] == 2:
            raise sj.MediaClientError("второй битый")
        return "/media/song/1.mp3"

    with patch.object(sj, "generate_song_suno",
                      new=AsyncMock(return_value=["http://a/1.mp3", "http://a/2.mp3"])), \
         patch.object(sj, "song_tagger_node",
                      new=AsyncMock(return_value={"tagged_lyrics": "[verse] x"})), \
         patch.object(sj, "_download_track", side_effect=_fake_dl):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))

    s2 = fac()
    draft = s2.get(SongDraft, __import__("uuid").UUID(draft_id))
    assert draft.track_path == "/media/song/1.mp3"   # первый цел
    assert draft.track_path_2 is None                # второй graceful
    job = s2.get(SongJob, __import__("uuid").UUID(jid))
    assert job.status == "done"                       # job не упал


def test_run_song_job_builds_style_with_vocal_timbre_and_mixed():
    from backend.agents.content.factory import song_job as sj
    Session_ = _factory()
    def fac(): return Session_()
    s = fac()
    d = SongDraft(event="ДР", genre="pop", lyrics="[verse] x", heroes=[], guests=[],
                  vocal_gender="mixed", vocal_timbre="deep")
    s.add(d); s.commit()
    draft_id = str(d.id)
    jid = sj.create_song_job(draft_id, session_factory=fac)

    captured = {}
    async def _suno(**kw):
        captured["style"] = kw["style"]
        captured["vocal_gender"] = kw.get("vocal_gender")
        return ["http://a/1.mp3"]

    with patch.object(sj, "generate_song_suno", side_effect=_suno), \
         patch.object(sj, "song_tagger_node",
                      new=AsyncMock(return_value={"tagged_lyrics": "[verse] x"})), \
         patch.object(sj, "_download_track", new=AsyncMock(return_value="/m/1.mp3")):
        asyncio.run(sj.run_song_job(jid, draft_id, session_factory=fac))

    assert "deep bass vocals" in captured["style"]              # тембр
    assert "duet, male and female vocals" in captured["style"]  # смешанный
    assert captured["vocal_gender"] == "mixed"
