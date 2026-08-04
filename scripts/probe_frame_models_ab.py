"""A/B сборщиков кадра: держат ли лица разные модели KIE на общем плане.

Задача из прода 2026-08-04: в готовом клипе лицо ребёнка в последней сцене —
не тот человек, что на загруженном фото. Причина известна и уже выверена: дрейф
черт возникает УЖЕ на кадре seedream, Grok доносит искажение честно (проба
2026-08-03, у гостьи в three_table удлинился нос, Михаил сверил t0). Чем мельче
лицо в кадре, тем вольнее модель реконструирует черты — на детском лице это
бьёт сильнее, чем на взрослом.

Проверяем ДВА рычага против одного дефекта:
  1. quality: basic (2K) → high (4K) у текущей модели — больше пикселей на лицо
     без единой строчки кода в проде, только константа;
  2. другой сборщик кадра — nano-banana-2 и seedream/5-pro.

Grok в пробе НЕ участвует намеренно: он принимает image_urls maxItems=1 и
несколько лиц собрать не может по контракту, а оживление стоит 45 кредитов
против 5–14 за кадр. Дефект живёт на кадре — там и проверяем.

СЦЕНА ОДНА НА ВСЕ ВАРИАНТЫ — это условие A/B. Прежняя проба гоняла три РАЗНЫЕ
сцены, поэтому сравнивать её кадры между собой нельзя: менялась и модель, и
композиция. Здесь единственная переменная — модель (и quality), промпт и
референсы байт в байт те же.

Взят three_table: 3 лица на общем плане — ровно та сцена, где дефект и пойман.

⚠ Контракты полей РАСХОДЯТСЯ между семействами моделей (см. VARIANTS):
seedream принимает `image_urls`, nano-banana-2 — `image_input`. Отсюда поле
image_key у варианта, а не общий payload: ровно такие грабли уже стоили нам
молчаливого HTTP 500 на Grok (duration числом против строки).

Запуск (локально, KIE_API_KEY из .env):
    .venv/bin/python scripts/probe_frame_models_ab.py

Цена прогона — ~30 кредитов за 4 варианта (см. таблицу в VARIANTS; цены
nano-banana-2 и seedream/5-pro взяты с витрины KIE и НЕ выверены кабинетом —
сверить по task_id после прогона). PROBE_VARIANT=nb2_2k гоняет один вариант.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

# Корень проекта в sys.path — чтобы скрипт запускался без PYTHONPATH=.
# (как в scripts/probe_tts_fullrun.py).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.agents.content.factory import media_config as cfg  # noqa: E402
from backend.agents.content.factory.media_clients import upload_file  # noqa: E402
from backend.services.kie_client import KieClient  # noqa: E402

_SCRATCH = Path(__file__).resolve().parent.parent / "scratchpad" / "multiface"
OUT = _SCRATCH / "frames_ab"

HERO = _SCRATCH / "hero.jpg"
GUEST1 = _SCRATCH / "guest1.jpg"
GUEST2 = _SCRATCH / "guest2.jpg"
CHILD = _SCRATCH / "child.jpg"
REFS = [HERO, GUEST1, GUEST2]

# Второй набор: герой + ребёнок. Именно детское лицо подменялось в проде
# (жалоба 2026-08-04: «у ребёнка на последней сцене в кадре другой ребёнок»).
# Детей взрослые модели держат хуже: черты мельче и менее характерны, чем у
# взрослого, поэтому проверять их на взрослом наборе бессмысленно.
CHILD_REFS = [HERO, CHILD]

# Промпт скопирован из scripts/probe_seedream_multiface.py (сцена three_table)
# ДОСЛОВНО и намеренно не улучшается: любая правка текста ломает сравнение с
# уже снятым эталоном 2026-08-03.
_NO_TEXT = ("ЗАПРЕЩЕНО: любой текст, надписи, титры, субтитры, слова, буквы, "
            "логотипы в кадре. Кадр БЕЗ ЕДИНОЙ БУКВЫ.")

_IDENTITY = (
    "На референс-фото — РАЗНЫЕ люди, по одному человеку на каждом фото, "
    "в том же порядке, что и перечислены ниже. Сохрани лицо КАЖДОГО без "
    "изменений: черты, возраст, причёску, форму головы — каждый должен "
    "остаться узнаваемым. НЕ смешивай лица разных людей, НЕ переноси черты "
    "одного на другого, НЕ делай их похожими друг на друга. "
    "Людей в кадре ровно столько, сколько референс-фото. "
    "Всё остальное перерисуй заново: одежду, позу, ракурс, освещение и фон "
    "подбирай под сцену, не копируй их с фото. "
)

PROMPT = (
    _IDENTITY
    + "Фото 1 — именинник (мужчина). Фото 2 — гостья (женщина). "
    "Фото 3 — гость (мужчина постарше). "
    "Живая фотография с дня рождения: все трое за праздничным столом, "
    "смеются, тарелки и бокалы на столе, гирлянда на фоне. Тёплый свет, "
    "реалистичная фотография, общий план — видно все три лица. " + _NO_TEXT
)

# Сцена с ребёнком: средний план, два лица. Взят СРЕДНИЙ план, а не общий —
# на общем детское лицо занимает совсем мало пикселей, и проба показала бы
# заведомо худший случай вместо рабочего. Именно так сцена и выглядит в клипе.
CHILD_PROMPT = (
    _IDENTITY
    + "Фото 1 — именинник (мужчина). Фото 2 — его дочь (девочка). "
    "Живая фотография с дня рождения: отец и дочь стоят рядом у праздничного "
    "стола с тортом, оба радостно улыбаются и смотрят в камеру. Тёплый свет "
    "домашнего праздника, реалистичная фотография, средний план — оба лица "
    "хорошо видны, лицо девочки крупно и отчётливо. "
    # Платье на референсе с крупным рисунком куклы: без этой строки модель
    # тащит принт в кадр, а seedream уже дважды нарушил запрет текста (A/B
    # 2026-08-04). Одежду перерисовываем, лицо — нет.
    "Одежду девочки перерисуй заново — простое нарядное платье без рисунков, "
    "принтов и картинок на ткани. " + _NO_TEXT
)

# Варианты A/B. image_key — имя поля под массив референсов: у семейства
# nano-banana это `image_input`, у seedream `image_urls`. extra — поля,
# специфичные для модели (quality у seedream, image_size у nano-banana).
#
# Цены с витрины KIE (НЕ из API-доков, там их нет) — сверить по кабинету:
#   seedream/4.5-edit            6.5 кр
#   nano-banana-2                5 кр @1K / 8 кр @2K / 12 кр @4K
#   seedream/5-pro-image-to-image 7 кр @1.5K + 0.5 кр за каждое входное фото
VARIANTS: dict[str, dict] = {
    # Эталон: ровно то, что стоит в проде сейчас. Пересниматься обязан в этом
    # же прогоне — кадр от 03.08 снят другой сборкой промпта и в сравнение
    # как эталон не годится.
    "sd45_basic": {
        "model": "seedream/4.5-edit",
        "image_key": "image_urls",
        "extra": {"aspect_ratio": "9:16", "quality": "basic"},
        "note": "эталон = текущий прод (6.5 кр)",
    },
    # Тот же сборщик, вчетверо больше пикселей. Если лица чинятся здесь —
    # в проде меняется ОДНА константа KIE_SCENE_FRAME_QUALITY.
    "sd45_high": {
        "model": "seedream/4.5-edit",
        "image_key": "image_urls",
        "extra": {"aspect_ratio": "9:16", "quality": "high"},
        "note": "та же модель, 4K вместо 2K",
    },
    # Другое семейство: Gemini 3.1 Flash Image. Дешевле текущей модели даже в
    # 2K. ⚠ поле image_input, не image_urls.
    "nb2_2k": {
        "model": "nano-banana-2",
        "image_key": "image_input",
        "extra": {"aspect_ratio": "9:16", "image_size": "2K"},
        "note": "Nano Banana 2, 2K (~8 кр)",
    },
    # Заявлена «multi-reference / character consistency». Контракт совпадает с
    # текущим — при победе правится одна строка конфига.
    "sd5pro": {
        "model": "seedream/5-pro-image-to-image",
        "image_key": "image_urls",
        "extra": {"aspect_ratio": "9:16", "quality": "basic"},
        "note": "Seedream 5 Pro (~7 кр + 0.5/фото)",
    },
    # ── набор «ребёнок»: та же пара моделей на детском лице ────────────────
    # Победитель первого A/B против текущего прода. Сцена и промпт у обоих
    # одинаковы — переменная снова только модель.
    "child_nb2": {
        "model": "nano-banana-2",
        "image_key": "image_input",
        "extra": {"aspect_ratio": "9:16", "image_size": "2K"},
        "scene": "child",
        "note": "РЕБЁНОК · Nano Banana 2 (~8 кр)",
    },
    "child_sd45": {
        "model": "seedream/4.5-edit",
        "image_key": "image_urls",
        "extra": {"aspect_ratio": "9:16", "quality": "basic"},
        "scene": "child",
        "note": "РЕБЁНОК · текущий прод (6.5 кр)",
    },
}

# Наборы сцен: (промпт, референсы). Вариант выбирает свой ключом "scene".
SCENES: dict[str, tuple[str, list[Path]]] = {
    "adults": (PROMPT, REFS),
    "child": (CHILD_PROMPT, CHILD_REFS),
}


async def _run_variant(client: KieClient, name: str, spec: dict,
                       prompt: str, refs: list[str]) -> dict:
    """Собирает кадр одним вариантом модели.

    Args:
        client: инициализированный KieClient.
        name: ключ варианта (имя файла кадра и строка в отчёте).
        spec: описание варианта из VARIANTS (model, image_key, extra).
        prompt: промпт сцены этого варианта.
        refs: публичные URL референс-фото в порядке, объявленном в промпте.

    Returns:
        Словарь с полями variant, model и url+task_id либо error.
    """
    payload = {"prompt": prompt, spec["image_key"]: refs, **spec["extra"]}
    print(f"\n→ [{name}] {spec['model']} — {spec['note']}")
    try:
        url, task_id = await client.create_and_wait(
            model=spec["model"], input=payload,
            max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
        print(f"  ✅ {url}\n     task_id={task_id}")
        return {"variant": name, "model": spec["model"], "note": spec["note"],
                "url": url, "task_id": task_id}
    except Exception as e:  # noqa: BLE001 — проба: сбой печатаем, идём дальше
        # Один упавший вариант не отменяет остальные: за них уже заплачено.
        # Неверное имя поля вылезет здесь как 4xx с текстом от KIE.
        print(f"  ❌ {type(e).__name__}: {e}")
        return {"variant": name, "model": spec["model"], "note": spec["note"],
                "error": f"{type(e).__name__}: {e}"}


async def main() -> None:
    if "KIE_API_KEY" not in os.environ:
        env_file = Path(__file__).resolve().parent.parent / ".env"
        if env_file.exists():
            try:
                from dotenv import load_dotenv
                load_dotenv(env_file)
            except ImportError:
                pass
    if "KIE_API_KEY" not in os.environ:
        raise SystemExit("нет KIE_API_KEY — установите переменную или добавьте в .env")

    only = os.environ.get("PROBE_VARIANT")
    if only and only not in VARIANTS:
        raise SystemExit(f"нет варианта {only}; есть: {', '.join(VARIANTS)}")
    todo = {only: VARIANTS[only]} if only else VARIANTS

    # Заливаем только те портреты, которые нужны выбранным вариантам: при
    # PROBE_VARIANT=child_nb2 незачем требовать фото гостей.
    needed: list[Path] = []
    for spec in todo.values():
        for p in SCENES[spec.get("scene", "adults")][1]:
            if p not in needed:
                needed.append(p)
    for p in needed:
        if not p.exists():
            raise SystemExit(f"нет портрета {p} — сперва scripts/crop_portrait.py")

    OUT.mkdir(parents=True, exist_ok=True)
    client = KieClient(base_url=cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])

    # Портреты заливаются ОДИН раз на весь прогон: одни и те же URL уходят во
    # все варианты — иначе сравнивали бы ещё и разные заливки.
    print("→ заливаю портреты на файловый хост…")
    urls: dict[Path, str] = {}
    for p in needed:
        urls[p] = await upload_file(str(p))
        print(f"  ✅ {p.name} → {urls[p]}")

    # Последовательно, не gather: варианты платные, и при обрыве на середине
    # видно, за что уже заплачено.
    results: list[dict] = []
    for name, spec in todo.items():
        prompt, refs = SCENES[spec.get("scene", "adults")]
        results.append(await _run_variant(client, name, spec, prompt,
                                          [urls[r] for r in refs]))

    # Кадры скачиваем локально: ссылки KIE живут недолго, а смотреть их Михаилу.
    async with httpx.AsyncClient(
            timeout=120, headers={"User-Agent": cfg.DOWNLOAD_UA}) as http:
        for r in results:
            if not r.get("url"):
                continue
            dest = OUT / f"{r['variant']}.png"
            try:
                resp = await http.get(r["url"])
                resp.raise_for_status()
                dest.write_bytes(resp.content)
                r["local"] = str(dest)
                print(f"  ⬇ {dest}")
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠ не скачал {r['variant']}: {e}")

    (OUT / "ab_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n=== ИТОГ ({OUT}/ab_results.json) ===")
    for r in results:
        print(f"  {r['variant']:12s} {r.get('local') or r.get('url') or r.get('error')}")
    print("\nСцена и промпт у всех вариантов ОДИНАКОВЫ — разница только в модели.")
    print("Сравнивать, открыв кадры рядом с оригиналами (hero/guest1/guest2.jpg):")
    print("  1. каждое лицо — СВОЙ человек с фото? (главный критерий)")
    print("  2. держится ли лицо на ОБЩЕМ плане — тот самый дефект носа;")
    print("  3. черты не перетекли между людьми? людей ровно 3?")
    print("  4. текста в кадре нет? (должно быть БЕЗ единой буквы)")
    print("Цену КАЖДОГО варианта сверить в кабинете KIE по task_id —")
    print("цифры в VARIANTS взяты с витрины и не выверены.")


if __name__ == "__main__":
    asyncio.run(main())
