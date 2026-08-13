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
    """Двое участников → в image_urls уходят ОБА фото, а не одно."""
    scenes = [ClipScene(index=0, beat="тост", prompt_ru="тост за столом",
                        cast=["hero", "guest:0"])]
    frames, kie, _ = _run(scenes)

    urls = kie.calls[0]["input"]["image_urls"]
    assert len(urls) == 2, "оба участника должны приехать референсами"
    assert frames[0]["index"] == 0
    assert frames[0]["frame_url"]


def test_reference_order_matches_prompt():
    """Порядок фото в image_urls совпадает с порядком в промпте.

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

    assert "герой" in prompt.lower()
    assert "гост" in prompt.lower()
    assert "НЕ смешивай" in prompt


def test_prompt_does_not_hardcode_birthday():
    """Слово «именинник» не зашито: повод бывает не день рождения.

    Прод-ревью 2026-08-13: клип на рубиновую свадьбу (40 лет вдвоём)
    получил сюжет про день рождения с гостями. Причина — промпт КАЖДОГО
    кадра звал героя «именинник, главный герой праздника», и модель семь
    сцен подряд рисовала именины.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"].lower()

    assert "именинник" not in prompt
    assert "праздника" not in prompt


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


def test_frame_model_contract_is_qwen():
    """Кадр клипа идёт в qwen3/pro-image-to-image ЕЁ полями.

    Ревью Михаила 2026-08-13: nano-banana-2 не удержала лицо (в первой
    сцене вместо героя чужой бородатый мужчина), на ручной пробе в KIE
    Qwen держала лучше — переключились на неё.

    ⚠ Ловушка контракта: `image_size` есть у ОБЕИХ моделей, но значит
    РАЗНОЕ. У nano-banana это разрешение ("2K"), у Qwen — пропорции
    ("9:16"), а разрешение зовётся `resolution`. Слепой перенос дал бы
    кадр в чужих пропорциях или тихий 4xx, поэтому закреплено тестом.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    payload = kie.calls[0]["input"]

    assert kie.calls[0]["model"] == cfg.CLIP_FRAME_MODEL
    assert payload["image_size"] == "9:16", "у Qwen image_size — пропорции"
    assert payload["resolution"] == cfg.CLIP_FRAME_SIZE
    # prompt_extend по умолчанию true: модель переписывает промпт по-своему
    # и может размыть запрет текста и требование сохранить лицо.
    assert payload["prompt_extend"] is False
    # negative_prompt — штатное поле Qwen под «чего в кадре быть не должно»:
    # надёжнее запретов внутри основного промпта.
    neg = payload["negative_prompt"].lower()
    assert "голова" in neg, "диспропорция головы — жалоба с прода 13.08"
    assert "текст" in neg or "надпис" in neg
    # Поля чужих моделей не должны просочиться: именно они дают 4xx.
    assert "quality" not in payload
    assert "image_input" not in payload
    assert "aspect_ratio" not in payload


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


def test_prompt_demands_correct_body_proportions():
    """Промпт требует правильных пропорций головы и тела.

    Прод 2026-08-13: «голова непропорционально телу». Причина — требование
    «лицо должно занимать заметную часть кадра»: модель понимала его
    буквально и раздувала голову, вместо того чтобы подвести камеру.
    Крупность плана задаётся планом, а не размером головы.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"]
    low = prompt.lower()

    assert "пропорц" in low, "пропорции тела должны быть оговорены явно"
    # Формулировка, из-за которой голова раздувалась, вернуться не должна.
    assert "занимать заметную часть кадра" not in low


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

    assert len(kie.calls[0]["input"]["image_urls"]) == 1
    assert frames[0]["frame_url"]
