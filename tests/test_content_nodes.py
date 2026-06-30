from backend.db.models import ContentDraft


def test_content_draft_model_fields():
    cols = set(ContentDraft.__table__.columns.keys())
    assert {"id", "rubric", "niche", "post_text", "image_path",
            "video_path", "video_status", "status", "errors",
            "kie_task_ids", "created_at"} <= cols
    assert ContentDraft.__tablename__ == "content_drafts"


from backend.agents.content.prompts import build_post_prompt, RUBRIC_BRIEF, SYSTEM_PROMPT


def test_build_post_prompt_mentions_rubric_and_niche():
    p = build_post_prompt("niche_pain", "seller")
    assert "seller" in p or "селлер" in p.lower()
    assert RUBRIC_BRIEF["niche_pain"] in p
    assert isinstance(SYSTEM_PROMPT, str) and len(SYSTEM_PROMPT) > 0


def test_build_post_prompt_all_pairs_no_keyerror():
    from backend.agents.content.config import RUBRICS, NICHES
    for r in RUBRICS:
        for n in NICHES:
            assert build_post_prompt(r, n)  # не бросает KeyError


# --- Тесты узлов графа (Task 7) ---
# Узлы generate_* асинхронные → зовём через asyncio.run (паттерн проекта).
# select_topic/persist_draft синхронные → зовём напрямую.
import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content import nodes
from backend.agents.content.state import ContentState
from backend.services.kie_client import KieError, KieTimeoutError


def _base_state(**over) -> dict:
    s = {
        "trigger": "auto", "forced_rubric": None, "forced_niche": None,
        "rubric": "niche_pain", "niche": "seller",
        "post_text": "текст", "image_path": None, "video_path": None,
        "video_status": "skipped", "draft_id": None, "errors": [],
        "kie_task_ids": {},
    }
    s.update(over)
    return s


def _session_factory_count(n: int):
    """Фабрика синхронной сессии: COUNT(*) → n; .add/.commit — заглушки."""
    def _factory():
        s = MagicMock()
        s.execute.return_value.scalar.return_value = n
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _factory


def test_generate_text_fatal_on_llm_failure():
    from backend.core.llm_router import LLMChainExhaustedError
    router = AsyncMock()
    router.acomplete.side_effect = LLMChainExhaustedError(
        task_type="content", last_error="down")
    with pytest.raises(LLMChainExhaustedError):
        asyncio.run(nodes.generate_text_node(_base_state(), router=router))


def test_generate_image_graceful_on_kie_error():
    client = AsyncMock()
    client.create_and_wait.side_effect = KieError("kie down")
    out = asyncio.run(nodes.generate_image_node(_base_state(), client=client))
    assert out["image_path"] is None
    assert out["errors"]  # ошибка записана


def test_generate_image_graceful_on_download_failure(monkeypatch):
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.png", "img-task-1")
    async def _boom(url, dest): raise OSError("disk full")
    monkeypatch.setattr(nodes, "_download", _boom)
    out = asyncio.run(nodes.generate_image_node(_base_state(), client=client))
    assert out["image_path"] is None
    assert out["errors"]


def test_generate_video_graceful_on_timeout():
    client = AsyncMock()
    client.create_and_wait.side_effect = KieTimeoutError("slow")
    out = asyncio.run(nodes.generate_video_node(_base_state(), client=client))
    assert out["video_status"] == "failed"
    assert out["errors"]


# П7: юнит-тесты синхронных узлов (раньше покрывались только сквозными)
def test_select_topic_auto_uses_rotation():
    out = nodes.select_topic_node(
        _base_state(trigger="auto"), session_factory=_session_factory_count(0))
    assert out == {"rubric": "agent_in_action", "niche": "sto"}


def test_select_topic_manual_uses_forced():
    out = nodes.select_topic_node(
        _base_state(trigger="manual", forced_rubric="meta_case", forced_niche="legal"),
        session_factory=_session_factory_count(99))
    assert out == {"rubric": "meta_case", "niche": "legal"}


def test_persist_draft_writes_and_returns_id():
    factory = _session_factory_count(0)
    out = nodes.persist_draft_node(
        _base_state(post_text="готово", video_status="ok"), session_factory=factory)
    assert out["draft_id"]  # uuid-строка


# --- Task 1: aspect_ratio параметр узлов ---
def test_generate_image_default_aspect_ratio_is_9_16():
    """Проверяет, что дефолт aspect_ratio=9:16 передается в KIE input."""
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.png", "tid")
    from unittest.mock import patch
    with patch.object(nodes, "_download", AsyncMock()):
        asyncio.run(nodes.generate_image_node(_base_state(), client=client))
    # без aspect_ratio → дефолт 9:16 в input
    called_input = client.create_and_wait.call_args.kwargs["input"]
    assert called_input["aspect_ratio"] == "9:16"


def test_generate_image_custom_aspect_ratio():
    """Проверяет, что custom aspect_ratio передается в KIE input."""
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.png", "tid")
    from unittest.mock import patch
    with patch.object(nodes, "_download", AsyncMock()):
        asyncio.run(nodes.generate_image_node(
            _base_state(), client=client, aspect_ratio="16:9"))
    called_input = client.create_and_wait.call_args.kwargs["input"]
    assert called_input["aspect_ratio"] == "16:9"


def test_generate_video_custom_aspect_ratio():
    """Проверяет, что custom aspect_ratio передается в KIE input для видео."""
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x.mp4", "tid")
    from unittest.mock import patch
    with patch.object(nodes, "_download", AsyncMock()):
        asyncio.run(nodes.generate_video_node(
            _base_state(), client=client, aspect_ratio="1:1"))
    called_input = client.create_and_wait.call_args.kwargs["input"]
    assert called_input["aspect_ratio"] == "1:1"
