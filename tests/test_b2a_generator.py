import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import generator_graph
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief():
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="низкий", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero],
                      scenes=[Scene(index=0, visual_desc="v", motion="m",
                              shot_type="общий", duration_sec=2.0,
                              cast_in_scene=["мастер"])])


def test_b2a_run_end_to_end(monkeypatch):
    # load_approved → одна немая сцена; client всё отдаёт успешно
    from backend.agents.content.factory import media_nodes as mn
    monkeypatch.setattr(mn, "load_approved", lambda **kw: {
        "id": "sid-1", "niche": "sto", "topic": "ТО", "video_provider": "veo",
        "subtitles_enabled": False, "brief": _brief(),
        "scene_prompts": [{"index": 0, "provider_prompt": "P", "is_continuity": False}]})
    monkeypatch.setattr(mn, "_download", AsyncMock())
    # немая сцена → Kling через client.create_and_wait; старт-кадр и Suno мокаем
    monkeypatch.setattr(mn, "_silent_start_frame",
                        AsyncMock(return_value="https://cdn/start.png"))
    monkeypatch.setattr(mn, "generate_music_suno",
                        AsyncMock(return_value="http://x/music.mp3"))
    # audio_qa_node ещё не адаптирован под per-line scene_voices (Task 8);
    # этот e2e-тест проверяет генерацию кадров/видео/музыки, не аудио-QA.
    monkeypatch.setattr(mn.cfg, "AUDIO_QA_ENABLED", False)
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/a.mp4", "t")
    out = asyncio.run(generator_graph.run(
        niche="sto", client=client, session_factory=MagicMock()))
    assert out["storyboard_id"] == "sid-1"
    assert out["scene_videos"][0]["path"]      # видео собрано
    assert out["scene_videos"][0]["muted"] is True
    assert out["music_path"]                    # Suno-музыка собрана


def test_b1_graph_registers_persist_storyboard():
    # граф B1 теперь содержит узел persist_storyboard
    from backend.agents.content.factory import production_graph
    g = production_graph._build_graph(router=AsyncMock(), session_factory=MagicMock())
    assert "persist_storyboard" in g.nodes


def test_route_after_audio_qa_retry_vs_forward():
    from backend.agents.content.factory import media_nodes as mn
    assert mn._route_after_audio_qa({"audio_retry_indices": [1]}) == "generate_voices"
    assert mn._route_after_audio_qa({"audio_retry_indices": []}) == "ensure_ref_frames"
