"""Говорящая сцена: текст → голос ElevenLabs → видео Kling Avatar.

⚠ ПЛАТНЫЙ ВЫЗОВ — стоп-точка по CLAUDE.md. Запускает только Михаил.
Одна сцена: ~симв. текста по квоте ElevenLabs + Kling Avatar (цены в коде нет,
по аналогии с Kling v2.5 порядка 40 кредитов ≈ 20 ₽).

Зачем: аватар ведущего для рекламных роликов (docs/smm/reels-content-plan.html,
линии А-В). Фото снимается один раз, голос клонируется один раз, дальше на
каждый ролик уходит только текст.

Запуск:
    python -m scripts.make_avatar_scene "Текст реплики" [фото.jpg]

По умолчанию фото берётся из ~/Desktop/avatar-mihail.jpg.
Результат — mp4 в outputs/avatar/.

Сухой прогон без единого платного вызова:
    python -m scripts.make_avatar_scene --dry-run "Текст"
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
for _candidate in (ROOT / "backend" / ".env", ROOT / ".env"):
    if _candidate.exists():
        load_dotenv(_candidate)
        break
sys.path.insert(0, str(ROOT))

from backend.agents.content.factory import media_config as cfg  # noqa: E402
from backend.agents.content.factory.media_clients import upload_file  # noqa: E402
from backend.services.elevenlabs_client import (  # noqa: E402
    ElevenLabsClient,
    ElevenLabsError,
)
from backend.services.kie_client import KieClient  # noqa: E402

DEFAULT_PHOTO = Path.home() / "Desktop" / "avatar-mihail.jpg"
OUT_DIR = ROOT / "outputs" / "avatar"


async def make_scene(text: str, photo: Path, *, dry_run: bool = False) -> str | None:
    """Собирает одну говорящую сцену.

    Args:
        text: реплика аватара.
        photo: портрет, который оживит Kling Avatar.
        dry_run: только проверить настройки и входные файлы, ничего не платить.

    Returns:
        Путь к mp4, либо None при dry_run.

    Raises:
        SystemExit: не хватает ключа, файла или настройки — печатаем причину
            и выходим, чтобы не потратить деньги впустую.
    """
    if not photo.exists():
        print(f"❌ Нет фото: {photo}")
        print("   Положите портрет по грудь, лицо крупно, взгляд в камеру.")
        raise SystemExit(1)

    kie_key = os.environ.get("KIE_API_KEY", "").strip()
    if not kie_key:
        print("❌ Нет KIE_API_KEY в .env")
        raise SystemExit(1)

    try:
        voice = ElevenLabsClient.from_env()
    except ElevenLabsError as e:
        print(f"❌ {e}")
        raise SystemExit(1) from e

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    mp3_path = OUT_DIR / f"voice-{stamp}.mp3"
    mp4_path = OUT_DIR / f"scene-{stamp}.mp4"

    print(f"Текст: {text}")
    print(f"Символов: {len(text)} (квота ElevenLabs тратится по ним)")
    print(f"Фото: {photo}")
    print(f"Голос: {voice.voice_id}")
    print(f"Модель аватара: {cfg.KIE_AVATAR_MODEL}")

    if dry_run:
        print("\n✅ Сухой прогон: настройки на месте, платных вызовов НЕ было.")
        return None

    print("\n1/3 Озвучка…")
    try:
        voice.synthesize(text, str(mp3_path))
    except (ElevenLabsError, ValueError) as e:
        print(f"❌ Озвучка не вышла: {e}")
        raise SystemExit(1) from e
    print(f"    {mp3_path.name}, {mp3_path.stat().st_size // 1024} КБ")

    print("2/3 Заливка фото и звука на KIE…")
    image_url = await upload_file(str(photo))
    audio_url = await upload_file(str(mp3_path))

    print("3/3 Kling Avatar оживляет портрет (до 10 минут)…")
    client = KieClient(base_url="https://api.kie.ai", api_key=kie_key)
    task_file = mp4_path.with_name(mp4_path.name + ".task_id.txt")

    def save_task_id(task_id: str) -> None:
        """Сохраняет task_id до опроса: при обрыве связи результат можно забрать.

        Args:
            task_id: идентификатор созданной (уже оплаченной) задачи KIE.
        """
        # Сначала печать: если запись файла упадёт, task_id останется в выводе.
        print(f"    task_id={task_id} (сохраняю в {task_file.name})")
        task_file.write_text(task_id + "\n")

    url, task_id = await client.create_and_wait(
        model=cfg.KIE_AVATAR_MODEL,
        input={"image_url": image_url, "audio_url": audio_url,
               "prompt": "человек говорит на камеру, спокойная мимика"},
        max_wait=cfg.VIDEO_MAX_WAIT, poll_interval=cfg.VIDEO_POLL,
        on_created=save_task_id)

    import httpx
    with httpx.Client(timeout=120.0) as c:
        mp4_path.write_bytes(c.get(url).content)

    print(f"\n✅ Готово: {mp4_path}")
    print(f"   task_id={task_id} — по нему сверить списание в кабинете KIE")
    return str(mp4_path)


def main() -> None:
    """Разбирает аргументы и запускает сборку сцены."""
    p = argparse.ArgumentParser(description="Говорящая сцена аватара")
    p.add_argument("text", help="реплика аватара")
    p.add_argument("photo", nargs="?", default=str(DEFAULT_PHOTO),
                   help=f"портрет (по умолчанию {DEFAULT_PHOTO})")
    p.add_argument("--dry-run", action="store_true",
                   help="проверить настройки, ничего не платить")
    a = p.parse_args()
    asyncio.run(make_scene(a.text, Path(a.photo), dry_run=a.dry_run))


if __name__ == "__main__":
    main()
