"""Тесты QA-петли в GeneratorState."""
from backend.agents.content.factory.media_state import GeneratorState


def test_state_has_qa_fields():
    """TypedDict: проверяем, что ключи объявлены в аннотациях."""
    keys = GeneratorState.__annotations__
    assert "scene_scores" in keys
    assert "qa_retry_budget" in keys
    assert "retry_indices" in keys
    assert "scene_attempts" in keys
