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


def test_director_system_prompt_specifies_scene_contract():
    # баг E2E 2026-07-07: промпт не перечислял обязательные поля Scene и не диктовал
    # тип dialogue → Claude слал объект {'character','text'} и терял visual_desc/motion.
    # (Task 5: on_screen убран — фабрика перешла на закадр+субтитры, режиссёр его не размечает)
    p = DIRECTOR_SYSTEM_PROMPT
    for field in ("index", "visual_desc", "motion", "shot_type",
                  "duration_sec", "cast_in_scene", "lines"):
        assert field in p, f"промпт режиссёра не упоминает обязательное поле {field}"
    # dialogue должен быть строкой-или-null, а не объектом
    low = p.lower()
    assert "строк" in low and "null" in low


def test_director_prompt_lists_exact_roles_for_cast_in_scene():
    # баг E2E 2026-07-07: режиссёр писал в cast_in_scene "Клиент (Дмитрий)" (роль+имя из
    # ростера) → валидатор отвергал (ждёт точную роль). Промпт должен давать чистый
    # список допустимых значений cast_in_scene дословно.
    cast = [HeroProfile(name="Дмитрий", appearance="a"*25, voice_desc="v", role="Клиент"),
            HeroProfile(name="Игорь", appearance="b"*25, voice_desc="v",
                        role="Мастер по ремонту автомобилей")]
    p = build_director_prompt("sto", "тема", cast, subtitles_enabled=False)
    # точные роли перечислены как допустимые значения
    assert "Клиент" in p and "Мастер по ремонту автомобилей" in p
    # инструкция копировать дословно, без имени/скобок
    low = p.lower()
    assert "дословно" in low or "точно" in low or "без имени" in low


def test_retry_feedback_includes_errors():
    fb = build_retry_feedback(["сцена 0: роль 'приёмщик' отсутствует в касте"])
    assert "приёмщик" in fb
    assert "исправ" in fb.lower()  # инструкция исправить


# --- узлы B1 ---
import asyncio, json
import pytest
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import production_nodes as pn
from backend.agents.content.factory import media_config as mc
from backend.agents.content.factory.schemas import HeroProfile
from backend.db.models import ContentHero


def _factory(rows=None, count=None):
    def _f():
        s = MagicMock()
        if rows is not None:
            s.execute.return_value.scalars.return_value.all.return_value = rows
        if count is not None:
            s.execute.return_value.scalar.return_value = count
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def _pstate(**over):
    base = dict(niche="sto", topic="", provider="grok", forced_topic="агент-напоминалка",
                plan_id=None, subtitles_enabled=False, cast=[], brief=None,
                scene_prompts=[], validation_attempts=0, errors=[],
                image_provider="kie", video_provider_platform="kie",
                audio_provider="kie", video_model="wan-2.6")
    base.update(over)
    return base


def _cast_json():
    return json.dumps([
        {"name": "Иван", "role": "мастер", "appearance": "мужчина 40 лет, синяя роба, борода", "voice_desc": "низкий", "gender": "male", "age": "adult"},
        {"name": "Пётр", "role": "клиент", "appearance": "парень 25 лет, футболка, улыбка", "voice_desc": "звонкий", "gender": "male", "age": "young"},
    ])


def _brief_json(bad=False):
    idx = 5 if bad else 1   # bad → разрыв index (невалидно)
    return json.dumps({
        "world": "автосервис, тёплый свет", "style_preset": "cinematic",
        "scenes": [
            {"index": 0, "visual_desc": "мастер у машины", "motion": "проезд",
             "shot_type": "общий", "duration_sec": 2.5, "cast_in_scene": ["мастер"],
             "continuity_from_prev": False, "last_frame_desc": "мастер берёт планшет"},
            {"index": idx, "visual_desc": "клиент кивает", "motion": "крупный",
             "shot_type": "крупный", "duration_sec": 2.0, "cast_in_scene": ["клиент"],
             "continuity_from_prev": False, "last_frame_desc": ""},
        ],
    })


