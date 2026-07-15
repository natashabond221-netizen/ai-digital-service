from backend.agents.content.factory.validation import validate_brief
from backend.agents.content.factory.schemas import HeroProfile, Line, Scene, VideoBrief


def _brief(lines):
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=5.0, lines=lines, cast_in_scene=[])
    hero = HeroProfile(name="X", appearance="a"*30, voice_desc="d", role="r")
    return VideoBrief(world="w", style_preset="c", scenes=[sc], hero=hero, cast=[hero],
                      niche="sales_reels", topic="t")


def test_narrator_brief_valid_with_one_narrator_line():
    brief = _brief([Line(role="narrator", text="боль клиента")])
    assert validate_brief(brief, is_narrator=True) == []


def test_narrator_brief_rejects_two_lines():
    brief = _brief([Line(role="narrator", text="a"), Line(role="narrator", text="b")])
    errs = validate_brief(brief, is_narrator=True)
    assert any("narrator" in e.lower() or "рассказчик" in e.lower() or "одна" in e.lower() for e in errs)


def test_narrator_brief_rejects_non_narrator_role():
    brief = _brief([Line(role="мастер", text="привет")])
    errs = validate_brief(brief, is_narrator=True)
    assert errs  # роль не narrator → ошибка


def test_narrator_line_within_word_limit_ok():
    # 10 слов укладываются в 5с видео (~2 слова/сек) — брифа не роняем
    brief = _brief([Line(role="narrator",
                         text="один два три четыре пять шесть семь восемь девять десять")])
    assert validate_brief(brief, is_narrator=True) == []


def test_narrator_line_too_long_rejected():
    # 14 слов ≈ 6.5с голоса на 5с видео → субтитр уедет в след.сцену/аутро.
    # Валидатор обязан отклонить бриф ДО дорогой генерации.
    long_text = " ".join(f"слово{i}" for i in range(14))
    brief = _brief([Line(role="narrator", text=long_text)])
    errs = validate_brief(brief, is_narrator=True)
    assert any("слов" in e.lower() for e in errs), (
        f"реплика из 14 слов должна быть отклонена по лимиту, errs={errs}")


def test_music_clip_invariant_unchanged():
    # регресс: music_clip-ветка не задета narrator-логикой. Бриф, который при
    # is_narrator=True упал бы (роль не narrator), при is_music_clip=True НЕ должен
    # падать ПО NARRATOR-ПРИЧИНЕ (инварианты не пересеклись).
    brief = _brief([Line(role="assistant", text="a", on_screen=False)])
    errs = validate_brief(brief, is_music_clip=True)
    assert not any("narrator" in e.lower() or "нарратив" in e.lower() for e in errs)
    # тот же бриф под is_narrator=True — падает по narrator-причине (контроль)
    errs_n = validate_brief(brief, is_narrator=True)
    assert any("narrator" in e.lower() or "нарратив" in e.lower() for e in errs_n)
