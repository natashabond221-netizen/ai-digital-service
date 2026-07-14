from dataclasses import dataclass
from backend.agents.content.factory.voice_casting import assign_voices
from backend.agents.content.factory import media_config as mc


@dataclass
class _Hero:
    gender: str = ""
    age: str = "adult"
    voice_id: str = ""
    role: str = ""


def test_two_same_group_get_different_voices():
    cast = [_Hero(gender="male", age="young", role="мастер"),
            _Hero(gender="male", age="young", role="клиент")]
    assign_voices(cast)
    assert cast[0].voice_id and cast[1].voice_id
    assert cast[0].voice_id != cast[1].voice_id  # Дефект 3: разные голоса


def test_group_exhaustion_cycles_within_group():
    # female_adult имеет 1 голос — двое получат один и тот же (цикл в группе, не чужой пол)
    cast = [_Hero(gender="female", age="adult"), _Hero(gender="female", age="adult")]
    assign_voices(cast)
    assert cast[0].voice_id == cast[1].voice_id
    assert cast[0].voice_id in mc.VOICE_CAST["female_adult"]


def test_unknown_group_uses_fallback():
    cast = [_Hero(gender="", age="adult")]
    assign_voices(cast)
    assert cast[0].voice_id == mc.VOICE_FALLBACK


def test_deterministic_same_input_same_output():
    c1 = [_Hero(gender="female", age="young"), _Hero(gender="female", age="young")]
    c2 = [_Hero(gender="female", age="young"), _Hero(gender="female", age="young")]
    assign_voices(c1); assign_voices(c2)
    assert [h.voice_id for h in c1] == [h.voice_id for h in c2]


def test_female_child_gets_child_voice_not_fallback():
    cast = [_Hero(gender="female", age="child")]
    assign_voices(cast)
    assert cast[0].voice_id in mc.VOICE_CAST["female_child"]
    assert cast[0].voice_id != mc.VOICE_FALLBACK


def test_male_child_gets_child_voice_not_fallback():
    cast = [_Hero(gender="male", age="child")]
    assign_voices(cast)
    assert cast[0].voice_id in mc.VOICE_CAST["male_child"]
    assert cast[0].voice_id != mc.VOICE_FALLBACK


def test_kie_provider_uses_elevenlabs_names():
    cast = [_Hero(gender="female", age="young")]
    assign_voices(cast)  # provider="kie" по умолчанию
    assert cast[0].voice_id in ("Sarah", "Alice", "Lily")


def test_openrouter_provider_uses_openai_names():
    cast = [_Hero(gender="female", age="young"), _Hero(gender="male", age="adult")]
    assign_voices(cast, provider="openrouter")
    assert cast[0].voice_id in ("nova", "shimmer")
    assert cast[1].voice_id in ("onyx", "echo")


def test_openrouter_unknown_group_falls_back_to_alloy():
    cast = [_Hero(gender="robot", age="ancient")]
    assign_voices(cast, provider="openrouter")
    assert cast[0].voice_id == mc.OPENROUTER_VOICE_FALLBACK


def test_voices_match_provider_detects_elevenlabs_on_openrouter():
    """ElevenLabs-имена при провайдере openrouter → рассинхрон (False)."""
    from backend.agents.content.factory.voice_casting import voices_match_provider
    cast = [_Hero(gender="male", age="adult", voice_id="Adam")]  # ElevenLabs
    assert voices_match_provider(cast, "kie") is True
    assert voices_match_provider(cast, "openrouter") is False


def test_voices_match_provider_openai_names_valid_for_openrouter():
    from backend.agents.content.factory.voice_casting import voices_match_provider
    cast = [_Hero(gender="female", age="young", voice_id="nova")]  # OpenAI
    assert voices_match_provider(cast, "openrouter") is True
    assert voices_match_provider(cast, "kie") is False


def test_voices_match_provider_empty_is_false():
    from backend.agents.content.factory.voice_casting import voices_match_provider
    cast = [_Hero(gender="male", age="adult", voice_id="")]
    assert voices_match_provider(cast, "kie") is False
    assert voices_match_provider(cast, "openrouter") is False
