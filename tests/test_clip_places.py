"""Клип из мест: фото видов и стоянок наравне с людьми.

Зачем. Режим песни «без героев» (плитка «💜 Что у тебя на душе») в мастере
песни был сделан давно: маршрут пропускает экраны героев и гостей, потому что
песня о настроении, городе или природе людей не имеет. А клип к такой песне
собрать было НЕЛЬЗЯ — API требовал фото героя, и запрос падал с 400 ещё до
создания задачи. Фича закрывает этот разрыв: роль `place` (фото без людей) и
режим, в котором герой не обязателен.

Решения Михаила 23.08 («как надо, так и делай»): мест максимум 3, смешанный
кадр «человек на фоне места» РАЗРЕШЁН — ради него фича и делалась.
"""
import io
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_pipeline import build_multiface_prompt
from backend.agents.content.factory.clip_storyboard import (
    _build_prompt, _fix_cast, fallback_storyboard)
from backend.api.clip import _needs_hero
from backend.db.models import Base, ClipPhoto, SongDraft
from backend.main import app

FREEFORM = "💜 Что у тебя на душе?"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "UPLOAD_DIR", tmp_path / "upload")
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(sm, "SessionLocal",
                        sm.sessionmaker(bind=engine, expire_on_commit=False))
    return TestClient(app)


def _img() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def _draft_id(event: str) -> str:
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event=event, genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=[], guests=[], track_path="/m/a.mp3")
    s.add(d)
    s.commit()
    return str(d.id)


def _post(client, did, roles: list[dict]):
    files = [("photos", (f"p{i}.jpg", _img(), "image/jpeg"))
             for i in range(len(roles))]
    return client.post(f"/clip/{did}/start", files=files,
                       data={"contact": "@m", "contact_kind": "telegram",
                             "consent": "true", "roles": json.dumps(roles)})


# --- Режим повода -----------------------------------------------------


def test_pozdravlenie_trebuet_geroya():
    """Для поздравления герой обязателен — поздравлять иначе некого."""
    assert _needs_hero("🎂 День рождения")
    assert _needs_hero("💍 Свадьба")
    assert _needs_hero("🎉 Корпоратив")


def test_svobodnyy_povod_geroya_ne_trebuet():
    """«Что у тебя на душе» — песня без героев, фото людей взять негде."""
    assert not _needs_hero(FREEFORM)
    # Примета ищется и по слову: подпись плитки в UI правят чаще, чем думают.
    assert not _needs_hero("Что у тебя на душе")


def test_pustoy_povod_schitaetsya_pozdravleniem():
    """Повод не прочитался — требуем героя.

    Безопасная сторона ошибки: лишний вопрос о фото лучше, чем клип без
    единого лица там, где ждали поздравление.
    """
    assert _needs_hero("")


# --- API --------------------------------------------------------------


def test_klip_iz_odnih_mest_prinimaetsya(client):
    """Свободный повод + только места → задача создаётся.

    Главный сценарий фичи: до неё этот запрос падал с 400 «Нужно фото
    героя», и клип к песне без героев был невозможен в принципе.
    """
    did = _draft_id(FREEFORM)
    with patch("backend.api.clip.run_clip_job",
               new=AsyncMock(return_value=None)):
        r = _post(client, did, [{"role": "place", "ord": 0},
                                {"role": "place", "ord": 1}])
    assert r.status_code == 200, r.text

    from backend.db import session as sm
    rows = sm.SessionLocal().execute(select(ClipPhoto)).scalars().all()
    assert sorted(x.role for x in rows) == ["place", "place"]


def test_pozdravlenie_bez_geroya_po_prezhnemu_400(client):
    """Для дня рождения одни места не годятся — защита не ослабла."""
    did = _draft_id("🎂 День рождения")
    r = _post(client, did, [{"role": "place", "ord": 0}])
    assert r.status_code == 400
    assert "геро" in r.json()["detail"].lower()


def test_chelovek_i_mesto_vmeste(client):
    """Смешанный состав — тот самый «вы на фоне того самого перевала»."""
    did = _draft_id(FREEFORM)
    with patch("backend.api.clip.run_clip_job",
               new=AsyncMock(return_value=None)):
        r = _post(client, did, [{"role": "hero", "ord": 0},
                                {"role": "place", "ord": 0}])
    assert r.status_code == 200, r.text


def test_mest_ne_bolshe_potolka(client):
    """Больше CLIP_MAX_PLACES мест — 400 с названным пределом."""
    did = _draft_id(FREEFORM)
    roles = [{"role": "place", "ord": i}
             for i in range(cfg.CLIP_MAX_PLACES + 1)]
    r = _post(client, did, roles)
    assert r.status_code == 400
    assert str(cfg.CLIP_MAX_PLACES) in r.json()["detail"]


# --- Раскадровка ------------------------------------------------------


def test_promt_bez_geroya_ne_pro_pozdravlenie():
    """Без героя из промпта уходит «поздравление» и правило про героя.

    Прод-ревью 13.08: слово «поздравление» в промпте заставляло модель
    сочинять праздник, которого в песне нет. Для песни о дороге или городе
    это тот же дефект в чистом виде.
    """
    p = _build_prompt("текст", event=FREEFORM, title="T", guests=0,
                      has_together=False, scenes=7, has_hero=False, places=2)
    assert "поздравлени" not in p.lower()
    assert "герой обязан быть" not in p
    assert "place:0" in p and "place:1" in p


def test_promt_s_geroem_ne_izmenilsya():
    """Поздравление осталось поздравлением — старое поведение не тронуто."""
    p = _build_prompt("текст", event="🎂 День рождения", title="T", guests=1,
                      has_together=False, scenes=7)
    assert "клипа-поздравления" in p
    assert "герой обязан быть" in p
    assert "place:" not in p


