"""VLM-судья QA: извлекает кадры немой сцены и оценивает артефакты.

Кадры берутся со смещением к движению (переходы, не статика) — там виднее
морфинг/лишние конечности/фликер (идея DVAR). Один vision-вызов роутера →
строгий JSON. Любой сбой трактуется как ok (graceful, канон qa_brightness).
"""
from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

from loguru import logger

_JUDGE_SYSTEM = (
    "Ты — строгий QA-контролёр AI-видео. Оцени кадры одной сцены на артефакты: "
    "морфинг/деформация объектов, лишние или искажённые конечности и пальцы, "
    "фликер/мерцание между кадрами, «плывущий» нестабильный персонаж. "
    "Верни СТРОГО JSON без пояснений: "
    '{"score": <0-10>, "verdict": "ok"|"reject", "reasons": [<строки>]}. '
    "score 10 — идеально, 0 — грубые артефакты."
)


def extract_frames(video_path: str, n: int) -> list[str]:
    """Извлекает n кадров, смещённых к движению (начало/середина/конец−).

    Args:
        video_path: путь к mp4.
        n: сколько кадров.

    Returns:
        Список путей к PNG (пустой при сбое — graceful).
    """
    src = Path(video_path)
    if not src.exists():
        return []
    try:
        dur = _probe_duration(video_path)
    except Exception as e:  # noqa: BLE001
        logger.warning("qa extract_frames probe failed: {}", e)
        return []
    if dur <= 0:
        return []
    # смещённые к движению точки: 0.1s, равномерная середина, dur-0.2s
    if n <= 1:
        stamps = [dur / 2]
    else:
        head, tail = 0.1, max(0.1, dur - 0.2)
        step = (tail - head) / (n - 1)
        stamps = [head + step * i for i in range(n)]
    out: list[str] = []
    for i, ts in enumerate(stamps):
        dest = src.with_name(f"{src.stem}_qa{i}.png")
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", video_path,
                 "-frames:v", "1", str(dest)],
                check=True, capture_output=True,
            )
            if dest.exists():
                out.append(str(dest))
        except Exception as e:  # noqa: BLE001
            logger.warning("qa extract frame {} failed: {}", i, e)
    return out


def _probe_duration(path: str) -> float:
    """Длительность через ffprobe (сек)."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True,
    )
    return float(r.stdout.strip())


def frames_to_b64(paths: list[str]) -> list[str]:
    """PNG-файлы → base64-строки (без data-URI префикса)."""
    out: list[str] = []
    for p in paths:
        try:
            out.append(base64.b64encode(Path(p).read_bytes()).decode())
        except Exception as e:  # noqa: BLE001
            logger.warning("qa b64 {} failed: {}", p, e)
    return out


async def judge_scene(
    frames_b64: list[str], *, router, scene_desc: str, threshold: int,
) -> dict:
    """Оценивает кадры сцены. Graceful: любой сбой → ok.

    Args:
        frames_b64: base64-кадры.
        router: LLMRouter с acomplete(images=...).
        scene_desc: краткое описание сцены (контекст промпта).
        threshold: score ниже → reject (перекрывает verdict модели).

    Returns:
        {"score": int, "verdict": "ok"|"reject", "reasons": list[str]}.
    """
    graceful = {"score": threshold, "verdict": "ok",
                "reasons": ["qa: судья недоступен"]}
    if not frames_b64:
        return graceful
    try:
        raw = await router.acomplete(
            f"Сцена: {scene_desc}. Оцени кадры.",
            task_type="vision",
            system_prompt=_JUDGE_SYSTEM,
            images=frames_b64,
            response_format={"type": "json_object"},
            max_tokens=400,
        )
        data = json.loads(raw)
        score = int(data.get("score", threshold))
        reasons = list(data.get("reasons") or [])
        verdict = "reject" if score < threshold else data.get("verdict", "ok")
        if verdict not in ("ok", "reject"):
            verdict = "ok"
        return {"score": score, "verdict": verdict, "reasons": reasons}
    except Exception as e:  # noqa: BLE001 — graceful QA
        logger.warning("qa judge_scene failed: {}", e)
        return graceful
