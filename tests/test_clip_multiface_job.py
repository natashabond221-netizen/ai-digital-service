"""ClipJob на нескольких фото: приём, копии, уборка."""
import asyncio
import uuid as _uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_storyboard import ClipScene
from backend.db.models import Base, ClipJob, ClipPhoto, SongDraft


def _factory():
    """SQLite in-memory с внешними ключами: каскад иначе не сработает."""
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    from backend.db import session as sm
    return sm.sessionmaker(bind=engine, expire_on_commit=False)


def _draft(fac):
    s = fac()
    d = SongDraft(event="день рождения", genre="pop",
                  lyrics="[verse]\nСтрока раз\nСтрока два\n",
                  heroes=[], guests=[], track_path="/media/song/a.mp3",
                  title="Родному")
    s.add(d)
    s.commit()
    return str(d.id)


def _photos(tmp_path, n=3):
    """Кладёт n настоящих файлов и отдаёт список (path, role, ord)."""
    out = []
    for i in range(n):
        p = tmp_path / f"p{i}.jpg"
        p.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")
        role = "hero" if i == 0 else "guest"
        out.append((str(p), role, 0 if i == 0 else i - 1))
    return out


def _patched_run(cj):
    """Подменяет весь платный конвейер клипа."""
    storyboard = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                            cast=["hero"]) for i in range(6)]
    return (
        patch.object(cj, "build_clip_storyboard",
                     new=AsyncMock(return_value=storyboard)),
        patch.object(cj, "render_scenes", new=AsyncMock(return_value=[
            {"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
            for i in range(6)])),
        patch.object(cj, "assemble_clip",
                     new=AsyncMock(return_value="/media/clip/final.mp4")),
        patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)),
    )


def test_create_job_writes_every_photo_with_role(tmp_path):
    """Три фото с ролями → три строки clip_photos."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 3), session_factory=fac)

    rows = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
        .order_by(ClipPhoto.role, ClipPhoto.ord)).scalars().all()
    assert [(r.role, r.ord) for r in rows] == [
        ("guest", 0), ("guest", 1), ("hero", 0)]


def test_every_photo_is_copied_not_referenced(tmp_path):
    """Каждое фото копируется в папку прогона — оригиналы неприкосновенны.

    Реальный инцидент 2026-07-20: прогон получил путь к фото на Рабочем
    столе и стёр личный файл. Копия делает уборку безопасной.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    originals = _photos(tmp_path, 3)
    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=originals, session_factory=fac)

    rows = fac().execute(select(ClipPhoto)
                         .where(ClipPhoto.job_id == _uuid.UUID(jid))).scalars().all()
    stored = {r.path for r in rows}
    assert stored.isdisjoint({p for p, _, _ in originals}), \
        "в задачу должны лечь КОПИИ, не оригиналы"
    assert all(Path(p).exists() for p in stored), "копии сделаны до старта"


def test_all_copies_removed_after_success(tmp_path):
    """По завершении стёрты ВСЕ копии, пути в БД обнулены."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    originals = _photos(tmp_path, 3)
    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=originals, session_factory=fac)
    copies = [r.path for r in fac().execute(select(ClipPhoto)).scalars().all()]

    p1, p2, p3, p4 = _patched_run(cj)
    with p1, p2, p3, p4:
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert fac().get(ClipJob, _uuid.UUID(jid)).status == "done"
    assert all(not Path(c).exists() for c in copies), "копии должны быть стёрты"
    assert all(r.path is None for r in
               fac().execute(select(ClipPhoto)).scalars().all())
    assert all(Path(p).exists() for p, _, _ in originals), "оригиналы целы"


def test_all_copies_removed_after_failure(tmp_path):
    """Сборка упала — чужие лица всё равно не остаются на диске."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    originals = _photos(tmp_path, 3)
    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=originals, session_factory=fac)
    copies = [r.path for r in fac().execute(select(ClipPhoto)).scalars().all()]

    async def _boom(*a, **k):
        raise RuntimeError("kie down")

    with patch.object(cj, "build_clip_storyboard", side_effect=_boom):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert fac().get(ClipJob, _uuid.UUID(jid)).status == "failed"
    assert all(not Path(c).exists() for c in copies)
    assert all(Path(p).exists() for p, _, _ in originals), "оригиналы целы"


