"""Сборка клипа и доставка ссылки. ffmpeg и сеть не вызываются."""
import asyncio
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from backend.agents.content.factory import clip_pipeline as cp

LYRICS = "[verse]\nСтрока раз\nСтрока два\n"


def tmp_emblem() -> Path:
    """Существующий файл-эмблема: на проде он есть, локально нет.

    Без него ветка аутро в assemble_clip не выполняется и тест про
    отсутствие заставки зеленеет впустую, ничего не проверив.
    """
    path = Path(tempfile.gettempdir()) / "outro_emblem_test.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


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


def test_build_frames_builds_kie_client_with_required_args():
    """KieClient создаётся с обязательными base_url и api_key.

    Заглушка вида `lambda: object()` когда-то приняла вызов без них, и
    TypeError всплыл уже на проде, посреди оплаченного прогона. Двойник
    повторяет настоящую сигнатуру, поэтому пропуск аргумента упадёт здесь.
    """
    from backend.agents.content.factory.clip_storyboard import ClipScene

    built = {}

    class _Kie(_FakeKie):
        def __init__(self, *, base_url, api_key):
            super().__init__(base_url=base_url, api_key=api_key)
            built["ok"] = True

        async def create_and_wait(self, *, model, input, **kw):
            return "http://kie/f.png", "t1"

    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    with patch.object(cp, "KieClient", _Kie), \
         patch.object(cp, "upload_file",
                      new=AsyncMock(side_effect=lambda p: f"http://x/{p}")), \
         patch.dict(os.environ, {"KIE_API_KEY": "test-key"}):
        frames = asyncio.run(cp.build_frames(scenes,
                                             photos={"hero": "/m/hero.jpg"}))

    assert built.get("ok"), "клиент KIE должен быть создан"
    assert frames[0]["frame_url"] == "http://kie/f.png"



def test_assemble_clip_runs_ffmpeg_and_returns_path():
    """Счастливый путь: ffmpeg вызван, вернулся путь к mp4."""
    ran = []
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"},
              {"index": 1, "path": "http://v/1.mp4", "status": "done"}]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download",
                      new=AsyncMock(side_effect=lambda u, d: d)):
        path = asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                            lyrics=LYRICS, job_id="job-1"))

    assert path.endswith(".mp4")
    assert ran, "ffmpeg должен быть вызван"


def test_assemble_refuses_when_nothing_survived():
    """Пустой вход — честная ошибка, а не пустой файл."""
    with pytest.raises(ValueError, match="ни одной сцены"):
        asyncio.run(cp.assemble_clip([], music_path="/m/song.mp3",
                                     lyrics=LYRICS, job_id="job-1"))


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
                                     lyrics=LYRICS, job_id="job-1"))

    flat = [" ".join(c) for c in ran]
    assert any("zoompan" in c and "frame_1.png" in c for c in flat), \
        "статичная сцена должна пройти через zoompan"


def test_clip_has_no_brand_outro():
    """В клип-подарок эмблема AI Digital Service не клеится.

    Аутро — реклама: оно уместно в роликах контент-фабрики по нишам, но
    поздравление с годовщиной, которое дарят жене, фирменной заставкой
    заканчиваться не должно (ревью Михаила 2026-08-13). Общий флаг
    OUTRO_ENABLED трогать нельзя — на нём висит assembly_nodes.
    """
    ran = []
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"}]

    # Условия прода: эмблема на диске ЕСТЬ и общий флаг включён — иначе
    # ветка аутро не выполнится и тест проверит пустоту (локально файла
    # нет, и первая версия этого теста зеленела впустую).
    emblem = tmp_emblem()
    with patch.object(cp.cfg, "OUTRO_EMBLEM_PATH", emblem), \
         patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download",
                      new=AsyncMock(side_effect=lambda u, d: d)):
        asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                     lyrics=LYRICS, job_id="job-1"))

    flat = [" ".join(c) for c in ran]
    assert not any("outro" in c for c in flat), \
        "эмблема бренда в клипе-подарке не нужна"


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


def test_deliver_telegram_names_recipient_in_admin_message():
    """Телеграм-ветка кладёт заказчика в текст — иначе админ не знает, чей клип.

    ⚠ Фиксирует ОГРАНИЧЕНИЕ, а не желаемое поведение: `send_telegram` шлёт
    служебный алерт в чат админа (chat_id из настроек), `contact`
    пользователя туда не адресуется. Бот не может писать по @username —
    нужен chat_id, который человек отдаёт, только написав боту первым.
    Пока адресной доставки нет, пользователь забирает клип из «Мои клипы».
    """
    sent = {}

    async def fake_tg(text, **kw):
        sent["text"] = text
        return True

    with patch.object(cp, "send_telegram", new=fake_tg), \
         patch.object(cp.clip_signing, "sign_clip_url",
                      new=lambda cid, **kw: f"/clip/{cid}/file?exp=1&sig=Z"):
        asyncio.run(cp.deliver_clip("job-1", contact="@vasya", kind="telegram"))

    assert "@vasya" in sent["text"], "админ не поймёт, кому предназначен клип"


def test_deliver_failure_does_not_raise():
    """Провал доставки НЕ роняет задачу: клип уже собран и оплачен.

    Ссылку пользователь заберёт из «Мои клипы» — терять готовый клип из-за
    недоступного канала нельзя.
    """
    async def boom(text, **kw):
        raise RuntimeError("телеграм недоступен")

    with patch.object(cp, "send_telegram", new=boom), \
         patch.object(cp.clip_signing, "sign_clip_url",
                      new=lambda cid, **kw: f"/clip/{cid}/file?exp=1&sig=Z"):
        asyncio.run(cp.deliver_clip("job-1", contact="@m", kind="telegram"))


def test_deliver_writes_to_customer_chat_when_known():
    """Чат заказчика известен — пишем ЕМУ, а не админу.

    Ради этого и делался deep link: `send_telegram_alert` всегда уходит в
    служебный чат из настроек, и заказчик оставался без клипа.
    """
    sent, admin = {}, {}

    async def fake_direct(chat_id, text, **kw):
        sent.update(chat_id=chat_id, text=text)
        return True

    async def fake_admin(text, **kw):
        admin["text"] = text
        return True

    with patch.object(cp, "send_telegram_message", new=fake_direct), \
         patch.object(cp, "send_telegram", new=fake_admin), \
         patch.object(cp, "_tg_chat_of", new=lambda jid: "777"), \
         patch.object(cp.clip_signing, "sign_clip_url",
                      new=lambda cid, **kw: f"/clip/{cid}/file?exp=1&sig=Z"):
        asyncio.run(cp.deliver_clip("job-1", contact="@m", kind="telegram"))

    assert sent["chat_id"] == "777"
    assert "sig=Z" in sent["text"]
    assert not admin, "при известном чате админа дёргать незачем"


def test_deliver_falls_back_to_admin_without_chat():
    """Чат неизвестен — клип не теряем: алерт админу с указанием заказчика."""
    admin = {}

    async def fake_admin(text, **kw):
        admin["text"] = text
        return True

    with patch.object(cp, "send_telegram_message",
                      new=AsyncMock(return_value=True)) as direct, \
         patch.object(cp, "send_telegram", new=fake_admin), \
         patch.object(cp, "_tg_chat_of", new=lambda jid: None), \
         patch.object(cp.clip_signing, "sign_clip_url",
                      new=lambda cid, **kw: f"/clip/{cid}/file?exp=1&sig=Z"):
        asyncio.run(cp.deliver_clip("job-1", contact="@vasya", kind="telegram"))

    direct.assert_not_awaited()
    assert "@vasya" in admin["text"]