def test_fix_cast_otbivaet_nesuschestvuyuschee_mesto():
    """Ссылка на «place:5» при двух местах — брак, за такой кадр платят зря."""
    out = _fix_cast(["place:0", "place:5"], guests=0, has_together=False,
                    has_hero=False, places=2)
    assert out == ["place:0"]


def test_fix_cast_odno_mesto_na_scenu():
    """Два разных вида в одном кадре собрать нечем — остаётся первое."""
    out = _fix_cast(["place:0", "place:1"], guests=0, has_together=False,
                    has_hero=False, places=2)
    assert out == ["place:0"]


def test_fix_cast_ne_puskaet_geroya_kogda_ego_net():
    """LLM сослалась на героя, которого нет — сцену собирать не из чего."""
    out = _fix_cast(["hero", "place:0"], guests=0, has_together=False,
                    has_hero=False, places=1)
    assert out == ["place:0"]


def test_falbek_bez_geroya_ne_pro_zastolye():
    """Фолбэк без героев — места, а не прихожая с гостями и тостом.

    Прежний фолбэк намертво зашит под застолье: включившись при сбое LLM,
    он дал бы клип про день рождения к песне о дороге.
    """
    scenes = fallback_storyboard(guests=0, has_together=False,
                                 has_hero=False, places=2)
    assert scenes
    joined = " ".join(s.prompt_ru for s in scenes).lower()
    assert "тост" not in joined and "гост" not in joined
    assert all(not c.startswith("hero") for s in scenes for c in s.cast)


def test_falbek_s_geroem_prezhniy():
    """С героем фолбэк тот же, что был, — регресса нет."""
    scenes = fallback_storyboard(guests=1, has_together=False)
    assert any("hero" in s.cast for s in scenes)


# --- Сборка кадра -----------------------------------------------------


def test_promt_kadra_mesta_ne_prosit_lico():
    """Кадр из одних мест не требует лиц и запрещает людей.

    «На референс-фото РАЗНЫЕ люди» для фото вида — прямая ложь модели: она
    начнёт искать там человека и дорисует его.
    """
    p = build_multiface_prompt("дорога на рассвете", ["place:0"])
    assert "РАЗНЫЕ люди" not in p
    assert "НЕТ ЛЮДЕЙ" in p
    assert "МЕСТО" in p


def test_promt_smeshannogo_kadra_derzhit_oboe():
    """Человек на фоне места: лицо сохраняем, место — как пространство."""
    p = build_multiface_prompt("герой у моря", ["hero", "place:0"])
    assert "лиц" in p.lower()            # лицо человека сохраняем
    assert "В ЭТОМ МЕСТЕ" in p           # место не плоский задник
    assert "Людей в кадре ровно 1" in p


def test_smeshannyy_kadr_prosit_odno_izobrazhenie():
    """Смешанный промпт требует ОДИН кадр, а не набор вариантов.

    Живая проба 23.08: формулировка «референс-фото ДВУХ ВИДОВ» была понята
    как «отдай два варианта» — модель вернула два кадра, склеенных по
    вертикали в один файл. Такой кадр уходит в видео как есть и портит
    сцену. Контрольный кадр старым промптом склейки не дал, то есть виновата
    была формулировка, а не модель.
    """
    p = build_multiface_prompt("герой у моря", ["hero", "place:0"])
    assert "ОДИН цельный кадр" in p
    assert "НЕ коллаж" in p
    assert "двух видов" not in p.lower()


def test_negative_prompt_zapreschaet_kollazh():
    """Второй рубеж против склейки — не зависит от формулировки промпта."""
    from backend.agents.content.factory.clip_pipeline import (
        CLIP_NEGATIVE_PROMPT)
    assert "коллаж" in CLIP_NEGATIVE_PROMPT
    assert "несколько кадров в одном" in CLIP_NEGATIVE_PROMPT


def test_promt_tolko_lyudey_ne_izmenilsya():
    """Кадр без мест собирается ровно как раньше."""
    p = build_multiface_prompt("тост", ["hero", "guest:0"])
    assert "На референс-фото — РАЗНЫЕ люди" in p
    assert "МЕСТО" not in p


def test_kadr_mesta_snimaetsya_shiroko():
    """Требование крупного плана — про лица; вид просят снять широко.

    Иначе от места остаётся кусок стены: правило «камера близко» писалось
    под портреты и на пейзаже работает против нас.
    """
    p = build_multiface_prompt("панорама гор", ["place:0"])
    assert "камера близко к людям" not in p
    assert "место видно" in p.lower()


def test_zapret_teksta_deystvuet_vo_vseh_vetkah():
    """Текст в кадре — брак в любом составе: поверх ляжет ещё и субтитр."""
    for cast in (["place:0"], ["hero", "place:0"], ["hero"]):
        assert "БЕЗ ЕДИНОЙ БУКВЫ" in build_multiface_prompt("кадр", cast)


# --- Ключи фото -------------------------------------------------------


def test_klyuch_mesta_numeruetsya():
    """Три места дают три РАЗНЫХ ключа.

    Без номера все они схлопнулись бы в один ключ `place`, и в клип попало
    бы только последнее фото — молча, без единой ошибки.
    """
    from backend.agents.content.factory.clip_job import _photo_key
    keys = {_photo_key("place", i) for i in range(3)}
    assert keys == {"place:0", "place:1", "place:2"}
    assert _photo_key("hero", 0) == "hero"
    assert _photo_key("together", 0) == "together"
