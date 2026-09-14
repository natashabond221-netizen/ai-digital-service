"""Разбор демо-клипа 2026-09-14 (Аня и Максим, свадьба): клип не знал, кто есть кто.

Три дефекта одного прогона, у всех одна причина — в раскадровку не
доезжало ни одного поля участника, только ЧИСЛО гостей:

1. Действия перепутаны местами. В анкете кофе варит Максим, а в кадре на
   75-й секунде под титром «Он — тихой силой» кофе варит Аня. Модель не
   ошиблась — ей просто не сказали, кто из них кто.
2. Говорящие головы: сцена — лицо крупным планом, человек улыбается в
   камеру и ничего не делает (100-я секунда). Сцене нечего было показать,
   кроме лица: привычек участника раскадровщик не видел.
3. Сцена без людей: пейзаж с домами и рекой, ни одного героя.

Имена при этом в системе БЫЛИ — но доезжали только до промпта СЦЕНЫ
(`build_scene_prompt`, привязка `@ImageN`), а до раскадровки, которая
раздаёт действия, не доходили.
"""
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.assembler import XF
from backend.agents.content.factory.clip_job import cast_from_draft
from backend.agents.content.factory.clip_storyboard import (
    _build_prompt, scenes_for_song)
from backend.agents.content.factory.name_gender import gender_of


# --- 1. Участники доезжают до раскадровки -----------------------------

def test_imena_uchastnikov_popadayut_v_promt():
    """Без имени раскадровщик не мог назначить действие конкретному лицу."""
    cast = [
        {"role": "hero", "name": "Максим", "gender": "m"},
        {"role": "guest:0", "name": "Аня", "gender": "f"},
    ]
    prompt = _build_prompt("текст песни", event="свадьба", title="Наша",
                           cast=cast, has_together=False, scenes=9)
    assert "Максим" in prompt
    assert "Аня" in prompt


def test_privychki_popadayut_v_promt():
    """Привычки — то, что человек ДЕЛАЕТ; из них и берётся действие сцены.

    Они уже собираются в анкете (`Hero.habits`) и уходят в промпт песни
    (`song_prompts`), но до клипа не доезжали — отсюда говорящие головы.
    """
    cast = [
        {"role": "hero", "name": "Максим", "gender": "m",
         "habits": "варит кофе по утрам, чинит всё в доме"},
        {"role": "guest:0", "name": "Аня", "gender": "f",
         "habits": "поёт на кухне, фотографирует всё подряд"},
    ]
    prompt = _build_prompt("текст", event="свадьба", title="Наша",
                           cast=cast, has_together=False, scenes=9)
    low = prompt.lower()
    assert "варит кофе по утрам" in low
    assert "поёт на кухне" in low


def test_kofe_privyazan_k_svoemu_cheloveku():
    """Главный дефект: привычка обязана стоять В ОДНОЙ СТРОКЕ со своим именем.

    Если привычки перечислены общим списком в стороне от имён, модель
    снова раздаст их наугад — ровно так Аня и стала варить кофе.
    """
    cast = [
        {"role": "hero", "name": "Максим", "gender": "m",
         "habits": "варит кофе по утрам"},
        {"role": "guest:0", "name": "Аня", "gender": "f",
         "habits": "поёт на кухне"},
    ]
    prompt = _build_prompt("текст", event="свадьба", title="Наша",
                           cast=cast, has_together=False, scenes=9)
    maks = next(ln for ln in prompt.splitlines() if "Максим" in ln).lower()
    anya = next(ln for ln in prompt.splitlines() if "Аня" in ln).lower()
    assert "варит кофе по утрам" in maks
    assert "поёт на кухне" not in maks
    assert "поёт на кухне" in anya
    assert "варит кофе" not in anya


def test_pol_popadaet_v_promt():
    """Без пола «он» и «она» в песне не на кого лечь."""
    cast = [
        {"role": "hero", "name": "Максим", "gender": "m"},
        {"role": "guest:0", "name": "Аня", "gender": "f"},
    ]
    prompt = _build_prompt("текст", event="свадьба", title="Наша",
                           cast=cast, has_together=False, scenes=9)
    maks = next(ln for ln in prompt.splitlines() if "Максим" in ln)
    anya = next(ln for ln in prompt.splitlines() if "Аня" in ln)
    assert "мужчина" in maks
    assert "женщина" in anya


