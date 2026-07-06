"""Tests for ProductionState + prompt builders (cast, director, retry feedback)."""
from backend.agents.content.factory.hero_prompts import build_cast_prompt, CAST_SYSTEM_PROMPT
from backend.agents.content.factory.director_prompts import (
    build_director_prompt, build_retry_feedback, DIRECTOR_SYSTEM_PROMPT,
)
from backend.agents.content.factory.schemas import HeroProfile


def _cast():
    return [HeroProfile(name="Иван", appearance="мужчина 40, синяя роба",
                        voice_desc="низкий", role="мастер"),
            HeroProfile(name="Пётр", appearance="парень 25, футболка",
                        voice_desc="звонкий", role="клиент")]


def test_cast_prompt_mentions_niche_and_count():
    p = build_cast_prompt("sto")
    assert "sto" in p
    assert "2" in p and "4" in p  # труппа 2-4 персонажа
    assert isinstance(CAST_SYSTEM_PROMPT, str) and CAST_SYSTEM_PROMPT


def test_director_prompt_lists_cast_roles():
    p = build_director_prompt("sto", "агент-напоминалка", _cast(), subtitles_enabled=True)
    assert "мастер" in p and "клиент" in p
    assert "агент-напоминалка" in p
    assert isinstance(DIRECTOR_SYSTEM_PROMPT, str) and DIRECTOR_SYSTEM_PROMPT


def test_retry_feedback_includes_errors():
    fb = build_retry_feedback(["сцена 0: роль 'приёмщик' отсутствует в касте"])
    assert "приёмщик" in fb
    assert "исправ" in fb.lower()  # инструкция исправить
