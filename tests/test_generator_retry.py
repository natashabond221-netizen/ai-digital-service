"""Тесты QA-петли в GeneratorState."""
import asyncio

from backend.agents.content.factory import media_nodes
from backend.agents.content.factory.media_state import GeneratorState


def test_state_has_qa_fields():
    """TypedDict: проверяем, что ключи объявлены в аннотациях."""
    keys = GeneratorState.__annotations__
    assert "scene_scores" in keys
    assert "qa_retry_budget" in keys
    assert "retry_indices" in keys
    assert "scene_attempts" in keys


class FakeKie:
    """Заглушка KieClient — и avatar (говорящие), и Kling (немые) идут через неё.

    Ловит input каждой генерации; для немых сцен input["prompt"] — промпт Kling.
    """
    def __init__(self): self.calls = []
    async def create_and_wait(self, *, model, input, max_wait, poll_interval):
        self.calls.append(input)
        return ("http://x/clip.mp4", "task-1")

    @property
    def silent_prompts(self):
        """Промпты немых Kling-сцен (у них есть image_url, у avatar — audio_url)."""
        return [c["prompt"] for c in self.calls if "audio_url" not in c]


def _brief(n_scenes):
    # минимальный объект brief с немыми сценами
    from types import SimpleNamespace
    scenes = [SimpleNamespace(index=i, dialogue=None, sung_on_screen=None,
                              lines=[], motion="m", visual_desc="v", duration_sec=3.0)
              for i in range(n_scenes)]
    return SimpleNamespace(scenes=scenes, cast=[], style_preset="cinematic")


async def _fake_download(url, dest):
    from pathlib import Path
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_bytes(b"x")


def _base_state(brief):
    return {
        "storyboard_id": "sb-1", "niche": "test", "topic": "",
        "video_provider": "veo", "subtitles_enabled": False,
        "aspect_ratio": "9:16", "mode": "sales_reels", "brief": brief,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
        "scene_scores": [], "qa_retry_budget": 4, "retry_indices": [],
        "scene_attempts": {},
    }


async def _fake_start_frame(client, prompt, niche, index, **_kw):
    return "https://cdn/start.png"


def test_retry_indices_selective(monkeypatch, tmp_path):
    # при retry_indices=[1] трогаем только сцену 1, сцена 0 сохраняется
    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(media_nodes, "_silent_start_frame", _fake_start_frame)
    kie = FakeKie()
    state = _base_state(_brief(2))
    state["retry_indices"] = [1]
    state["scene_videos"] = [
        {"index": 0, "path": "OLD0.mp4", "task_id": "t", "status": "ok", "muted": True},
        {"index": 1, "path": None, "task_id": None, "status": "failed", "muted": True},
    ]
    state["scene_attempts"] = {1: 1}
    out = asyncio.run(media_nodes.generate_videos_node(state, client=kie))
    by_idx = {v["index"]: v for v in out["scene_videos"]}
    assert by_idx[0]["path"] == "OLD0.mp4"          # не тронули
    assert by_idx[1]["path"] and by_idx[1]["path"] != "OLD0.mp4"  # перегенерили
    assert len(kie.silent_prompts) == 1              # ровно одна немая генерация


def test_jitter_added_on_retry(monkeypatch, tmp_path):
    # Kling seed не принимает → на повторной попытке (attempt>=1) промпт получает
    # джиттер-хвост _JITTER (страховка из спеки VLM-QA).
    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(media_nodes, "_silent_start_frame", _fake_start_frame)
    kie = FakeKie()
    state = _base_state(_brief(1))
    state["retry_indices"] = [0]
    state["scene_attempts"] = {0: 2}
    asyncio.run(media_nodes.generate_videos_node(state, client=kie))
    assert kie.silent_prompts[0].endswith(media_nodes._JITTER)


def test_graph_one_retry_then_music(monkeypatch, tmp_path):
    """qa бракует сцену на take0, пропускает на take1 → music достигнут."""
    from backend.agents.content.factory import generator_graph, media_nodes

    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(media_nodes.qa_judge, "extract_frames", lambda p, n: ["f.png"])
    monkeypatch.setattr(media_nodes.qa_judge, "frames_to_b64", lambda p: ["QUJD"])

    seen = {"n": 0}

    async def fake_judge(frames, **kw):
        seen["n"] += 1
        # первый вызов — reject, дальше ok
        return ({"score": 3, "verdict": "reject", "reasons": ["x"]}
                if seen["n"] == 1 else {"score": 9, "verdict": "ok", "reasons": []})

    monkeypatch.setattr(media_nodes.qa_judge, "judge_scene", fake_judge)

    # раскадровка: одна немая сцена (без dialogue/каста) — единственная, что нужно
    # generate_voices/ensure_ref_frames/generate_scene_frames для прохождения без
    # сети (пустые brief.cast и dialogue=None → узлы no-op по своей логике).
    brief = _brief(1)

    def fake_load_approved(*, session_factory, niche, storyboard_id):
        return {
            "id": "sb-e2e", "niche": niche, "topic": "topic",
            "video_provider": "veo", "subtitles_enabled": False,
            "brief": brief, "scene_prompts": [],
        }

    monkeypatch.setattr(media_nodes, "load_approved", fake_load_approved)

    async def fake_generate_music_suno(prompt, **kw):
        return "http://x/music.mp3"

    monkeypatch.setattr(media_nodes, "generate_music_suno", fake_generate_music_suno)
    monkeypatch.setattr(media_nodes, "_silent_start_frame", _fake_start_frame)

    kie = FakeKie()
    out = asyncio.run(generator_graph.run(
        niche="test", storyboard_id="sb-e2e", client=kie, session_factory=lambda: None,
    ))

    assert out["music_path"] == str(tmp_path / "test" / "music.mp3")
    by_idx_take = {(s["index"], s["take"]): s["verdict"] for s in out["scene_scores"]}
    assert by_idx_take[(0, 0)] == "reject"
    assert by_idx_take[(0, 1)] == "ok"
    assert seen["n"] == 2