def test_bezymyannyy_uchastnik_ne_lomaet_promt():
    """Карточка без имени — законный случай: роль остаётся безличной."""
    cast = [{"role": "hero", "name": "", "gender": None},
            {"role": "guest:0", "name": "", "gender": None}]
    prompt = _build_prompt("текст", event="день рождения", title="Песня",
                           cast=cast, has_together=False, scenes=9)
    assert '"hero"' in prompt
    assert '"guest:0"' in prompt


def test_rol_gostya_idet_v_promt_vmesto_privychek():
    """У гостя полей `habits` нет вовсе — есть `role` («кем приходится»).

    Опора на действие для гостя берётся оттуда: «брат», «подруга» тоже
    говорят раскадровщику, кого и как показывать.
    """
    cast = [{"role": "guest:0", "name": "Игорь", "gender": "m",
             "kinship": "брат героя"}]
    prompt = _build_prompt("текст", event="юбилей", title="Песня",
                           cast=cast, has_together=False, scenes=9)
    igor = next(ln for ln in prompt.splitlines() if "Игорь" in ln).lower()
    assert "брат героя" in igor


# --- 2. Порядок cast — инвариант @ImageN ------------------------------

def test_poryadok_rolej_v_promte_ne_izmenilsya():
    """ИНВАРИАНТ: роли идут hero → guest:N → together → place:N.

    `build_scene_prompt` нумерует слот `@ImageN` по позиции роли в
    `cast`, а `render_scenes` строит `refs` тем же проходом. Разрыв
    связи молча выкидывает участника из промпта целиком
    (`tests/test_clip_image_refs.py`).
    """
    cast = [
        {"role": "hero", "name": "Максим", "gender": "m"},
        {"role": "guest:0", "name": "Аня", "gender": "f"},
        {"role": "guest:1", "name": "Игорь", "gender": "m"},
    ]
    prompt = _build_prompt("текст", event="свадьба", title="Наша",
                           cast=cast, has_together=True, scenes=9, places=2)
    order = [ln.split("—")[0] for ln in prompt.splitlines()
             if ln.startswith('"')]
    keys = [o.strip().strip('"') for o in order]
    assert keys == ["hero", "guest:0", "guest:1", "together",
                    "place:0", "place:1"]


def test_cast_from_draft_soblyudaet_poryadok_photo_keys():
    """Состав строится тем же проходом, что и ключи фото.

    Иначе имя село бы на чужое лицо: `photos` — словарь, а слоты
    считаются по позиции.
    """
    cast = cast_from_draft(
        photo_keys=["hero", "guest:0", "guest:1"],
        heroes=[{"card_id": "h1", "name": "Максим", "gender": "m",
                 "habits": "варит кофе"},
                {"card_id": "h2", "name": "Аня", "gender": "f",
                 "habits": "поёт на кухне"}],
        guests=[{"card_id": "g1", "name": "Игорь", "role": "брат"}],
        rows=[_Row("hero", "h1"), _Row("guest", "h2"), _Row("guest", "g1")])
    assert [c["role"] for c in cast] == ["hero", "guest:0", "guest:1"]
    assert cast[0]["name"] == "Максим"
    assert cast[0]["habits"] == "варит кофе"
    # Второй отмеченный ГЕРОЙ едет ролью guest, но привычки у него свои.
    assert cast[1]["name"] == "Аня"
    assert cast[1]["habits"] == "поёт на кухне"
    # Настоящий гость: привычек нет, есть родство.
    assert cast[2]["name"] == "Игорь"
    assert cast[2]["kinship"] == "брат"


class _Row:
    """Строка ClipPhoto в объёме, который читают `_photo_keys`/`cast_from_draft`."""

    def __init__(self, role: str, card_id: str, ord_: int = 0) -> None:
        self.role = role
        self.card_id = card_id
        self.ord = ord_


# --- 3. Пол по справочнику имён ---------------------------------------

def test_pol_vyvoditsya_iz_imeni():
    """Пол в анкете не спрашивался — выводим из имени по справочнику."""
    assert gender_of({"name": "Максим"}) == "m"
    assert gender_of({"name": "Анна"}) == "f"
    assert gender_of({"name": "Аня"}) == "f"


def test_yavnoe_pole_vyigryvaet_u_spravochnika():
    """Двуполые имена (Валя, Женя, Саша) решает только явное поле."""
    assert gender_of({"name": "Женя", "gender": "f"}) == "f"
    assert gender_of({"name": "Женя", "gender": "m"}) == "m"
    assert gender_of({"name": "Саша", "gender": "f"}) == "f"


