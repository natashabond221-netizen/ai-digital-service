"""Сборка клипа и доставка ссылки. ffmpeg и сеть не вызываются."""
import asyncio
import os
from unittest.mock import AsyncMock, patch

import pytest

from backend.agents.content.factory import clip_pipeline as cp
from backend.agents.content.factory.clip_pipeline import song_to_script

SCRIPT = song_to_script("[verse]\nСтрока раз\nСтрока два\n",
                        title="Тест", event="юбилей")


class _FakeKie:
    """Двойник KieClient с ЕГО настоящей сигнатурой.

    Заглушка вида `lambda: object()` принимала любой вызов и скрыла
    реальный дефект: KieClient() создавался без обязательных base_url и
    api_key, что падало TypeError уже на проде, посреди оплаченного
    прогона. Двойник обязан повторять сигнатуру оригинала.
    """

    def __init__(self, *, base_url: str, api_key: str) -> None:
        self.base_url = base_url
        self.api_key = api_key


def test_build_frames_passes_hero_photo():
    """Фото героя уходит в каждый кадр — иначе лицо потеряется."""
    seen = []

    async def fake_frame(client, prompt, niche, index, *, ref_path=None, **kw):
        seen.append(ref_path)
        return f"/media/clip/frame_{index}.png"

    with patch.object(cp, "_silent_start_frame", new=fake_frame), \
         patch.object(cp, "upload_file",
                      new=AsyncMock(side_effect=lambda p: f"http://x/{p[-5:]}")), \
         patch.dict(os.environ, {"KIE_API_KEY": "test-key"}), \
         patch.object(cp, "KieClient", _FakeKie):
        frames = asyncio.run(cp.build_frames(SCRIPT, photo_path="/m/hero.jpg"))

    assert len(frames) == 2
    assert seen == ["/m/hero.jpg", "/m/hero.jpg"]
    assert frames[0]["frame_url"].startswith("http://")


def test_build_frames_pins_kie_provider():
    """Кадры клипа идут через KIE, а не OpenRouter.

    У OpenRouter-пути контракт image→image не выверен, и референс там
    молча игнорируется — лицо героя пропадёт, а клип соберётся «успешно».
    Смена умолчания image_provider не должна тихо увести фичу туда.
    """
    seen = {}

    async def fake_frame(client, prompt, niche, index, *, ref_path=None, **kw):
        seen["provider"] = kw.get("image_provider")
        return f"/media/clip/frame_{index}.png"

    with patch.object(cp, "_silent_start_frame", new=fake_frame), \
         patch.object(cp, "upload_file",
                      new=AsyncMock(side_effect=lambda p: f"http://x/{p[-5:]}")), \
         patch.dict(os.environ, {"KIE_API_KEY": "test-key"}), \
         patch.object(cp, "KieClient", _FakeKie):
        asyncio.run(cp.build_frames(SCRIPT, photo_path="/m/hero.jpg"))

    assert seen["provider"] == "kie", "клип обязан ходить через KIE явно"


def test_frame_prompt_frees_clothes_and_locks_face():
    """Промпт кадра разрешает менять одежду и запрещает менять лицо.

    Seedream копирует референс слишком буквально: с прежним промптом он
    перетащил рабочий бейдж с рубашки в сцену застолья. Свобода обстановки
    должна быть заявлена явно, иначе каждый кадр — это одно и то же фото.
    """
    prompt = cp.build_frame_prompt("тёплый, кинематографичный",
                                   "дед поднимает бокал за столом")
    low = prompt.lower()
    assert "лиц" in low, "лицо должно быть названо как неизменное"
    assert "одежд" in low, "смена одежды должна быть разрешена явно"
    assert "дед поднимает бокал за столом" in prompt, "строка песни на месте"
    assert "не изображай буквально" in low, "строка песни — настроение, не сцена"
    # Мягкую формулировку seedream игнорировал: кадр, сгенерированный уже с
    # ней, всё равно нёс надпись. Держим ЖЁСТКУЮ версию и её позицию в конце.
    # ВНИМАНИЕ: этот тест проверяет лишь наличие подстроки. Подействовал ли
    # запрет на модель — видно ТОЛЬКО глазами на живом прогоне, причём в
    # КАЖДОМ кадре: кадр 0 бывает чистым, когда кадр 1 несёт текст.
    assert "запрещено" in low and "без единой буквы" in low, "жёсткий запрет"
    assert prompt.rstrip().endswith("БЕЗ ЕДИНОЙ БУКВЫ."), "запрет — последним"


def test_assemble_clip_runs_ffmpeg_and_returns_path():
    """Счастливый путь: ffmpeg вызван, вернулся путь к mp4."""
    ran = []
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"},
              {"index": 1, "path": "http://v/1.mp4", "status": "done"}]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download",
                      new=AsyncMock(side_effect=lambda u, d: d)):
        path = asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                            script=SCRIPT, job_id="job-1"))

    assert path.endswith(".mp4")
    assert ran, "ffmpeg должен быть вызван"


def test_assemble_refuses_when_nothing_survived():
    """Пустой вход — честная ошибка, а не пустой файл."""
    with pytest.raises(ValueError, match="ни одной сцены"):
        asyncio.run(cp.assemble_clip([], music_path="/m/song.mp3",
                                     script=SCRIPT, job_id="job-1"))


def test_still_scene_converted_to_video():
    """Заглушка-PNG превращается в видеофрагмент, а не идёт в склейку как есть.

    Без этого ffmpeg получит картинку там, где ждёт видео, и клип
    развалится именно в тот момент, когда одна сцена не сгенерилась.
    """
    ran = []
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"},
              {"index": 1, "path": "/m/frame_1.png", "status": "still"}]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download",
                      new=AsyncMock(side_effect=lambda u, d: d)):
        asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                     script=SCRIPT, job_id="job-1"))

    flat = [" ".join(c) for c in ran]
    assert any("zoompan" in c and "frame_1.png" in c for c in flat), \
        "статичная сцена должна пройти через zoompan"


def test_deliver_sends_signed_link():
    """Доставляется подписанная ссылка, не голый идентификатор."""
    sent = {}

    async def fake_tg(text, **kw):
        sent["text"] = text
        return True

    with patch.object(cp, "send_telegram", new=fake_tg), \
         patch.object(cp.clip_signing, "sign_clip_url",
                      new=lambda cid, **kw: f"/clip/{cid}/file?exp=1&sig=Z"):
        asyncio.run(cp.deliver_clip("job-1", contact="@m", kind="telegram"))

    assert "sig=Z" in sent["text"]
