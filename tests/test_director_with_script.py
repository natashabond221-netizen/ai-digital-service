"""Тесты интеграции Режиссёра со Script (Фаза C)."""
import asyncio
import json

from backend.agents.content.factory.director_prompts import (
    DIRECTOR_SYSTEM_PROMPT,
    build_director_prompt,
)
from backend.agents.content.factory.schemas import HeroProfile
from backend.agents.content.factory.script_schemas import Beat, Script


def test_system_prompt_describes_lines_not_dialogue():
    p = DIRECTOR_SYSTEM_PROMPT
    assert '"lines"' in p or "lines (" in p
    # Формат «закадр-нарратив»: единый голос-рассказчик, не персонажи/диалог (Task 4)
    assert "narrator" in p
    # Новое поведение: закадр вместо on_screen
    assert "НЕ БОЛЕЕ ОДНОЙ реплики с on_screen" not in p  # old constraint gone
    assert "ЗАКАДРОМ" in p or "закадром" in p  # требование закадра
    assert "коротк" in p.lower()  # требование краткости реплик
    assert "5" in p  # упоминание про ~5 сек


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


class _Router:
    def __init__(self, reply):
        self.reply = reply
        self.last_prompt = None

    async def acomplete(self, *, prompt, **kw):
        self.last_prompt = prompt
        return self.reply


def test_director_prompt_narrator_one_line():
    p = DIRECTOR_SYSTEM_PROMPT.lower()
    assert "narrator" in p or "рассказчик" in p
    # бюджет длины фрагмента (H1): явное ограничение слов на сцену.
    # Лимит 9 слов — чтобы голос влез в 5с видео (боевой ролик 2026-07-15:
    # 12-14 слов = 6-7с → субтитр уезжал в аутро).
    assert "слов" in p and "9" in p


def test_director_prompt_few_shot_is_narrator_not_dialogue():
    # C1: few-shot пример НЕ должен быть диалоговым (role:мастер + cast_in_scene:[мастер]),
    # иначе LLM копирует его сильнее инструкции → генерит role:мастер → narrator-инвариант
    # (Task 8) бракует → цикл перегенераций, жжём кредиты. Пример обязан быть narrator.
    assert '"role": "мастер"' not in DIRECTOR_SYSTEM_PROMPT
    assert '"role": "narrator"' in DIRECTOR_SYSTEM_PROMPT


def test_direct_storyboard_passes_script_into_prompt():
    from backend.agents.content.factory.production_nodes import direct_storyboard_node

    brief_json = json.dumps({
        "world": "СТО, тёплый свет", "style_preset": "cinematic",
        "scenes": [{"index": 0, "visual_desc": "мастер у машины", "motion": "наезд",
                    "shot_type": "средний", "duration_sec": 2.5, "cast_in_scene": ["мастер"],
                    "dialogue": "Опять забыл!", "subtitle_ru": "", "sfx": None,
                    "continuity_from_prev": False, "last_frame_desc": ""}]})
    r = _Router(brief_json)
    sc = Script(mode="sales_reels", topic="t", logline="LOGLINE_MARKER", tone="тепло",
                message="m", pain="боль", beats=[Beat(index=0, purpose="завязка", action="a")])
    state = {"niche": "sto", "topic": "t", "provider": "grok", "forced_topic": None,
             "plan_id": None, "subtitles_enabled": False,
             "cast": [HeroProfile(name="И", appearance="крепкий мастер в робе, борода, 40",
                                  voice_desc="низкий", role="мастер")],
             "brief": None, "scene_prompts": [], "validation_attempts": 0, "errors": [],
             "storyboard_id": None, "script": sc, "aspect_ratio": "9:16"}
    asyncio.run(direct_storyboard_node(state, router=r))
    assert "LOGLINE_MARKER" in r.last_prompt


def test_direct_storyboard_passes_timeout_for_long_answer():
    """max_tokens=4000 требует своего timeout_s: дефолт 30с рвёт длинный ответ.

    Раскадровка (hero+cast+6 сцен) — самый длинный JSON фабрики; тот же дефект
    уже ронял песенную студию в 503 (song_lyrics_node, timeout_s=90.0).
    """
    from backend.agents.content.factory.production_nodes import direct_storyboard_node

    brief_json = json.dumps({
        "world": "СТО, тёплый свет", "style_preset": "cinematic",
        "scenes": [{"index": 0, "visual_desc": "мастер у машины", "motion": "наезд",
                    "shot_type": "средний", "duration_sec": 2.5, "cast_in_scene": ["мастер"],
                    "dialogue": "Опять забыл!", "subtitle_ru": "", "sfx": None,
                    "continuity_from_prev": False, "last_frame_desc": ""}]})
    captured: dict = {}

    class _CapturingRouter(_Router):
        async def acomplete(self, **kw):
            captured.update(kw)
            return await super().acomplete(**kw)

    sc = Script(mode="sales_reels", topic="t", logline="l", tone="тепло",
                message="m", pain="боль", beats=[Beat(index=0, purpose="завязка", action="a")])
    state = {"niche": "sto", "topic": "t", "provider": "grok", "forced_topic": None,
             "plan_id": None, "subtitles_enabled": False,
             "cast": [HeroProfile(name="И", appearance="крепкий мастер в робе, борода, 40",
                                  voice_desc="низкий", role="мастер")],
             "brief": None, "scene_prompts": [], "validation_attempts": 0, "errors": [],
             "storyboard_id": None, "script": sc, "aspect_ratio": "9:16"}
    asyncio.run(direct_storyboard_node(state, router=_CapturingRouter(brief_json)))
    assert captured.get("timeout_s") == 90.0


def test_director_prompt_goal_follows_mode_ad_custom():
    """Для рекламы песен/клипов Режиссёр не должен снимать про AI-агентов."""
    sc = Script(mode="ad_custom", topic="t", logline="l", tone="тепло",
                message="m", pain="боль", beats=[Beat(index=0, purpose="завязка", action="a")])
    p = build_director_prompt("ad_custom", "t", [], True, script=sc)
    assert "AI-агент" not in p
    assert "продукт заказчика" in p


def test_director_prompt_goal_keeps_ai_agents_for_sales_reels():
    sc = Script(mode="sales_reels", topic="t", logline="l", tone="деловой",
                message="m", pain="боль", beats=[Beat(index=0, purpose="завязка", action="a")])
    p = build_director_prompt("sales_reels", "t", [], True, script=sc)
    assert "AI-агент" in p


def test_director_prompt_goal_defaults_without_script():
    """Без сценария режим неизвестен — остаётся прежняя формулировка (обратная совместимость)."""
    p = build_director_prompt("sto", "t", [], True)
    assert "AI-агент" in p


def test_system_prompt_is_product_neutral():
    """Системный промпт не должен вшивать один продукт: сюжет задаёт Сценарист."""
    assert "AI-агент" not in DIRECTOR_SYSTEM_PROMPT
