"""Probe Grok Imagine Video 1.5 Preview на портрете героя.

Проверяем главное: держит ли модель РЕАЛЬНОЕ лицо героя, а не подменяет его.
Своего фейкового героя через nano-banana НЕ генерим.

Первый прогон шёл со склейкой трёх ракурсов (scratchpad/hero1.jpg): лицо
держалось отлично, но склейка протекала в первую секунду видео, а смена
композиции с горизонтальной полоски на вертикаль давала рывок. Причина —
модель берёт присланное изображение ПЕРВЫМ КАДРОМ, а не отдельным референсом
лица. Отсюда одиночный портрет 9:16 (scripts/crop_portrait.py): стартовый кадр
уже в формате видео, коллажу взяться неоткуда, перестраивать композицию не надо.
Открытый вопрос пробы — хватит ли одного ракурса, чтобы лицо держалось так же.

Один прогон:
  1. заливаем портрет через upload_file → публичный URL (единственный
     референс, модель принимает image_urls maxItems=1);
  2. гоняем 2 набора сцен Grok на этом URL как identity-lock:
       - НАБОР A «пример-эталон»: несколько бытовых кадров подряд, лицо держится;
       - НАБОР B «реальная песня»: боль→решение→выгода, англ. промпты, без текста;
  3. печатаем ссылки на mp4 + task_id, пишем probe_results.json.

Grok ложится на существующий KieClient (jobs/createTask + recordInfo,
state=success/fail, resultJson={resultUrls:[]}). Файлы KieClient НЕ грузит —
для загрузки портрета берём upload_file (redpanda-хост, публичный URL).

Цена/длительность: 45 кредитов за 15 секунд → duration=15. Замер по логам KIE
на живом прогоне; в документации значилось 24 — не верить, считать по кабинету.

Запуск на VPS:
    cd ~/app
    set -a && . /etc/ai-sdr/.env && set +a
    PYTHONPATH=. python3 scripts/probe_grok_imagine.py
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_clients import upload_file
from backend.services.kie_client import KieClient

GROK_MODEL = "grok-imagine-video-1-5-preview"
OUT = Path(__file__).resolve().parent.parent / "scratchpad" / "grok_probe"
# Одиночный портрет 9:16 (анфас), scripts/crop_portrait.py. Модель берёт
# присланное изображение ПЕРВЫМ КАДРОМ: склейка ракурсов протекала в первую
# секунду видео, а смена композиции с полоски на вертикаль давала рывок.
# HERO_STRIP=1 возвращает старую склейку для сравнения.
_SCRATCH = Path(__file__).resolve().parent.parent / "scratchpad"
HERO = _SCRATCH / ("hero1.jpg" if os.environ.get("HERO_STRIP") else "hero_single.jpg")

_LOCK = (
    "Reference image as identity lock: use the exact same real person in the shot, "
    "identical face, hair and build, no face changes, no double, no morphing, no AI look. "
    "Start already inside the scene described below: the first frame is a live-action "
    "shot of the scene, never a portrait test shot, collage, split screen, photo grid, "
    "side-by-side panels or contact sheet. Single continuous take, motion starts "
    "immediately and stays smooth, no jump cut, no sudden reframing, no stutter. "
)

# НАБОР A — «пример-эталон»: один портрет → несколько бытовых кадров, лицо держится.
SCENES_A = [
    ("everyday_walk_drive_call",
     _LOCK + "Live-action vertical 9:16 video of the same man through several everyday "
     "shots in a row: he walks down a city street, then gets into a car and sits behind "
     "the wheel, then talks on the phone smiling. Natural daylight, realistic skin texture, "
     "smooth continuous camera, consistent face across every shot."),
]

# НАБОР B — «реальная песня» (боль→решение→выгода про владельца бизнеса).
# Промпты для модели на английском (модель лучше слушается англ.), без текста в кадре.
SCENES_B = [
    ("pain",
     _LOCK + "Live-action vertical 9:16 shot: the same man sits stressed at a cluttered "
     "desk, staring at a phone buzzing with unanswered client messages, tense, rubbing "
     "his temple. Realistic office light, one continuous shot, subtle camera push-in. "
     "No text, no captions, no letters on screen, no logos."),
    ("solution",
     _LOCK + "Live-action vertical 9:16 shot: the same man, calmer, looks at a laptop "
     "where an AI chat assistant instantly replies to customers on screen. Soft focus on "
     "the glowing screen, one continuous shot, gentle camera move. "
     "No text, no captions, no letters on screen, no logos."),
    ("benefit",
     _LOCK + "Live-action vertical 9:16 shot: the same man, relaxed and confident, leans "
     "back smiling as sales grow. Bright natural light, one continuous shot, slow camera "
     "pull-back. No text, no captions, no letters on screen, no logos."),
]

VIDEO_WAIT, VIDEO_POLL = 420, 10


async def _run_scene(client: KieClient, batch: str, name: str, prompt: str,
                     ref_url: str) -> dict:
    """Гоняет одну сцену Grok и возвращает запись результата.

    Args:
        client: инициализированный KieClient.
        batch: имя набора («A» или «B») — к какому набору относится сцена.
        name: имя сцены (для лога и отчёта).
        prompt: англ. промпт сцены с identity-lock блоком.
        ref_url: публичный URL портрета героя (единственный референс).

    Returns:
        Словарь с полями batch, scene и url+task_id либо error.
    """
    print(f"\n→ набор {batch} · сцена «{name}»: Grok createTask (720p, 9:16, 15с)…")
    payload = {
        "prompt": prompt,
        "image_urls": [ref_url],
        "aspect_ratio": "9:16",
        "resolution": "720p",
        "duration": 15,
        "nsfw_checker": False,
    }
    try:
        url, task_id = await client.create_and_wait(
            model=GROK_MODEL, input=payload,
            max_wait=VIDEO_WAIT, poll_interval=VIDEO_POLL)
        print(f"  ✅ {name}: {url}\n     task_id={task_id}")
        return {"batch": batch, "scene": name, "url": url, "task_id": task_id}
    except Exception as e:  # noqa: BLE001 — probe: сбой печатаем, идём дальше
        print(f"  ❌ {name}: {type(e).__name__}: {e}")
        return {"batch": batch, "scene": name, "error": f"{type(e).__name__}: {e}"}


async def main() -> None:
    # Попытка загрузить из локального .env, если на локальной машине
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
    OUT.mkdir(parents=True, exist_ok=True)
    client = KieClient(base_url=cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])

    # 1) заливаем портрет героя — он же первый кадр видео
    print(f"→ заливаю {HERO.name} на файловый хост…")
    ref_url = await upload_file(str(HERO))
    print(f"  ✅ референс: {ref_url}")

    # 2) наборы сцен на этом одном ref_url.
    # PROBE_BATCH=A|B|AB (дефолт A) — какой набор гонять; экономит кредиты:
    # сперва дешёвый A (1 сцена = 45 кр.), потом при успехе B (3 сцены = 135 кр.).
    batch_sel = os.environ.get("PROBE_BATCH", "A").upper()
    results: list[dict] = [{"ref_photo_url": ref_url, "ref_photo": HERO.name}]
    if "A" in batch_sel:
        for name, prompt in SCENES_A:
            results.append(await _run_scene(client, "A", name, prompt, ref_url))
    if "B" in batch_sel:
        for name, prompt in SCENES_B:
            results.append(await _run_scene(client, "B", name, prompt, ref_url))

    (OUT / "probe_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n=== ИТОГ (scratchpad/grok_probe/probe_results.json) ===")
    print(f"  референс: {HERO.name} → {ref_url}")
    for r in results[1:]:
        print(f"  [{r['batch']}] {r['scene']}: {r.get('url') or r.get('error')}")
    print("\nОткрой ссылки: тот же реальный человек с фото по всем сценам?")
    print("артефакты? уложилось в 15с? нет ли текста в кадре (набор B)?")
    print("costTime/цену за клип сверь в кабинете KIE по task_id.")


if __name__ == "__main__":
    asyncio.run(main())
