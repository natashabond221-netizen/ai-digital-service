"""Probe Grok Imagine 1.5 на кадрах С НЕСКОЛЬКИМИ лицами (задача 0, шаг 2).

Первый шаг задачи 0 закрыт: seedream/4.5-edit собрал кадры из 2–3 РАЗНЫХ фото,
лица не смешались (scratchpad/multiface/frames/, проба 2026-08-03). Остался
второй вопрос схемы: удержит ли Grok лица ВСЕХ людей, когда оживит такой кадр
в 15-секундную сцену, — на одном лице это доказано (probe_grok_imagine.py),
на нескольких нет.

Контракт Grok выверен живой пробой 28.07: image_urls maxItems=1, присланное
изображение становится ПЕРВЫМ КАДРОМ. Отсюда два следствия для этой пробы:
  - на вход идёт готовый кадр seedream, а не портрет — второго фото модель
    принять не может по контракту, все лица должны приехать одним кадром;
  - известный дефект «первый кадр = портрет вместо сцены» здесь не мешает:
    стартовый кадр и есть живая сцена.

Identity-lock переписан под несколько человек: в probe_grok_imagine.py он
требовал «тот же самый человек» (единственное число) — на групповом кадре это
разрешило бы модели оставить одного и переписать остальных.

Запуск (локально, KIE_API_KEY из .env):
    PYTHONPATH=. .venv/bin/python scripts/probe_grok_multiface.py

Цена: 45 кредитов за сцену 15 с. Дефолт — одна сцена three_table (три лица,
самый сложный случай). PROBE_SCENES=three_table,two_closeup гоняет несколько.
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
_SCRATCH = Path(__file__).resolve().parent.parent / "scratchpad" / "multiface"
FRAMES = _SCRATCH / "frames"
OUT = _SCRATCH / "video"

# Кадры seedream живут недолго по ссылке KIE — заливаем локальные копии заново.
VIDEO_WAIT, VIDEO_POLL = 420, 10

# Множественное число ВЕЗДЕ, где речь о людях: на групповом кадре формулировка
# «the same person» из одиночной пробы разрешала бы переписать всех, кроме
# одного. Запрет подмены/добавления людей — то, что проба и проверяет.
_LOCK = (
    "The provided image is the first frame and the identity lock for the whole clip. "
    "Keep EVERY person from that frame exactly as they are: same faces, same facial "
    "features, same age, same hair, same build, same clothes. Do not swap, blend or "
    "morph the faces, do not make the people look alike, do not replace anyone with a "
    "different person, do not add or remove people. Keep the same number of people "
    "throughout the whole clip. Real people, realistic skin texture, no AI look. "
    "Continue moving from this exact frame: single continuous take, motion starts "
    "immediately and stays smooth, no jump cut, no sudden reframing, no stutter. "
    "No text, no captions, no letters on screen, no logos. "
)

# По сцене на каждый кадр seedream. Движение намеренно скромное: проверяем
# удержание лиц, а не режиссуру — резкий экшен смазал бы сам предмет пробы.
SCENES: dict[str, str] = {
    "three_table": (
        _LOCK + "Live-action vertical 9:16 shot of a birthday party: the three people at "
        "the festive table laugh and talk to each other, they clink their glasses, warm "
        "home lighting, slow gentle camera push-in, all three faces stay visible."
    ),
    "two_toast": (
        _LOCK + "Live-action vertical 9:16 shot of a birthday party: the two people raise "
        "their glasses, smile at each other and take a sip, warm home lighting, slow "
        "gentle camera move, both faces stay visible."
    ),
    "two_closeup": (
        _LOCK + "Live-action vertical 9:16 close-up shot at a birthday party: the two men "
        "hug each other in a friendly way, laughing, then turn towards the camera still "
        "smiling, warm party lighting, slow camera pull-back, both faces stay close to "
        "the camera and clearly visible."
    ),
}


async def _run_scene(client: KieClient, name: str, prompt: str,
                     frame_url: str) -> dict:
    """Оживляет один кадр seedream в 15-секундную сцену Grok.

    Args:
        client: инициализированный KieClient.
        name: имя сцены — совпадает с именем кадра в frames/.
        prompt: англ. промпт сцены с identity-lock на несколько лиц.
        frame_url: публичный URL кадра seedream (он же первый кадр видео).

    Returns:
        Словарь с полями scene, frame_url и url+task_id либо error.
    """
    print(f"\n→ сцена «{name}»: Grok createTask (720p, 9:16, 15с)…")
    payload = {
        "prompt": prompt,
        # maxItems=1 — кадр целиком, все лица уже собраны в нём seedream'ом.
        "image_urls": [frame_url],
        "aspect_ratio": "9:16",
        "resolution": "720p",
        # duration числом: строкой требует СТАРАЯ grok-imagine/image-to-video,
        # у 1.5-preview выверено число (проба 28.07).
        "duration": 15,
        "nsfw_checker": False,
    }
    try:
        url, task_id = await client.create_and_wait(
            model=GROK_MODEL, input=payload,
            max_wait=VIDEO_WAIT, poll_interval=VIDEO_POLL)
        print(f"  ✅ {name}: {url}\n     task_id={task_id}")
        return {"scene": name, "frame_url": frame_url, "url": url, "task_id": task_id}
    except Exception as e:  # noqa: BLE001 — probe: сбой печатаем, идём дальше
        print(f"  ❌ {name}: {type(e).__name__}: {e}")
        return {"scene": name, "frame_url": frame_url,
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

    # Дефолт — одна сцена: три лица, самый сложный случай. Дальше платим по итогу.
    todo = [s.strip() for s in
            os.environ.get("PROBE_SCENES", "three_table").split(",") if s.strip()]
    unknown = [s for s in todo if s not in SCENES]
    if unknown:
        raise SystemExit(f"нет сцен {', '.join(unknown)}; есть: {', '.join(SCENES)}")

    frames = {name: FRAMES / f"{name}.png" for name in todo}
    for name, p in frames.items():
        if not p.exists():
            raise SystemExit(f"нет кадра {p} — сперва scripts/probe_seedream_multiface.py")

    OUT.mkdir(parents=True, exist_ok=True)
    client = KieClient(base_url=cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])

    print("→ заливаю кадры seedream на файловый хост…")
    urls: dict[str, str] = {}
    for name, p in frames.items():
        urls[name] = await upload_file(str(p))
        print(f"  ✅ {p.name} → {urls[name]}")

    results = [await _run_scene(client, name, SCENES[name], urls[name])
               for name in todo]

    (OUT / "probe_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n=== ИТОГ ({OUT}/probe_results.json) ===")
    for r in results:
        print(f"  {r['scene']}: {r.get('url') or r.get('error')}")
    print("\nСмотреть в видео:")
    print("  1. лица ВСЕХ людей держатся до конца сцены — или к концу «плывут»?")
    print("  2. людей столько же, сколько в стартовом кадре? никто не подменён?")
    print("  3. черты не перетекли с одного человека на другого?")
    print("  4. текста в кадре нет? рывков/склеек нет? уложилось в 15с?")
    print("Цену сверить в кабинете KIE по task_id.")


if __name__ == "__main__":
    asyncio.run(main())
