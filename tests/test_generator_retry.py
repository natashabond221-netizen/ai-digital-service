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
    def __init__(self): self.calls = []
    async def create_and_wait(self, *, model, input, max_wait, poll_interval):
        self.calls.append(input)
        return ("http://x/clip.mp4", "task-1")


def _brief(n_scenes):
    # минимальный объект brief с немыми сценами
    from types import SimpleNamespace
    scenes = [SimpleNamespace(index=i, dialogue=None, motion="m",
                              visual_desc="v", ) for i in range(n_scenes)]
    return SimpleNamespace(scenes=scenes)


async def _fake_download(url, dest):
    from pathlib import Path
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_bytes(b"x")


def _base_state(brief):
    return {
        "storyboard_id": "sb-1", "niche": "test", "topic": "",
        "video_provider": "veo", "subtitles_enabled": False, "brief": brief,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
        "scene_scores": [], "qa_retry_budget": 4, "retry_indices": [],
        "scene_attempts": {},
    }


def test_retry_indices_selective(monkeypatch, tmp_path):
    # при retry_indices=[1] трогаем только сцену 1, сцена 0 сохраняется
    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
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
    assert len(kie.calls) == 1                       # ровно одна генерация


def test_seed_varies_with_attempt(monkeypatch, tmp_path):
    monkeypatch.setattr(media_nodes, "_download", _fake_download)
    monkeypatch.setattr(media_nodes.cfg, "MEDIA_DIR", tmp_path)
    kie = FakeKie()
    state = _base_state(_brief(1))
    state["retry_indices"] = [0]
    state["scene_attempts"] = {0: 2}
    asyncio.run(media_nodes.generate_videos_node(state, client=kie))
    assert "seed" in kie.calls[0]