def test_dvupoloe_imya_bez_polya_ostaetsya_neizvestnym():
    """Догадка о Вале хуже молчания: «он» вместо «она» — тот же дефект."""
    assert gender_of({"name": "Валя"}) is None
    assert gender_of({"name": "Женя"}) is None
    assert gender_of({"name": "Саша"}) is None


def test_neizvestnoe_imya_ne_gadaetsya_naugad():
    """Редкое или нерусское имя — пол не пишем, роль остаётся без него."""
    assert gender_of({"name": "Ли"}) is None
    assert gender_of({"name": "Кайто"}) is None


def test_pol_bez_imeni_ne_padaet():
    """Карточка без имени — законный случай."""
    assert gender_of({}) is None
    assert gender_of({"name": ""}) is None


# --- 4. Действие в каждой сцене ---------------------------------------

def test_promt_trebuet_deystviya_a_ne_portreta():
    """Дефект №2: сцены-портреты, человек улыбается в камеру и не делает ничего."""
    prompt = _build_prompt("текст", event="свадьба", title="Наша",
                           cast=[{"role": "hero", "name": "Максим"}],
                           has_together=False, scenes=9)
    assert "действие" in prompt.lower()
    assert "портрет" in prompt.lower()


def test_zapret_pustyh_kadrov_na_meste():
    """Дефект №3: пейзаж без людей. Правило было — проверяем, что не потерялось."""
    prompt = _build_prompt("текст", event="свадьба", title="Наша",
                           cast=[{"role": "hero", "name": "Максим"}],
                           has_together=False, scenes=9)
    assert "в каждой сцене обязан быть человек" in prompt


# --- 5. Сцены по 10 секунд, до 14 -------------------------------------

def test_scena_desyat_sekund():
    """Клип динамичнее: 15 с на сцену зритель читает как затянутый кадр."""
    assert cfg.CLIP_SCENE_SEC == 10
    assert cfg.CLIP_SCENES_HARD_MAX == 14


def test_chetyrnadcat_scen_pokryvayut_tipichnyy_trek():
    """14×10 − 13×0.5 = 133.5 с — типичный трек Suno (~131 с) целиком."""
    covered = 14 * cfg.CLIP_SCENE_SEC - 13 * XF
    assert covered == 133.5


def test_tipichnyy_trek_bez_dlinnogo_hvosta():
    """Критерий приёмки: хвост укладывается в CLIP_TAIL_MAX_SEC."""
    for song in (120.0, 125.0, 130.8, 133.0):
        n = scenes_for_song(song)
        covered = n * cfg.CLIP_SCENE_SEC - max(n - 1, 0) * XF
        assert song - covered <= cfg.CLIP_TAIL_MAX_SEC, f"песня {song} с"


def test_korotkaya_pesnya_ne_pokupaet_lishnih_scen():
    """Минимум прежний: короткая песня не оплачивает 14 сцен."""
    assert scenes_for_song(60.0) == cfg.CLIP_SCENES_MIN
    assert scenes_for_song(0.0) == cfg.CLIP_SCENES_MIN


def test_dlinnaya_pesnya_upiraetsya_v_potolok():
    """Длиннее покрытия — добивается наездом и замедлением, а не сценами."""
    assert scenes_for_song(300.0) == cfg.CLIP_SCENES_HARD_MAX


# --- 6. Совместное фото не затирает место --------------------------------

def test_together_ne_zatiraet_uzhe_rozdannoe_mesto():
    """Страховка `together` перезаписывала сцену целиком — вместе с местом.

    Порядок в `_parse`: сначала `_spread_places` раздаёт места по сценам
    с конца, потом страховка `together` берёт середину и присваивает ей
    состав ЦЕЛИКОМ. Если место успело лечь именно туда, оно молча
    пропадало: пользователь оплатил фото, которого не увидит.

    Ловится на трёх местах и шести сценах — там хвост доходит до
    середины. Прод-разбор 2026-09-14.
    """
    import json

    from backend.agents.content.factory.clip_storyboard import _parse

    raw = json.dumps({"scenes": [
        {"beat": f"b{i}", "prompt_ru": f"сцена {i}", "cast": ["hero"]}
        for i in range(6)]})
    scenes = _parse(raw, guests=0, has_together=True, want=6,
                    has_hero=True, places=3)

    got = {r for s in scenes for r in s.cast if r.startswith("place:")}
    assert got == {"place:0", "place:1", "place:2"}, \
        f"место потеряно: {sorted({'place:0','place:1','place:2'} - got)}"
    # Совместное фото при этом обязано остаться в клипе.
    assert any(s.cast == ["together"] for s in scenes)
