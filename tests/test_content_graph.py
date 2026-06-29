# tests/test_content_graph.py
# Сквозные тесты графа через asyncio.run (паттерн проекта, без pytest-asyncio).
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content import graph


def _session_factory():
    """Фабрика синхронной сессии: COUNT(*)→0, .add/.commit — заглушки."""
    s = MagicMock()
    s.execute.return_value.scalar.return_value = 0
    cm = MagicMock()
    cm.__enter__.return_value = s
    cm.__exit__.return_value = None
    return cm


def test_happy_path_creates_draft(monkeypatch):
    router = AsyncMock()
    router.acomplete.return_value = "Готовый текст поста"
    client = AsyncMock()
    client.create_and_wait.return_value = ("https://cdn/x", "task-1")
    monkeypatch.setattr(graph.nodes, "_download", AsyncMock())
    out = asyncio.run(graph.run(
        trigger="auto", client=client, router=router,
        session_factory=_session_factory,
    ))
    assert out["draft_id"]
    assert out["post_text"] == "Готовый текст поста"
    assert out["video_status"] == "ok"
    assert out["kie_task_ids"]["video"] == "task-1"  # П3: аудит-id заполнен


def test_degraded_kie_down_still_creates_draft():
    from backend.services.kie_client import KieError
    router = AsyncMock()
    router.acomplete.return_value = "Текст всё равно есть"
    client = AsyncMock()
    client.create_and_wait.side_effect = KieError("kie fully down")
    out = asyncio.run(graph.run(
        trigger="auto", client=client, router=router,
        session_factory=_session_factory,
    ))
    assert out["draft_id"]
    assert out["post_text"] == "Текст всё равно есть"
    assert out["image_path"] is None
    assert out["video_status"] == "failed"
