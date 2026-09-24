"""Хвост длинной песни закрывается ПОВТОРОМ готовых сцен, а не стоп-кадром.

Прод 19.09.2026 (клип у Демона): песня оказалась длиннее, чем клип
способен покрыть. Сцен заказано 14 из 14 — потолок, — покрытие 139.5 с,
и остаток зритель смотрел ЗАСТЫВШУЮ картинку около полутора минут.

Идея Михаила 24.09: в песне припевы повторяются, и на повторе музыки
повтор кадра читается как приём, а не как экономия. Сцены уже оплачены,
повтор стоит 0 кредитов — в отличие от 38 кр. (19 ₽) за новую сцену.
"""
from backend.agents.content.factory import clip_pipeline as cp


def test_reprise_picks_scenes_from_start_not_end():
    """Повторяем сцены из НАЧАЛА клипа, а не последнюю подряд.

    Последняя сцена уже на экране: поставить её же следом — видимая
    склейка на одном кадре. Из начала берётся «визитная» сцена, и на
    припеве она смотрится возвращением темы.
    """
    picked = cp.pick_reprise_scenes(total=14, need_sec=40.0, scene_sec=10.0)
    assert picked, "хвост не закрыт ни одной сценой"
    assert 13 not in picked, "последняя сцена повторена сразу за собой"
    assert min(picked) < 7, f"сцены взяты не из начала: {picked}"


def test_reprise_covers_requested_gap():
    """Сцен берётся столько, чтобы закрыть дыру."""
    picked = cp.pick_reprise_scenes(total=14, need_sec=40.0, scene_sec=10.0)
    assert len(picked) * 10.0 >= 40.0


def test_reprise_does_not_repeat_same_scene_twice_in_row():
    """Одна сцена не идёт дважды подряд — это читается как зависание."""
    picked = cp.pick_reprise_scenes(total=14, need_sec=90.0, scene_sec=10.0)
    for a, b in zip(picked, picked[1:]):
        assert a != b, f"сцена {a} повторена подряд: {picked}"


def test_short_gap_needs_no_reprise():
    """Дыра меньше сцены повтором не закрывается — на то есть наезд.

    Вставлять десятисекундную сцену ради трёх секунд значит удлинить клип
    сверх песни; остаток добирается наездом, как и раньше.
    """
    assert cp.pick_reprise_scenes(total=14, need_sec=3.0, scene_sec=10.0) == []


def test_reprise_needs_enough_scenes_to_choose_from():
    """Клип из двух сцен повторять нечем — возвращаем пусто.

    Повтор в таком клипе заметен сразу: зритель видел обе сцены только
    что. Лучше честный наезд.
    """
    assert cp.pick_reprise_scenes(total=2, need_sec=30.0, scene_sec=10.0) == []


def test_reprise_order_is_not_random():
    """Порядок повторов устойчив: один и тот же вход даёт один выход.

    Клип пересобирается при повторном запуске, и «каждый раз по-новому»
    мешало бы разбирать жалобы на конкретный прогон.
    """
    a = cp.pick_reprise_scenes(total=14, need_sec=60.0, scene_sec=10.0)
    b = cp.pick_reprise_scenes(total=14, need_sec=60.0, scene_sec=10.0)
    assert a == b


def test_reprise_capped_by_available_scenes():
    """Дыру в пять минут не закрываем бесконечным повтором.

    Повторять один и тот же материал больше одного круга — клип из
    зацикленных кадров. Остаток честно уходит в наезд и в лог.
    """
    picked = cp.pick_reprise_scenes(total=6, need_sec=300.0, scene_sec=10.0)
    assert len(picked) <= 6


# --- Вставка повторов в монтаж -----------------------------------------


def test_repeat_scenes_appends_copies(tmp_path):
    """Повторы дописываются в конец, исходные сцены не трогаются."""
    paths = []
    for i in range(6):
        p = tmp_path / f"norm_{i}.mp4"
        p.write_bytes(b"scene" + bytes([i]))
        paths.append(str(p))
    durations = [10.0] * 6
    before = list(paths)

    gained = cp._repeat_scenes(paths, durations, gap=40.0, workdir=tmp_path)

    assert gained > 0, "повтор ничего не добрал"
    assert paths[:6] == before, "исходные сцены подменены"
    assert len(paths) == len(durations), "пути и длительности разъехались"
    assert len(paths) > 6, "повторы не дописаны"


def test_repeat_scenes_reuses_path_without_copying(tmp_path):
    """Путь переиспользуется, файл не копируется.

    `build_concat_cmd` отдаёт каждый путь отдельным `-i`, и один файл
    дважды ffmpeg принимает штатно. Копия стоила бы лишних мегабайт на
    диске прогона и требовала бы, чтобы файл к этому моменту существовал —
    а на стадии монтажа сцены ещё могут собираться.
    """
    paths = [str(tmp_path / f"norm_{i}.mp4") for i in range(6)]
    durations = [10.0] * 6

    cp._repeat_scenes(paths, durations, gap=20.0, workdir=tmp_path)

    # Повторы — это те же пути, что уже есть в списке.
    for p in paths[6:]:
        assert p in paths[:6], f"повтор ссылается на чужой файл: {p}"
    assert not list(tmp_path.glob("reprise_*")), "файлы всё-таки копируются"


def test_repeat_scenes_noop_on_short_clip(tmp_path):
    """Короткий клип не повторяем — списки остаются нетронутыми."""
    paths = [str(tmp_path / "a.mp4"), str(tmp_path / "b.mp4")]
    durations = [10.0, 10.0]
    assert cp._repeat_scenes(paths, durations, 30.0, tmp_path) == 0.0
    assert len(paths) == 2 and len(durations) == 2
