"""Психологический портрет героя по фото.

Портрет — украшение песни: он попадает в `Hero.bio` и оттуда в промпт.
Ронять из-за него оплаченный черновик нельзя, поэтому любой сбой даёт
пустую строку.
"""
import asyncio
import io

import pytest
from PIL import Image

from backend.agents.content.factory.photo_portrait import describe_person


class _Router:
    """Роутер-заглушка: помнит вызов, отдаёт заданный ответ."""

    def __init__(self, answer: str = "располагающий, с озорным взглядом"):
        self.answer = answer
        self.calls: list[dict] = []

    async def acomplete(self, prompt: str, **kw) -> str:
        self.calls.append({"prompt": prompt, **kw})
        return self.answer


class _DeadRouter:
    """Роутер, который падает — цепочка vision исчерпана."""

    async def acomplete(self, prompt: str, **kw) -> str:
        raise RuntimeError("vision-цепочка исчерпана")


@pytest.fixture()
def photo(tmp_path):
    """Настоящий JPEG на диске."""
    p = tmp_path / "hero.jpg"
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (40, 60, 80)).save(buf, format="JPEG")
    p.write_bytes(buf.getvalue())
    return str(p)


def test_returns_phrase(photo):
    """Обычный ход: модель ответила — получаем фразу."""
    r = _Router()
    out = asyncio.run(describe_person(photo, router=r))
    assert out == "располагающий, с озорным взглядом"
    assert r.calls[0]["task_type"] == "vision"
    assert r.calls[0]["images"], "фото обязано уйти в vision-вызов"


def test_dead_router_gives_empty_string(photo):
    """Упавший роутер → пустая строка, исключение наружу не идёт."""
    assert asyncio.run(describe_person(photo, router=_DeadRouter())) == ""


def test_broken_file_gives_empty_string(tmp_path):
    """Битый файл → пустая строка: до модели дело не доходит."""
    p = tmp_path / "broken.jpg"
    p.write_bytes(b"not an image at all")
    assert asyncio.run(describe_person(str(p), router=_Router())) == ""


def test_missing_file_gives_empty_string(tmp_path):
    """Файла нет — тоже пустая строка, без исключения."""
    assert asyncio.run(
        describe_person(str(tmp_path / "нет.jpg"), router=_Router())) == ""


def test_mood_reaches_prompt(photo):
    """Настроение песни доезжает до промпта и задаёт тон портрета."""
    r = _Router()
    asyncio.run(describe_person(photo, router=r, mood="юмористическое"))
    sent = r.calls[0]["prompt"] + r.calls[0].get("system_prompt", "")
    assert "юмористическое" in sent


def test_prompt_forbids_appearance_judgements(photo):
    """Границы заданы промптом: ни внешности, ни веса, ни возраста.

    Это не вежливость, а защита: портрет попадёт в песню, которую
    человек подарит.
    """
    r = _Router()
    asyncio.run(describe_person(photo, router=r))
    system = r.calls[0].get("system_prompt", "").lower()
    for forbidden in ("внешност", "вес", "возраст", "этнич", "здоров"):
        assert forbidden in system, f"промпт обязан запрещать «{forbidden}»"


def test_paragraph_is_trimmed_to_phrase(photo):
    """Абзац от модели сжимается до фразы: `_hero_line` склеивает через ';'."""
    long = ("Первое предложение о характере. Второе предложение. "
            "Третье предложение.")
    out = asyncio.run(describe_person(photo, router=_Router(long)))
    assert "\n" not in out
    assert len(out) <= 200


def test_empty_answer_gives_empty_string(photo):
    """Модель ответила пустотой — песня пишется без портрета."""
    assert asyncio.run(describe_person(photo, router=_Router("   "))) == ""


def test_hero_line_takes_portrait_as_detail():
    """`_hero_line` кладёт портрет в детали через ';' — канал уже готов."""
    from backend.agents.content.factory.song_prompts import build_song_prompt
    prompt = build_song_prompt({
        "event": "юбилей", "genre": "pop",
        "heroes": [{"name": "Сергей", "traits": "добрый",
                    "bio": "располагающий, с озорным взглядом"}],
        "guests": [],
    })
    assert "располагающий, с озорным взглядом" in prompt
    assert "характер: добрый" in prompt


# --- Психологический портрет вместо описи внешности --------------------


def test_prompt_asks_for_character_not_looks(photo):
    """Просим ХАРАКТЕР, а не опись кадра.

    Ревью Михаила 24.09.2026: нажал «описать по фото», и модель выдала
    опись внешности и одежды. Текст уехал в песню, песня — в раскадровку,
    и видеомодель получила словесное описание человека РЯДОМ с его фото.
    Рисовать она стала по словам, а не по лицу.

    Нужен вывод о характере: что за человек, как держится, что в нём
    чувствуется. Это песне и нужно, и в кадр не лезет.
    """
    r = _Router()
    asyncio.run(describe_person(photo, router=r))
    system = r.calls[0].get("system_prompt", "").lower()
    assert "характер" in system
    # Одежда и мимика — то, что приехало в ответе 19.09 и уехало в песню.
    for word in ("одежд", "улыб"):
        assert word in system, f"промпт обязан назвать «{word}» запрещённым"


def test_prompt_bans_clothing_and_pose(photo):
    """Одежда, поза и мимика запрещены явно.

    Прежний промпт запрещал ОЦЕНКИ внешности («красивый», «стройный»),
    но прямо ПРОСИЛ перечислять обстановку, предметы и занятие. Опись
    одежды и мимики под запрет не попадала вовсе — и приходила в ответе.
    """
    r = _Router()
    asyncio.run(describe_person(photo, router=r))
    system = r.calls[0].get("system_prompt", "").lower()
    for word in ("одежд", "поз", "мимик"):
        assert word in system, f"нет запрета на «{word}»"


def test_prompt_keeps_length_short(photo):
    """Портрет короткий: длинный текст раздувал песню.

    Песня 19.09 вышла настолько длинной, что клип не покрыл её сценами и
    замер стоп-кадром на полторы минуты (потолок покрытия — 139.5 с).
    Чем короче портрет, тем меньше материала для лишних куплетов.
    """
    r = _Router()
    asyncio.run(describe_person(photo, router=r))
    system = r.calls[0].get("system_prompt", "")
    assert "1-2" in system or "одно-два" in system.lower()


def test_portrait_length_capped():
    """Потолок длины портрета снижен: 600 символов раздували песню."""
    from backend.agents.content.factory.photo_portrait import MAX_LEN
    assert MAX_LEN <= 300, f"портрет до {MAX_LEN} символов — слишком длинный"
