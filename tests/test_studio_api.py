import uuid
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import SongDraft, SongJob
from backend.db.session import Base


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
