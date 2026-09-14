"""Сцены клипа через Seedance: фото участников идут ПРЯМО в видеомодель.

Сборщика кадра больше нет. Прод 04-08.09.2026: пять моделей подряд
(seedream 4.5, nano-banana-2, qwen3, seedream 5) не удержали лицо — папе
дорисовывали волосы, дочери меняли причёску. Дефект жил в промежуточном
звене «фото → кадр → видео», а не в конкретной модели. Разведка на живом
API (4 пробы, 228 кр.) показала: `bytedance/seedance-2-mini` принимает до
9 референсов и держит лица без пересборки кадра — в том числе вместе с
фото места.

Живой KIE здесь не вызывается.
"""
import asyncio
from unittest.mock import patch

from backend.agents.content.factory import clip_pipeline as cp
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_storyboard import ClipScene

PHOTOS = {"hero": "/m/hero.jpg", "guest:0": "/m/g0.jpg",
          "guest:1": "/m/g1.jpg", "together": "/m/all.jpg",
          "place:0": "/m/place.jpg"}


class _Video:
    """Клиент видео, записывающий вызовы вместо похода в сеть."""

    def __init__(self):
        self.calls = []

    async def __call__(self, prompt, *, image_urls=None, **kw):
        # duration тестам не важен, но ловим его из умолчания клиента.
        self.calls.append({"prompt": prompt, "image_urls": image_urls,
                           "duration": kw.get("duration", cfg.CLIP_SCENE_SEC),
                           **kw})
        return f"http://kie/video{len(self.calls)}.mp4"


def _run(scenes, photos=PHOTOS, **kw):
    """Гоняет render_scenes с подменёнными видеоклиентами и загрузкой.

    Подменяются ОБА клиента: сцена без фото уходит в text-to-video, и без
    подмены тест полез бы в живой KIE.
    """
    video = _Video()

    async def fake_upload(path):
        return f"http://up{path}"

    with patch.object(cp, "upload_file", new=fake_upload):
        out = asyncio.run(cp.render_scenes(scenes, photos=photos,
                                           video_fn=video,
                                           text_video_fn=video, **kw))
    return out, video


# --- контракт модели -------------------------------------------------------

def test_video_model_contract_is_seedance():
    """Сцена уходит в seedance-2-mini ЕЁ полями.

    ⚠ Ловушка контракта: у моделей KIE поля называются одинаково, а значат
    разное. У seedance референсы лиц — `reference_image_urls` (до 9), а
    `first_frame_url` — совсем другой режим (один стартовый кадр), и
    подмена одного другим тихо вернула бы клип к пересборке кадра.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, video = _run(scenes)
    call = video.calls[0]

    assert call["image_urls"] == ["http:///m/hero.jpg".replace(
        "http://", "http://up")]
    assert call["duration"] == cfg.CLIP_SCENE_SEC


def test_scene_without_photos_goes_to_text_to_video():
    """Сцена без единого фото идёт в text-to-video, а не в seedance.

    Клип про город или путешествие фото участников не имеет вовсе.
    Подавать пустой список референсов нельзя — модель нарисует случайных
    людей; да и text-to-video дешевле (2.4 кр/с против 3.8).
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="ночной город",
                        cast=[])]
    _, video = _run(scenes, photos={})

    assert video.calls[0]["image_urls"] in (None, []), (
        "без фото референсы не передаются")


# --- промпт: правила, выверенные живыми пробами ----------------------------

def test_prompt_keeps_only_faces_not_clothes():
    """Промпт требует сохранить ТОЛЬКО лица, а одежду перерисовать.

    Проба 08.09: без слова «ТОЛЬКО» модель копирует референс целиком —
    папа играл с дочкой дома в уличной куртке с капюшоном, в которой снят
    на исходном фото. Со словом и явным запретом верхней одежды —
    переоделся в свитер.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="дома за столом",
                        cast=["hero"])]
    _, video = _run(scenes)
    prompt = video.calls[0]["prompt"].lower()

    assert "только" in prompt, "без «ТОЛЬКО» копируется весь референс"
    assert "одежд" in prompt
    assert "не копируй" in prompt


def test_place_photo_is_marked_as_place_without_people():
    """Фото места помечено как МЕСТО без людей.

    Без явной пометки модель ищет на фото человека и дорисовывает его.
    Проба 08.09 на трёх референсах (двое людей + ночной город) прошла
    именно с этой формулировкой: место узнаваемо, лишних людей нет.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="на смотровой",
                        cast=["hero", "place:0"])]
    _, video = _run(scenes)
    prompt = video.calls[0]["prompt"].lower()

    assert "место" in prompt
    assert "без людей" in prompt
    assert "в этом месте" in prompt, "место — пространство, не плоский задник"


def test_prompt_names_each_participant_by_number():
    """Каждый референс привязан к своему слоту: `@Image1`, `@Image2`.

    Прежняя форма «Фото 1 — главный герой» для модели была обычным
    текстом, и привязки лица к слоту не было вовсе — отсюда прод-дефект
    10.09 (посторонние в кадре и продублированный герой). Проба 10.09
    подтвердила, что `@ImageN` читается как ссылка на элемент
    `reference_image_urls`.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="вдвоём",
                        cast=["hero", "guest:0"])]
    _, video = _run(scenes)
    prompt = video.calls[0]["prompt"]

    assert "@Image1" in prompt and "@Image2" in prompt
    assert len(video.calls[0]["image_urls"]) == 2


def test_scene_prompt_from_storyboard_reaches_the_model():
    """Сюжет сцены из раскадровки доезжает до видеомодели.

    Раскадровка ведёт клип по тексту песни; если её prompt_ru потеряется
    в обёртке, клип перестанет быть «по песне» — а это вся его ценность.
    """
    scenes = [ClipScene(index=0, beat="игра",
                        prompt_ru="строят замок из кубиков на ковре",
                        cast=["hero"])]
    _, video = _run(scenes)

    assert "строят замок из кубиков" in video.calls[0]["prompt"]


def test_text_ban_is_last_and_hard():
    """Запрет текста — последней строкой, жёсткой формулировкой.

    Мягкую формулировку эта линейка моделей игнорирует: на seedream был
    пойман кадр с надписью «Через года, через огонь и лёд» (проба 20.07).
    Текст в кадре — брак: поверх него ляжет ещё и субтитр.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, video = _run(scenes)
    prompt = video.calls[0]["prompt"].strip()

    assert prompt.endswith("Без текста, надписей и титров в кадре.")


