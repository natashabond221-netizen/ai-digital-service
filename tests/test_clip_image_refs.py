"""Привязка лиц к слотам референсов через `@ImageN` и запрет посторонних.

Прод-ревью 2026-09-10 на живом клипе (7 сцен, ~500 кр.) вскрыло два дефекта:
в кадре появились ПОСТОРОННИЕ люди, которых не было ни на одном фото (юноша
и блондинка у костра), а в другой сцене герой продублирован — три человека
из двух референсов.

Причина: `build_scene_prompt` писал «Фото 1 — главный герой». Для модели это
обычный русский текст, а не ссылка на элемент `reference_image_urls`, поэтому
привязки лица к слоту не было вовсе — кого куда ставить, модель решала сама.

Живая проба 10.09.2026 (`scripts/probe_seedance_refs.py`, 114 кр., артефакты
в `scratchpad/multiface/seedance_refs/`) сравнила два промпта на одной сцене
и одних фото: вариант с именованными ролями + `@Image1`/`@Image2` + жёстким
запретом посторонних СОБЛЮЛ заданную расстановку слева/справа. Это и есть
доказательство, что `@ImageN` понят как ссылка на слот массива.
"""
from backend.agents.content.factory import clip_pipeline as cp

build_scene_prompt = cp.build_scene_prompt


# --- Блок 1: привязка @ImageN -----------------------------------------


def test_prompt_binds_each_face_to_its_image_slot():
    """Каждое лицо привязано к своему слоту: `@Image1`, `@Image2`.

    Голый порядок «Фото 1 — герой» модель читала как текст. Проба 10.09
    показала: со ссылкой на слот расстановка соблюдается, значит ссылка
    понята.
    """
    p = build_scene_prompt("вдвоём у воды", ["hero", "guest:0"])
    assert "@Image1" in p
    assert "@Image2" in p


def test_names_stand_by_their_own_slots():
    """Имя из черновика стоит при СВОЁМ слоте, а не при соседнем.

    Вендорские гайды: `groom references @Image1` держит лицо лучше голого
    индекса — иначе похожие лица усредняются в гибрид.
    """
    p = build_scene_prompt("вдвоём у воды", ["hero", "guest:0"],
                           names={"hero": "Сергей", "guest:0": "Дмитрий"})
    assert "Сергей references @Image1" in p
    assert "Дмитрий references @Image2" in p


def test_no_reference_to_a_slot_that_does_not_exist():
    """Слотов ровно столько, сколько фото: при двух нет `@Image3`.

    Регресс на «молча выкинутую фразу»: обращение к несуществующему слоту
    модель игнорирует ВМЕСТЕ СО ВСЕЙ ФРАЗОЙ — описание участника пропадает
    целиком, и лицо снова остаётся непривязанным.
    """
    p = build_scene_prompt("вдвоём", ["hero", "guest:0"])
    assert "@Image3" not in p
    assert "@Image0" not in p, "нумерация слотов начинается с 1, не с 0"


def test_slot_numbering_follows_cast_order():
    """Порядок нумерации совпадает с порядком `cast` — инвариант cast↔refs.

    В `render_scenes` `cast` и `refs` строятся ОДНИМ проходом, поэтому
    N-й слот `@ImageN` — это N-й URL. Связь неявная, и любая будущая
    сортировка или фильтрация разорвёт её молча: тест держит её явно.
    """
    p = build_scene_prompt("вдвоём", ["guest:0", "hero"],
                           names={"hero": "Сергей", "guest:0": "Дмитрий"})
    assert "Дмитрий references @Image1" in p
    assert "Сергей references @Image2" in p


def test_prompt_without_names_falls_back_to_roles():
    """Без имён промпт собирается на ролевых обозначениях.

    Обратная совместимость: у старых задач имён в черновике может не быть
    вовсе, и клип обязан собраться.
    """
    p = build_scene_prompt("вдвоём", ["hero", "guest:0"])
    assert "главный герой references @Image1" in p
    assert "гость №1 references @Image2" in p


def test_place_slot_asks_for_the_place_not_a_face():
    """Место получает свою формулировку — про узнаваемость, не про лицо.

    «Сохрани лицо» для фото вида — прямая ложь модели: она начнёт искать
    там человека и дорисует его.
    """
    p = build_scene_prompt("дорога на рассвете", ["place:0"])
    assert "@Image1" in p
    assert "МЕСТО без людей" in p
    assert "узнаваемость" in p
    assert "сохрани ТОЛЬКО его лицо" not in p


def test_place_slot_numbering_shares_the_cast_sequence():
    """Место нумеруется в общей последовательности слотов, а не отдельно.

    `refs` в `render_scenes` — один массив на лица и места; отдельная
    нумерация мест сослалась бы на чужой слот.
    """
    p = build_scene_prompt("герой у моря", ["hero", "place:0"],
                           names={"hero": "Сергей"})
    assert "Сергей references @Image1" in p
    assert "@Image2 — МЕСТО без людей" in p