def test_photo_outside_clip_dir_is_not_deleted(tmp_path):
    """Путь вне папки клипа конвейер не трогает — защита от чужих файлов."""
    from backend.agents.content.factory import clip_job as cj

    outsider = tmp_path / "Рабочий стол" / "личное.jpg"
    outsider.parent.mkdir(parents=True)
    outsider.write_bytes(b"\xff\xd8\xff\xe0 personal")

    cj._drop_photo(str(outsider))
    assert outsider.exists(), "файл вне CLIP_DIR удалять нельзя"


def test_run_passes_scenes_and_photos_to_render(tmp_path):
    """Прогон идёт по новой схеме: раскадровка + фото прямо в видеомодель."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    seen = {}

    async def fake_render(scenes, *, photos, **kw):
        seen["photos"] = photos
        seen["cast"] = [s.cast for s in scenes]
        return [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
                for i in range(len(scenes))]

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 3), session_factory=fac)

    storyboard = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                            cast=["hero", "guest:0"]) for i in range(6)]
    with patch.object(cj, "build_clip_storyboard",
                      new=AsyncMock(return_value=storyboard)), \
         patch.object(cj, "render_scenes", new=fake_render), \
         patch.object(cj, "assemble_clip",
                      new=AsyncMock(return_value="/media/clip/final.mp4")), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert set(seen["photos"]) == {"hero", "guest:0", "guest:1"}, \
        "в сцены уходят фото по ролям"
    assert seen["cast"][0] == ["hero", "guest:0"], "состав сцены доезжает"


def test_storyboard_gets_actual_guest_count(tmp_path):
    """Раскадровке сообщается фактическое число гостей и наличие together."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    seen = {}

    async def fake_sb(lyrics, **kw):
        seen.update(kw)
        return [ClipScene(index=i, beat="b", prompt_ru="к", cast=["hero"])
                for i in range(6)]

    photos = _photos(tmp_path, 3)
    together = tmp_path / "all.jpg"
    together.write_bytes(b"\xff\xd8\xff\xe0 fake")
    photos.append((str(together), "together", 0))

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=photos, session_factory=fac)

    _, p2, p3, p4 = _patched_run(cj)
    with patch.object(cj, "build_clip_storyboard", new=fake_sb), p2, p3, p4:
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert seen["guests"] == 2
    assert seen["has_together"] is True


def test_scene_count_comes_from_song_duration(tmp_path):
    """Число сцен считается по длине трека, но не выше потолка.

    Прод-ревью 2026-08-13: «песня ещё не закончилась, а клип уже
    закончился». Раскадровка всегда просила 7 сцен независимо от трека.

    Правка 2026-09-08: счёт от длины остался, но сверху появился потолок —
    хвост длинной песни закрывает наезд по оплаченному кадру, а не покупка
    сцен по 57 кредитов.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    seen = {}

    async def fake_sb(lyrics, **kw):
        seen.update(kw)
        return [ClipScene(index=i, beat="b", prompt_ru="к", cast=["hero"])
                for i in range(6)]

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 1), session_factory=fac)

    _, p2, p3, p4 = _patched_run(cj)
    with patch.object(cj, "build_clip_storyboard", new=fake_sb), \
         patch.object(cj, "_probe_duration", new=lambda p: 180.0), \
         p2, p3, p4:
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert seen["scenes"] == cfg.CLIP_SCENES_HARD_MAX, \
        "3 минуты песни упираются в потолок; хвост добирается наездом"


def test_debug_scenes_really_caps_paid_scenes(tmp_path):
    """debug_scenes=2 → ровно 2 сцены уходят в генерацию.

    И LLM, и фолбэк всегда отдают 6-8 сцен, поэтому просьбой к модели
    отладочный прогон не удешевить: режем готовую раскадровку. Сцена стоит
    6.5+45 кредитов — молча сгенерить шесть вместо двух значит потратить
    чужие деньги.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    seen = {}

    async def fake_render(scenes, *, photos, **kw):
        seen["n"] = len(scenes)
        return [{"index": s.index, "path": "http://v/0.mp4", "status": "done"}
                for s in scenes]

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 2), session_factory=fac)

    p1, _, p3, p4 = _patched_run(cj)
    with p1, patch.object(cj, "render_scenes", new=fake_render), p3, p4:
        asyncio.run(cj.run_clip_job(jid, draft_id, debug_scenes=2,
                                    session_factory=fac))

    assert seen["n"] == 2


