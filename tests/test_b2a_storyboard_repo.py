import uuid
from unittest.mock import MagicMock

from backend.db.models import Storyboard
from backend.agents.content.factory import storyboard_repo as repo
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def test_storyboard_columns():
    cols = set(Storyboard.__table__.columns.keys())
    assert {"id", "created_at", "niche", "topic", "plan_id", "video_provider",
            "subtitles_enabled", "brief", "scene_prompts", "status",
            "draft_id"} <= cols
    assert Storyboard.__tablename__ == "storyboards"


def _brief():
    hero = HeroProfile(name="Иван", appearance="мужчина 40 лет в синей робе, борода",
                       voice_desc="низкий", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="сервис",
                      style_preset="cinematic", cast=[hero],
                      scenes=[Scene(index=0, visual_desc="v", motion="m",
                              shot_type="общий", duration_sec=2.0,
                              cast_in_scene=["мастер"])])


def _factory(row=None):
    """Фабрика: add/commit заглушки; execute().scalars().first() → row."""
    def _f():
        s = MagicMock()
        s.execute.return_value.scalars.return_value.first.return_value = row
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def test_save_storyboard_returns_id():
    sid = repo.save_storyboard(
        session_factory=_factory(), niche="sto", topic="ТО", plan_id=None,
        video_provider="veo", subtitles_enabled=True,
        brief=_brief(), scene_prompts=[{"index": 0, "provider_prompt": "p"}])
    assert isinstance(sid, str) and uuid.UUID(sid)  # валидный UUID-строка


def test_load_approved_none_when_empty():
    out = repo.load_approved(session_factory=_factory(row=None), niche="sto")
    assert out is None


def test_load_approved_roundtrips_brief():
    row = Storyboard(niche="sto", topic="ТО", plan_id=None, video_provider="veo",
                     subtitles_enabled=True, brief=_brief().model_dump(),
                     scene_prompts=[{"index": 0, "provider_prompt": "p"}],
                     status="approved")
    row.id = uuid.uuid4()
    out = repo.load_approved(session_factory=_factory(row=row), niche="sto")
    assert out["niche"] == "sto"
    assert out["video_provider"] == "veo"
    assert isinstance(out["brief"], VideoBrief)          # восстановлен тип
    assert out["brief"].scenes[0].cast_in_scene == ["мастер"]
    assert row.status == "in_production"                 # переведён
