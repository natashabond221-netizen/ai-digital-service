"""Probe seedream/4.5-edit на НЕСКОЛЬКИХ разных лицах (задача 0 плана клипа).

Проверяем допущение, на котором стоит вся фича «клип с гостями»: соберёт ли
seedream двух-трёх РАЗНЫХ людей в один кадр, не смешав их черты. На одном лице
это доказано (проба 2026-07-20, лицо держится даже крупным планом), на
нескольких — НЕ проверено.

Почему проба идёт первой: полный клип по неверной схеме стоит ~350 кредитов,
проба — ~20. Если модель смешивает лица, менять надо схему (кандидат —
bytedance/seedance-2, до 9 референс-фото), а не код.

Grok в пробе НЕ участвует: он принимает image_urls maxItems=1 и несколько лиц
собрать не может по контракту (см. scripts/probe_grok_imagine.py). Проверяем
именно сборщика кадра.

Три кадра по нарастанию сложности:
  1. two_toast     — герой + гость поднимают бокалы (2 лица, средний план)
  2. three_table   — герой + двое гостей за столом (3 лица, общий план)
  3. two_closeup   — герой и гость рядом, лица близко (2 лица, крупный план —
                     самый жёсткий тест: мелкие черты видны)

Портреты 9:16 готовятся scripts/crop_portrait.py из фото Михаила
(scratchpad/multiface/). Разные пол/возраст/тип лица выбраны намеренно:
смешение черт на таком наборе будет очевидно глазом.

Запуск (локально, KIE_API_KEY из .env):
    .venv/bin/python scripts/probe_seedream_multiface.py

Цена: 6.5 кредита за кадр → ~20 кредитов за прогон. PROBE_SCENE=two_toast
гоняет одну сцену вместо трёх.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_clients import upload_file
from backend.services.kie_client import KieClient

_SCRATCH = Path(__file__).resolve().parent.parent / "scratchpad" / "multiface"
OUT = _SCRATCH / "frames"

HERO = _SCRATCH / "hero.jpg"
GUEST1 = _SCRATCH / "guest1.jpg"
GUEST2 = _SCRATCH / "guest2.jpg"

# Жёсткий запрет текста — ПОСЛЕДНЕЙ строкой промпта. Мягкую формулировку
# seedream игнорирует: пойман кадр с надписью «Через года, через огонь и лёд»
# (проба 2026-07-20). Формулировка выверена там же.
_NO_TEXT = ("ЗАПРЕЩЕНО: любой текст, надписи, титры, субтитры, слова, буквы, "
            "логотипы в кадре. Кадр БЕЗ ЕДИНОЙ БУКВЫ.")

# Ключевой блок пробы: модель должна понять, что референсов НЕСКОЛЬКО и каждый
# — отдельный человек. Порядок референсов проговаривается явно, иначе модель
# вправе слепить их в одно лицо (это и проверяем).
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

SCENES: dict[str, tuple[str, list[Path]]] = {
    "two_toast": (
        _IDENTITY
        + "Фото 1 — именинник (мужчина). Фото 2 — гостья (женщина). "
        "Живая фотография с дня рождения: именинник и гостья стоят рядом и "
        "поднимают бокалы, оба улыбаются, смотрят друг на друга. Тёплый свет "
        "домашнего праздника, накрытый стол на фоне, реалистичная фотография, "
        "средний план — видно оба лица. " + _NO_TEXT,
        [HERO, GUEST1],
    ),
    "three_table": (
        _IDENTITY
        + "Фото 1 — именинник (мужчина). Фото 2 — гостья (женщина). "
        "Фото 3 — гость (мужчина постарше). "
        "Живая фотография с дня рождения: все трое за праздничным столом, "
        "смеются, тарелки и бокалы на столе, гирлянда на фоне. Тёплый свет, "
        "реалистичная фотография, общий план — видно все три лица. " + _NO_TEXT,
        [HERO, GUEST1, GUEST2],
    ),
    "two_closeup": (
        _IDENTITY
        + "Фото 1 — именинник (мужчина). Фото 2 — гость (мужчина постарше). "
        "Живая фотография с дня рождения: именинник и гость обнимаются по-"
        "дружески, лица рядом, оба широко улыбаются. Тёплый свет праздника, "
        "реалистичная фотография, КРУПНЫЙ план — оба лица близко к камере, "
        "мелкие черты хорошо видны. " + _NO_TEXT,
        [HERO, GUEST2],
    ),
}


async def _run_scene(client: KieClient, name: str, prompt: str,
                     refs: list[str]) -> dict:
    """Собирает один кадр из нескольких референсов и скачивает результат.

    Args:
        client: инициализированный KieClient.
        name: имя сцены (файл кадра и ключ в отчёте).
        prompt: промпт кадра с блоком identity и запретом текста.
        refs: публичные URL референс-фото в порядке, объявленном в промпте.

    Returns:
        Словарь с полями scene, refs и url+task_id либо error.
    """
    print(f"\n→ сцена «{name}»: seedream, {len(refs)} референс(ов)…")
    payload = {
        "prompt": prompt,
        # image_urls МАССИВОМ — контракт seedream (строковое image_url не
        # читается), quality обязателен, иначе «This field is required».
        "image_urls": refs,
        "aspect_ratio": "9:16",
        "quality": cfg.KIE_SCENE_FRAME_QUALITY,
    }
    try:
        url, task_id = await client.create_and_wait(
            model=cfg.KIE_SCENE_FRAME_MODEL, input=payload,
            max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
        print(f"  ✅ {name}: {url}\n     task_id={task_id}")
        return {"scene": name, "refs": refs, "url": url, "task_id": task_id}
    except Exception as e:  # noqa: BLE001 — probe: сбой печатаем, идём дальше
        print(f"  ❌ {name}: {type(e).__name__}: {e}")
        return {"scene": name, "refs": refs, "error": f"{type(e).__name__}: {e}"}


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

    for p in (HERO, GUEST1, GUEST2):
        if not p.exists():
            raise SystemExit(f"нет портрета {p} — сперва scripts/crop_portrait.py")

    OUT.mkdir(parents=True, exist_ok=True)
    client = KieClient(base_url=cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])

    # Каждый портрет заливается ОДИН раз: URL переиспользуются между сценами.
    print("→ заливаю портреты на файловый хост…")
    urls: dict[Path, str] = {}
    for p in (HERO, GUEST1, GUEST2):
        urls[p] = await upload_file(str(p))
        print(f"  ✅ {p.name} → {urls[p]}")

    only = os.environ.get("PROBE_SCENE")
    todo = {only: SCENES[only]} if only else SCENES
    if only and only not in SCENES:
        raise SystemExit(f"нет сцены {only}; есть: {', '.join(SCENES)}")

    results: list[dict] = []
    for name, (prompt, refs) in todo.items():
        results.append(await _run_scene(client, name,
                                        prompt, [urls[r] for r in refs]))

    # Кадры скачиваем локально: ссылки KIE живут недолго, а смотреть их Михаилу.
    async with __import__("httpx").AsyncClient(
            timeout=120, headers={"User-Agent": cfg.DOWNLOAD_UA}) as http:
        for r in results:
            if not r.get("url"):
                continue
            dest = OUT / f"{r['scene']}.png"
            try:
                resp = await http.get(r["url"])
                resp.raise_for_status()
                dest.write_bytes(resp.content)
                r["local"] = str(dest)
                print(f"  ⬇ {dest}")
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠ не скачал {r['scene']}: {e}")

    (OUT / "probe_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n=== ИТОГ ({OUT}/probe_results.json) ===")
    for r in results:
        print(f"  {r['scene']}: {r.get('local') or r.get('url') or r.get('error')}")
    print("\nСмотреть в кадрах:")
    print("  1. каждое лицо — СВОЙ человек с фото? черты не смешались?")
    print("  2. людей в кадре столько же, сколько референсов?")
    print("  3. текст в кадре есть? (должно быть БЕЗ единой буквы)")
    print("  4. крупный план (two_closeup) держит лица так же, как средний?")
    print("Цену сверить в кабинете KIE по task_id.")


if __name__ == "__main__":
    asyncio.run(main())