def test_job_without_photos_fails_before_paying(tmp_path):
    """Задача без единого живого фото падает ДО платных вызовов.

    Достижимо: `run_clip_job` берёт только строки с непустым path, а после
    уборки они обнулены. Повторный запуск такой задачи без этой проверки
    отправил бы в seedream пустой image_urls — модель нарисовала бы
    случайное лицо, и «успешный» клип за ~350 кредитов оказался бы про
    постороннего человека.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 2), session_factory=fac)
    # Имитируем уже убранную задачу: пути стёрты, строки на месте.
    with fac() as s:
        for row in s.execute(select(ClipPhoto)).scalars().all():
            row.path = None
        s.commit()

    paid = {"n": 0}

    async def must_not_pay(*a, **k):
        paid["n"] += 1
        return []

    with patch.object(cj, "render_scenes", new=must_not_pay):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert paid["n"] == 0, "без фото платить нельзя"
    job = fac().get(ClipJob, _uuid.UUID(jid))
    assert job.status == "failed"
    assert job.error_msg


def test_stage_names_unchanged(tmp_path):
    """Стадии SSE не переименованы — фронт завязан на их имена."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    stages = []
    orig = cj._set_stage

    def spy(sf, jid, stage, **kw):
        stages.append(stage)
        return orig(sf, jid, stage, **kw)

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 2), session_factory=fac)

    p1, p2, p3, p4 = _patched_run(cj)
    with patch.object(cj, "_set_stage", new=spy), p1, p2, p3, p4:
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    for expected in ("storyboard", "frames", "video", "assembly", "delivery"):
        assert expected in stages, f"стадия {expected} пропала"


def test_empty_balance_stops_before_paying(tmp_path):
    """Пустой баланс — ни одного платного вызова, задача в failed.

    Прод 13.08.2026: денег хватило на 5 сцен из 7. Заплатили ~370 кредитов
    и не получили ничего — недособранный клип бесполезен целиком. Проверка
    обязана стоять ДО сборки кадров, иначе она бессмысленна.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 2), session_factory=fac)

    paid = {"n": 0}

    async def must_not_pay(*a, **k):
        paid["n"] += 1
        return []

    p1, _, p3, p4 = _patched_run(cj)
    with p1, patch.object(cj, "render_scenes", new=must_not_pay), p3, p4, \
         patch("backend.agents.content.factory.clip_pipeline.fetch_credits",
               new=AsyncMock(return_value=0)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert paid["n"] == 0, "на пустом балансе платить нельзя"
    job = fac().get(ClipJob, _uuid.UUID(jid))
    assert job.status == "failed"
    # Причина названа пользователю: сколько есть и сколько нужно.
    assert "кредит" in (job.error_msg or "")


def test_storyboard_gets_song_mood(tmp_path):
    """Настроение песни доезжает из драфта до раскадровки.

    Картинка не должна спорить с музыкой: весёлая песня с меланхоличным
    клипом — тот же дефект настроения, только визуальный.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    seen = {}

    async def fake_sb(lyrics, **kw):
        seen.update(kw)
        return [ClipScene(index=i, beat="b", prompt_ru="к", cast=["hero"])
                for i in range(6)]

    s = fac()
    d = SongDraft(event="🥂 Встреча друзей", genre="pop",
                  lyrics="[verse]\nСтрока раз\n", heroes=[], guests=[],
                  track_path="/media/song/a.mp3", title="Родному",
                  mood="весёлая")
    s.add(d)
    s.commit()
    draft_id = str(d.id)

    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 1), session_factory=fac)

    _, p2, p3, p4 = _patched_run(cj)
    with patch.object(cj, "build_clip_storyboard", new=fake_sb), p2, p3, p4:
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert seen["mood"] == "весёлая"
