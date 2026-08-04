"""Сборка кадров из НЕСКОЛЬКИХ фото. Живой KIE не вызывается."""
import asyncio
from unittest.mock import patch

from backend.agents.content.factory import clip_pipeline as cp
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_storyboard import ClipScene

PHOTOS = {"hero": "/m/hero.jpg", "guest:0": "/m/g0.jpg",
          "guest:1": "/m/g1.jpg", "together": "/m/all.jpg"}


class _Kie:
    """KieClient, записывающий полученные payload'ы вместо похода в сеть."""

    def __init__(self):
        self.calls = []

    async def create_and_wait(self, *, model, input, **kw):
        self.calls.append({"model": model, "input": input})
        return f"http://kie/frame{len(self.calls)}.png", "task-1"


def _run(scenes, photos=PHOTOS):
    """Гоняет build_frames с подменёнными KIE и загрузкой файлов."""
    kie = _Kie()
    uploaded = []

    async def fake_upload(path):
        uploaded.append(path)
        return f"http://up{path}"

    with patch.object(cp, "KieClient", lambda **kw: kie), \
         patch.object(cp, "upload_file", new=fake_upload), \
         patch.dict("os.environ", {"KIE_API_KEY": "x"}):
        frames = asyncio.run(cp.build_frames(scenes, photos=photos))
    return frames, kie, uploaded


def test_all_scene_participants_go_to_frame_model():
    """Двое участников → в image_input уходят ОБА фото, а не одно."""
    scenes = [ClipScene(index=0, beat="тост", prompt_ru="тост за столом",
                        cast=["hero", "guest:0"])]
    frames, kie, _ = _run(scenes)

    urls = kie.calls[0]["input"]["image_input"]
    assert len(urls) == 2, "оба участника должны приехать референсами"
    assert frames[0]["index"] == 0
    assert frames[0]["frame_url"]


def test_reference_order_matches_prompt():
    """Порядок фото в image_input совпадает с порядком в промпте.

    Порядок проговаривается по номерам («Фото 1 — именинник»): без этого
    модель вправе слепить разных людей в одно лицо (выверено пробой 03.08).
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0", "guest:1"])]
    frames, kie, uploaded = _run(scenes)

    assert uploaded[:3] == ["/m/hero.jpg", "/m/g0.jpg", "/m/g1.jpg"]
    prompt = kie.calls[0]["input"]["prompt"]
    assert prompt.index("Фото 1") < prompt.index("Фото 2") < prompt.index("Фото 3")


def test_prompt_names_participants_by_role():
    """Участники названы ролями — модель не должна слепить их в одного."""
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"]

    assert "именинник" in prompt.lower()
    assert "гост" in prompt.lower()
    assert "НЕ смешивай" in prompt


def test_text_ban_is_last_line_and_hard():
    """Жёсткий запрет текста — ПОСЛЕДНЕЙ строкой.

    Мягкую формулировку seedream игнорирует: пойман кадр с надписью
    «Через года, через огонь и лёд» (проба 2026-07-20).
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"].strip()

    assert prompt.endswith("Кадр БЕЗ ЕДИНОЙ БУКВЫ.")
    assert "ЗАПРЕЩЕНО" in prompt


def test_frame_model_contract_is_nano_banana():
    """Кадр клипа идёт в nano-banana-2 её ПОЛЯМИ, не seedream'овскими.

    A/B 2026-08-04: seedream/4.5-edit подменял детское лицо, nano-banana-2
    держит. Но имена полей у моделей расходятся — image_input/image_size
    против image_urls/quality. Отправить seedream-поля в nano-banana значит
    получить тихий 4xx уже в проде, поэтому контракт закреплён тестом.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    payload = kie.calls[0]["input"]

    assert kie.calls[0]["model"] == cfg.CLIP_FRAME_MODEL
    assert payload["image_size"] == cfg.CLIP_FRAME_SIZE
    assert payload["aspect_ratio"] == "9:16"
    # Поля чужой модели не должны просочиться: именно они дают 4xx.
    assert "quality" not in payload
    assert "image_urls" not in payload


def test_content_factory_keeps_seedream_contract():
    """Контент-фабрика остаётся на seedream — клип её не задевает.

    Обе фичи раньше читали одни константы. Переключи мы их на месте,
    media_nodes.py послал бы seedream'у поля nano-banana и молча упал.
    """
    assert cfg.KIE_SCENE_FRAME_MODEL == "seedream/4.5-edit"
    assert cfg.KIE_SCENE_FRAME_QUALITY == "basic"
    assert cfg.CLIP_FRAME_MODEL != cfg.KIE_SCENE_FRAME_MODEL


def test_together_photo_skips_seedream():
    """Сцена на совместном фото идёт в Grok напрямую.

    Лица там подлинные — платить seedream 6.5 кредита за пересборку незачем.
    """
    scenes = [ClipScene(index=0, beat="общий", prompt_ru="все вместе",
                        cast=["together"])]
    frames, kie, uploaded = _run(scenes)

    assert kie.calls == [], "seedream не должен вызываться на together"
    assert frames[0]["frame_url"] == "http://up/m/all.jpg"
    assert uploaded == ["/m/all.jpg"]


def test_prompt_asks_for_close_enough_faces():
    """Промпт требует средний/крупный план — против дефекта «нос на общем плане».

    Проба 03.08: на общем плане с тремя людьми у гостьи удлинился нос уже на
    кадре seedream, потому что лицо занимало мало пикселей.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"].lower()

    assert "крупно" in prompt or "крупный план" in prompt
    assert "лица" in prompt


def test_scenes_keep_order_despite_parallelism():
    """Кадры возвращаются по порядку сцен — из них клеится клип."""
    scenes = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                        cast=["hero"]) for i in range(4)]
    frames, _, _ = _run(scenes)
    assert [f["index"] for f in frames] == [0, 1, 2, 3]


def test_missing_photo_for_role_is_skipped():
    """Роль без фото не роняет сборку: кадр строится по тем, что есть."""
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:2"])]
    frames, kie, _ = _run(scenes, photos={"hero": "/m/hero.jpg"})

    assert len(kie.calls[0]["input"]["image_input"]) == 1
    assert frames[0]["frame_url"]