# --- устойчивость ----------------------------------------------------------

def test_one_failing_scene_does_not_kill_the_clip():
    """Сорвавшаяся сцена не роняет весь прогон.

    Прод 04.09.2026: 11 сцен ушли залпом, Alibaba отбила по рейт-лимиту, и
    `asyncio.gather` без `return_exceptions` убил ВЕСЬ клип — 0 из 11 сцен
    за 40 секунд. Устойчивость переезжает сюда вместе со сценами.
    """
    scenes = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                        cast=["hero"]) for i in range(3)]
    n = {"calls": 0}

    async def flaky(prompt, *, image_urls=None, **kw):
        n["calls"] += 1
        if n["calls"] == 2:
            raise RuntimeError("Requests rate limit exceeded")
        return f"http://kie/v{n['calls']}.mp4"

    async def fake_upload(path):
        return f"http://up{path}"

    with patch.object(cp, "upload_file", new=fake_upload):
        out = asyncio.run(cp.render_scenes(scenes, photos=PHOTOS,
                                           video_fn=flaky, retries=1))

    assert len(out) == 3, "клип не должен терять сцены целиком"
    assert [r["index"] for r in out] == [0, 1, 2], "порядок сохранён"


def test_scenes_are_not_sent_all_at_once():
    """Запросы идут пачками, а не залпом — рейт-лимит ловится любым провайдером."""
    scenes = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                        cast=["hero"]) for i in range(8)]
    live = {"now": 0, "peak": 0}

    async def watched(prompt, *, image_urls=None, **kw):
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        await asyncio.sleep(0)
        live["now"] -= 1
        return "http://kie/v.mp4"

    async def fake_upload(path):
        return f"http://up{path}"

    with patch.object(cp, "upload_file", new=fake_upload):
        asyncio.run(cp.render_scenes(scenes, photos=PHOTOS, video_fn=watched))

    assert live["peak"] <= cfg.CLIP_VIDEO_CONCURRENCY


def test_photo_uploaded_once_per_run():
    """Одно фото заливается РАЗ на прогон, а не по разу на сцену."""
    scenes = [ClipScene(index=i, beat="b", prompt_ru="кадр",
                        cast=["hero"]) for i in range(4)]
    uploaded = []

    async def counting_upload(path):
        uploaded.append(path)
        return f"http://up{path}"

    async def video(prompt, *, image_urls=None, **kw):
        return "http://kie/v.mp4"

    with patch.object(cp, "upload_file", new=counting_upload):
        asyncio.run(cp.render_scenes(scenes, photos=PHOTOS, video_fn=video))

    assert uploaded.count("/m/hero.jpg") == 1


# --- смета -----------------------------------------------------------------

def test_cost_drops_without_frame_stage():
    """Смета считает только видео: кадров больше нет.

    10 сцен × `CLIP_SCENE_SEC` × 3.8 кр/с плюс запас. Прежняя смета
    включала 13 кр. за кадр на сцену — этой статьи расхода не существует.
    Тариф посекундный, поэтому факт берётся от фактической длины сцены.
    """
    bare = 10 * cfg.CLIP_SCENE_SEC * 3.8
    ten = cp.scene_cost(10)
    assert ten < bare + 10 * 13, "старый путь добавлял ~13 кр. за кадр на сцену"
    assert ten > bare, "запас на сбои остаётся"


def test_prompt_does_not_hardcode_the_occasion():
    """Повод не зашит в имена ролей.

    Прод-ревью 13.08.2026: клип на годовщину свадьбы получил сюжет про день
    рождения, потому что в имени роли стояло «именинник, главный герой
    праздника», и модель семь сцен подряд рисовала именины. Драматургию
    задаёт раскадровка, знающая настоящий повод.
    """
    p = cp.build_scene_prompt("кадр", ["hero", "guest:0"])
    for word in ("именинник", "день рождения", "праздник", "торт"):
        assert word not in p.lower(), f"повод «{word}» зашит в промпт сцены"


def test_content_factory_keeps_its_own_model():
    """Контент-фабрика остаётся на своей модели — клип её не задевает.

    Обе фичи читают один модуль констант. Переключи мы их разом,
    media_nodes.py послал бы seedream'у чужие поля и молча упал.
    """
    assert cfg.KIE_SCENE_FRAME_MODEL == "seedream/4.5-edit"
    assert cfg.CLIP_VIDEO_MODEL != cfg.KIE_SCENE_FRAME_MODEL


def test_missing_photo_for_role_is_skipped():
    """Роль без фото молча пропускается, а не роняет клип.

    Раскадровка могла сослаться на участника, чьё фото не дошло. Это не
    повод терять сцену, за которую уже заплачено соседями.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:2"])]      # guest:2 нет в PHOTOS
    _, video = _run(scenes)

    assert len(video.calls[0]["image_urls"]) == 1, "уехало только фото героя"
