"""Проба: отдаёт ли KIE/Suno ТАЙМКОДЫ СТРОК уже спетой песни.

Прод-жалоба 2026-08-04: «титры идут с самого начала песни, не учитывают
проигрыши — впереди интро, песня ещё не началась, а титры уже пошли».

Причина в clip_pipeline.subtitle_lines — там ТРИ дефекта сразу:
  1. первая строка ставится на 0.000 — про интро код не знает ничего;
  2. строки делят хронометраж РАВНЫМИ кусками (span = total/len) — но в
     песне припев тянется, речитатив частит, между куплетами проигрыши;
  3. общая длина берётся как scenes*15 (длина ВИДЕО), а не длина песни.
Сдвиг «на N секунд» лечит только (1): разъезд копится дальше по песне.

Настоящее лечение — взять тайминги у самого Suno. Проба отвечает на один
вопрос: доступен ли эндпоинт таймкодов на нашем тарифе и что он отдаёт.

⚠ Проба НЕ генерирует песню и НЕ стоит кредитов: это чтение результата уже
оплаченной задачи. Но taskId нигде не сохраняется (generate_song_suno
забирает из ответа только audioUrl), поэтому его надо взять руками —
из кабинета KIE, история задач.

Запуск:
    .venv/bin/python scripts/probe_suno_timestamps.py <taskId>
    .venv/bin/python scripts/probe_suno_timestamps.py <taskId> --audio-id <id>

Что смотреть в выводе: есть ли у строк start/end, совпадает ли начало
первой строки с реальным началом вокала (то есть учтено ли интро).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent.parent / "scratchpad" / "suno_timestamps"

# Кандидаты эндпоинта таймкодов. KIE не публикует единой схемы, а имя
# менялось между версиями API — поэтому перебираем известные варианты и
# печатаем, какой ответил. Все они ЧИТАЮТ готовую задачу, не создают новую.
CANDIDATES = [
    ("POST", "/api/v1/generate/get-timestamped-lyrics"),
    ("GET", "/api/v1/generate/timestamped-lyrics"),
    ("GET", "/api/v1/generate/aligned-lyrics"),
]

BASE = "https://api.kie.ai"


def _load_key() -> str:
    """Достаёт KIE_API_KEY из окружения или .env проекта."""
    if "KIE_API_KEY" not in os.environ:
        env_file = Path(__file__).resolve().parent.parent / ".env"
        if env_file.exists():
            try:
                from dotenv import load_dotenv
                load_dotenv(env_file)
            except ImportError:
                pass
    key = os.environ.get("KIE_API_KEY")
    if not key:
        raise SystemExit("нет KIE_API_KEY — установите переменную или добавьте в .env")
    return key


def _summarize(payload: dict) -> None:
    """Печатает разбор ответа: нашлись ли строки с таймингами.

    Args:
        payload: разобранный JSON ответа эндпоинта.
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    # Строки могут лежать под разными именами — ищем первый непустой список
    # словарей, у которого есть похожие на тайминги поля.
    buckets = []
    for holder in (data, payload):
        if isinstance(holder, dict):
            for k, v in holder.items():
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    buckets.append((k, v))
    if not buckets:
        print("  ⚠ списка строк в ответе не видно — смотреть сырой JSON")
        return

    for key, items in buckets:
        first = items[0]
        time_keys = [k for k in first
                     if any(t in k.lower()
                            for t in ("start", "end", "time", "sec", "ms"))]
        text_keys = [k for k in first
                     if any(t in k.lower() for t in ("word", "text", "line"))]
        print(f"  поле «{key}»: {len(items)} элементов, "
              f"ключи первого: {sorted(first)}")
        if not (time_keys and text_keys):
            continue
        print(f"    ✅ похоже на таймкоды: время={time_keys}, текст={text_keys}")
        tk, xk = time_keys[0], text_keys[0]
        print(f"    первые 5: ", end="")
        print(", ".join(f"{it.get(tk)}→{str(it.get(xk))[:18]!r}"
                        for it in items[:5]))
        # Главный вопрос пробы: во сколько начинается ПЕРВАЯ строка. Если
        # заметно позже нуля — интро учтено, и титры можно класть по факту.
        start0 = first.get(tk)
        if isinstance(start0, (int, float)):
            print(f"    ⏱ начало первой строки: {start0} "
                  f"({'интро учтено' if start0 > 1 else 'почти с нуля'})")


