"""Тесты интеграции Режиссёра со Script (Фаза C)."""
import asyncio
import json

from backend.agents.content.factory.director_prompts import build_director_prompt
from backend.agents.content.factory.schemas import HeroProfile
from backend.agents.content.factory.script_schemas import Beat, Script


def _cast():
    return [HeroProfile(name="Иван", appearance="крепкий мастер в синей робе, 40 лет, борода",
                        voice_desc="низкий", role="мастер")]


def test_prompt_without_script_is_backward_compatible():
    p = build_director_prompt("sto", "напоминания", _cast(), False)
    assert "напоминания" in p  # старое поведение сохранено


def test_prompt_with_script_injects_beats_and_message():
    sc = Script(mode="sales_reels", topic="напоминания", logline="AI снимает рутину",
                tone="тепло", message="доверь рутину агенту", pain="теряет клиентов",
                beats=[Beat(index=0, purpose="завязка", action="хаос заявок",
                            line="Опять забыл!", who=["мастер"])])
    p = build_director_prompt("sto", "напоминания", _cast(), False, script=sc)
    assert "AI снимает рутину" in p       # logline
    assert "доверь рутину агенту" in p    # message
    assert "Опять забыл!" in p            # реплика бита дословно
    assert "дословно" in p                # инструкция


def test_prompt_includes_aspect_ratio():
    p = build_director_prompt("sto", "t", _cast(), False, aspect_ratio="16:9")
    assert "16:9" in p