def test_spatial_layout_separates_people_in_frame():
    """Двум людям задаётся расстановка слева/справа.

    Пространственная привязка разводит людей в кадре и снижает шанс
    гибрида; в пробе 10.09 она была и соблюдалась моделью — именно её
    соблюдение и доказало, что `@ImageN` прочитан как ссылка.
    """
    p = build_scene_prompt("вдвоём", ["hero", "guest:0"],
                           names={"hero": "Сергей", "guest:0": "Дмитрий"})
    assert "слева" in p and "справа" in p


def test_single_face_gets_no_spatial_layout():
    """Одному человеку расстановка не задаётся — делить кадр не с кем."""
    p = build_scene_prompt("крупный план", ["hero"])
    assert "слева" not in p and "справа" not in p


def test_render_scenes_passes_names_into_the_prompt():
    """`render_scenes` прокидывает имена в промпт сцены.

    Имена живут в черновике песни, а знает о них только `run_clip_job`;
    без прокидки правка не доехала бы до модели.
    """
    import asyncio

    from backend.agents.content.factory.clip_storyboard import ClipScene

    calls: list[dict] = []

    async def _video(prompt, *, image_urls):
        calls.append({"prompt": prompt, "image_urls": image_urls})
        return "http://x/v.mp4"

    async def _fake_upload(path):
        return f"http://up/{path}"

    orig = cp.upload_file
    cp.upload_file = _fake_upload
    try:
        scenes = [ClipScene(index=0, beat="b", prompt_ru="вдвоём",
                            cast=["hero", "guest:0"])]
        asyncio.run(cp.render_scenes(
            scenes, photos={"hero": "/m/h.jpg", "guest:0": "/m/g.jpg"},
            names={"hero": "Сергей", "guest:0": "Дмитрий"},
            video_fn=_video, cache_dir=None))
    finally:
        cp.upload_file = orig

    assert "Сергей references @Image1" in calls[0]["prompt"]
    assert "Дмитрий references @Image2" in calls[0]["prompt"]
    assert len(calls[0]["image_urls"]) == 2


# --- Блок 2: запрет посторонних ---------------------------------------


def test_prompt_states_the_exact_headcount_and_names():
    """Явное число людей и поимённый список — против дорисованных лишних.

    Негативного поля у модели нет (контракт `generate_video_seedance`),
    запрет живёт ТОЛЬКО текстом промпта.
    """
    p = build_scene_prompt("у костра", ["hero", "guest:0"],
                           names={"hero": "Сергей", "guest:0": "Дмитрий"})
    assert "В КАДРЕ РОВНО 2 ЧЕЛОВЕКА" in p
    assert "Сергей" in p and "Дмитрий" in p


def test_prompt_forbids_strangers_and_duplicates():
    """Запрещены посторонние, массовка, фигуры на фоне и дубль человека."""
    p = build_scene_prompt("у костра", ["hero", "guest:0"])
    low = p.lower()
    assert "запрещено добавлять" in low
    for word in ("посторонних", "массовку", "прохожих", "силуэты"):
        assert word in low, f"нет запрета на «{word}»"
    assert "дважды" in low, "нет запрета показывать человека дважды"
    assert "identity drift" in low


def test_stranger_ban_sits_between_collage_ban_and_text_ban():
    """Порядок хвоста: коллаж → посторонние → текст ПОСЛЕДНЕЙ строкой.

    Позиция запрета текста выверена пробой 20.07 (мягкий вариант пропустил
    кадр с надписью) и не двигается; новый запрет встаёт ПЕРЕД ним.
    """
    p = build_scene_prompt("у костра", ["hero", "guest:0"])
    collage = p.index("коллаж")
    strangers = p.index("ЗАПРЕЩЕНО добавлять")
    text_ban = p.index("Без текста")
    assert collage < strangers < text_ban


def test_text_ban_stays_the_very_last_line():
    """Запрет текста остался последней строкой во всех составах.

    Регресс на пробу 20.07: мягкую формулировку эта линейка игнорирует,
    работает только капслок последней строкой.
    """
    for cast in (["place:0"], ["hero", "place:0"], ["hero"],
                 ["hero", "guest:0"]):
        p = build_scene_prompt("кадр", cast)
        assert p.rstrip().endswith("Без текста, надписей и титров в кадре.")


def test_place_only_scene_says_do_not_add_people_at_all():
    """Сцена только с местом просит «людей не добавляй вообще».

    «В кадре ровно 0 человек» — формулировка бессмысленная: перечислять
    некого, а число ноль модель читает как приглашение поспорить.
    """
    p = build_scene_prompt("дорога на рассвете", ["place:0"])
    assert "людей не добавляй вообще" in p.lower()
    assert "РОВНО 0" not in p


def test_collage_ban_survives_the_new_block():
    """Запрет коллажа на месте: дефект 23.08 не имеет права вернуться."""
    p = build_scene_prompt("герой у моря", ["hero", "place:0"])
    assert "ОДНО цельное видео" in p
    assert "коллаж" in p.lower()