def test_load_topic_uses_forced():
    out = pn.load_topic_node(_pstate(forced_topic="моя тема"), session_factory=_factory())
    assert out["topic"] == "моя тема"


def test_load_topic_fatal_without_topic():
    with pytest.raises(Exception):
        pn.load_topic_node(_pstate(forced_topic=None), session_factory=_factory(rows=[]))


def test_ensure_cast_reuses_existing():
    existing = [HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")]
    router = AsyncMock()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=existing)))
    assert [h.role for h in out["cast"]] == ["мастер"]
    router.acomplete.assert_not_called()   # каст есть → LLM не зовётся


def test_ensure_cast_generates_when_empty():
    router = AsyncMock(); router.acomplete.return_value = _cast_json()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=[])))
    assert [h.role for h in out["cast"]] == ["мастер", "клиент"]


def test_ensure_cast_assigns_voice_ids_on_generate():
    router = AsyncMock(); router.acomplete.return_value = _cast_json()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=[])))
    ids = [h.voice_id for h in out["cast"]]
    assert all(ids)                    # у всех есть голос
    assert len(set(ids)) == len(ids)   # разные голоса (Дефект 3)


def test_ensure_cast_backfills_voice_id_on_reuse():
    # существующий герой без voice_id → backfill при переиспользовании
    existing = [ContentHero(niche="sto", name="Аня", appearance="a"*25,
                            voice_desc="v", role="клиент", gender="female",
                            age="young", voice_id="")]
    router = AsyncMock()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=existing)))
    router.acomplete.assert_not_called()
    assert out["cast"][0].voice_id in mc.VOICE_CAST["female_young"]


def test_director_retries_then_succeeds():
    router = AsyncMock()
    router.acomplete.side_effect = [_brief_json(bad=True), _brief_json(bad=False)]
    st = _pstate(cast=[
        HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер"),
        HeroProfile(name="П", appearance="b"*25, voice_desc="v", role="клиент")])
    out = asyncio.run(pn.direct_storyboard_node(st, router=router))
    assert out["brief"] is not None
    assert out["validation_attempts"] == 2      # со 2-й попытки прошло
    assert router.acomplete.call_count == 2