async def main() -> None:
    ap = argparse.ArgumentParser(
        description="Проверяет, отдаёт ли KIE таймкоды строк спетой песни.")
    ap.add_argument("task_id", help="taskId песни из кабинета KIE")
    ap.add_argument("--audio-id", default=None,
                    help="audioId конкретного трека (если задача дала 2)")
    args = ap.parse_args()

    key = _load_key()
    OUT.mkdir(parents=True, exist_ok=True)
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json"}

    body = {"taskId": args.task_id}
    if args.audio_id:
        body["audioId"] = args.audio_id

    print(f"→ задача {args.task_id}"
          + (f", трек {args.audio_id}" if args.audio_id else ""))

    async with httpx.AsyncClient(base_url=BASE, headers=headers,
                                 timeout=60) as c:
        # Сначала record-info: подтверждает, что задача существует и видна
        # ключом, и заодно показывает audioId для второго аргумента.
        try:
            rr = await c.get("/api/v1/generate/record-info",
                             params={"taskId": args.task_id})
            print(f"\n[record-info] HTTP {rr.status_code}")
            if rr.status_code == 200:
                d = (rr.json() or {}).get("data") or {}
                items = ((d.get("response") or {}).get("sunoData") or [])
                print(f"  статус задачи: {d.get('status')}, треков: {len(items)}")
                for it in items:
                    print(f"  audioId={it.get('id')} "
                          f"duration={it.get('duration')} "
                          f"title={str(it.get('title'))[:40]!r}")
                (OUT / "record_info.json").write_text(
                    json.dumps(rr.json(), ensure_ascii=False, indent=2),
                    encoding="utf-8")
            else:
                print(f"  {rr.text[:300]}")
        except Exception as e:  # noqa: BLE001 — проба: печатаем и идём дальше
            print(f"  ❌ {type(e).__name__}: {e}")

        found = False
        for method, path in CANDIDATES:
            try:
                if method == "POST":
                    r = await c.post(path, json=body)
                else:
                    r = await c.get(path, params=body)
            except Exception as e:  # noqa: BLE001
                print(f"\n[{method} {path}] ❌ {type(e).__name__}: {e}")
                continue

            print(f"\n[{method} {path}] HTTP {r.status_code}")
            if r.status_code != 200:
                # 404 — эндпоинта нет, 401/403 — нет доступа на тарифе.
                print(f"  {r.text[:300]}")
                continue

            try:
                payload = r.json()
            except ValueError:
                print(f"  ответ не JSON: {r.text[:200]}")
                continue

            code = payload.get("code") if isinstance(payload, dict) else None
            if code not in (200, None):
                print(f"  code={code} msg={payload.get('msg')!r}")
                continue

            found = True
            dest = OUT / f"timestamps_{path.rsplit('/', 1)[-1]}.json"
            dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                            encoding="utf-8")
            print(f"  ✅ сохранил {dest}")
            _summarize(payload)

    print("\n=== ИТОГ ===")
    if found:
        print("Таймкоды доступны — чиним субтитры по фактическому пению:")
        print("  интро учтётся само, каждая строка ляжет на своё время.")
    else:
        print("Таймкодов не получили. Возможные причины: эндпоинта нет на")
        print("тарифе, задача слишком старая, или имя пути иное — сверить")
        print("в кабинете KIE. Запасной план: искать начало вокала по")
        print("аудиодорожке и делить строки по ДЛИНЕ ПЕСНИ, а не по числу")
        print("сцен (лечит 2 дефекта из 3).")
    print(f"Сырые ответы: {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
