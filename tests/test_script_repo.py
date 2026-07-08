"""Тесты персистентности content_scripts."""
from contextlib import contextmanager
from unittest.mock import MagicMock

from backend.agents.content.factory.script_repo import effective_script, save_scripts
from backend.agents.content.factory.script_schemas import Beat, Script


def test_content_script_model_columns():
    from backend.db.models import ContentScript
    cols = set(ContentScript.__table__.columns.keys())
    assert {"id", "mode", "topic", "script", "script_edited", "status",
            "variant_group", "lyrics_final", "track_url", "storyboard_id"} <= cols


def _fake_session_factory():
    store = {"added": []}

    @contextmanager
    def factory():
        s = MagicMock()
        s.add.side_effect = lambda o: store["added"].append(o)
        yield s

    factory.store = store
    return factory


def _script(mode="sales_reels"):
    return Script(mode=mode, topic="t", logline="l", tone="w", message="m",
                  pain="боль", beats=[Beat(index=i, purpose="p", action="a") for i in range(3)])


def test_save_scripts_writes_three_with_shared_group():
    sf = _fake_session_factory()
    vg, ids = save_scripts(session_factory=sf, mode="sales_reels", topic="t",
                           scripts=[_script(), _script(), _script()])
    assert len(ids) == 3
    assert len(sf.store["added"]) == 3
    groups = {o.variant_group for o in sf.store["added"]}
    assert len(groups) == 1  # общий variant_group


def test_effective_script_prefers_edited():
    base = Script(mode="sales_reels", topic="t", logline="orig", tone="w",
                  message="m", pain="p", beats=[Beat(index=0, purpose="p", action="a")])

    class Row:
        script = base.model_dump()
        script_edited = {**base.model_dump(), "logline": "правка"}

    assert effective_script(Row()).logline == "правка"


def test_effective_script_falls_back_to_script():
    base = Script(mode="sales_reels", topic="t", logline="orig", tone="w",
                  message="m", pain="p", beats=[Beat(index=0, purpose="p", action="a")])

    class Row:
        script = base.model_dump()
        script_edited = None

    assert effective_script(Row()).logline == "orig"