def test_director_fatal_after_3():
    router = AsyncMock(); router.acomplete.return_value = _brief_json(bad=True)
    st = _pstate(cast=[HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")])
    with pytest.raises(Exception):
        asyncio.run(pn.direct_storyboard_node(st, router=router))
    assert router.acomplete.call_count == pn.MAX_DIRECTOR_RETRIES


def test_director_requests_enough_tokens():
    # баг E2E 2026-07-07: без max_tokens брался дефолт 1000 → полная раскадровка
    # (hero+cast+6 сцен) обрывалась (Unterminated string). Нужен явный max_tokens=4000.
    router = AsyncMock(); router.acomplete.return_value = _brief_json(bad=False)
    st = _pstate(cast=[
        HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер"),
        HeroProfile(name="П", appearance="b"*25, voice_desc="v", role="клиент")])
    asyncio.run(pn.direct_storyboard_node(st, router=router))
    assert router.acomplete.call_args.kwargs["max_tokens"] == 4000


def test_engineer_prompts_builds_from_brief():
    from backend.agents.content.factory.schemas import Scene, VideoBrief
    cast = [HeroProfile(name="И", appearance="МАРКЕР"*3, voice_desc="v", role="мастер")]
    brief = VideoBrief(niche="sto", topic="ТО", hero=cast[0], world="W",
                       style_preset="cinematic", cast=cast,
                       scenes=[Scene(index=0, visual_desc="v", motion="m",
                               shot_type="общий", duration_sec=2.0, cast_in_scene=["мастер"])])
    # prompt_library пустая → few-shot не подмешивается, но узел не падает
    out = pn.engineer_prompts_node(_pstate(brief=brief), session_factory=_factory(rows=[]))
    assert len(out["scene_prompts"]) == 1
    assert out["scene_prompts"][0]["provider_prompt"]


# --- сборка графа B1 ---
def test_b1_run_end_to_end():
    from backend.agents.content.factory import production_graph

    router = AsyncMock()
    # ensure_cast (каст из БД, LLM не нужен) → director (валидный бриф)
    router.acomplete.return_value = _brief_json(bad=False)

    # заготовим две фабрики: одна для ensure_cast (герои), вторая для engineer_prompts (few-shot шаблоны)
    existing = [
        HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер"),
        HeroProfile(name="П", appearance="b"*25, voice_desc="v", role="клиент")]

    # фабрика которая сначала (для ensure_cast) вернёт герои, потом (для engineer_prompts) вернёт few-shot
    call_count = [0]
    def _smart_factory():
        call_count[0] += 1
        s = MagicMock()
        if call_count[0] == 1:  # ensure_cast: нужны герои
            s.execute.return_value.scalars.return_value.all.return_value = existing
        else:  # engineer_prompts: нужны few-shot шаблоны (строки)
            s.execute.return_value.scalars.return_value.all.return_value = []
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm

    out = asyncio.run(production_graph.run(
        niche="sto", provider="grok", forced_topic="агент-напоминалка",
        router=router, session_factory=_smart_factory))
    assert out["topic"] == "агент-напоминалка"
    assert out["brief"] is not None
    assert len(out["scene_prompts"]) >= 1
    assert out["scene_prompts"][0]["provider_prompt"]


# --- persist_storyboard (довесок к B1) ---
def test_persist_storyboard_writes_and_returns_id():
    from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    brief = VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                       style_preset="cinematic", cast=[hero],
                       scenes=[Scene(index=0, visual_desc="v", motion="m",
                               shot_type="общий", duration_sec=2.0,
                               cast_in_scene=["мастер"])])
    st = _pstate(brief=brief, provider="veo",
                 scene_prompts=[{"index": 0, "provider_prompt": "p"}])
    out = pn.persist_storyboard_node(st, session_factory=_factory(rows=[]))
    assert "storyboard_id" in out and out["storyboard_id"]


def test_persist_storyboard_video_provider_not_promo_provider(monkeypatch):
    """video_provider в storyboards — DEFAULT_VIDEO_PROVIDER (немые сцены B2a),
    а НЕ state["provider"] (промпт-инжиниринг B1). Регресс на Critical со шва
    B1→B2: раньше сюда писался promo-provider (grok) и B2a падал на немых
    сценах, вызывая KIE model=grok вместо veo."""
    from backend.agents.content.factory import media_config
    from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief

    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    brief = VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                       style_preset="cinematic", cast=[hero],
                       scenes=[Scene(index=0, visual_desc="v", motion="m",
                               shot_type="общий", duration_sec=2.0,
                               cast_in_scene=["мастер"])])
    # provider намеренно НЕ равен video-провайдеру — если бы узел ещё брал
    # video_provider из state["provider"], тест поймал бы "grok".
    st = _pstate(brief=brief, provider="grok",
                 scene_prompts=[{"index": 0, "provider_prompt": "p"}])

    captured = {}

    def _fake_save_storyboard(**kwargs):
        captured.update(kwargs)
        return "fake-id"

    monkeypatch.setattr(pn, "save_storyboard", _fake_save_storyboard)
    out = pn.persist_storyboard_node(st, session_factory=_factory(rows=[]))

    assert out["storyboard_id"] == "fake-id"
    assert captured["video_provider"] == media_config.DEFAULT_VIDEO_PROVIDER
    assert captured["video_provider"] != "grok"   # не promo-provider из state
    assert captured["video_provider"] != st["provider"]


def test_persist_storyboard_graceful_without_brief():
    out = pn.persist_storyboard_node(_pstate(brief=None), session_factory=_factory(rows=[]))
    assert out.get("storyboard_id") is None
    assert any("brief" in e.lower() for e in out["errors"])
