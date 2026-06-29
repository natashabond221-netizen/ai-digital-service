"""Ручной запуск агента-контентщика: генерит один черновик в content_drafts.

Запуск (KIE_API_KEY должен быть в окружении — Docker или export):
    python scripts/generate_content.py                 # auto-ротация
    python scripts/generate_content.py --rubric niche_pain --niche seller
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

from backend.agents.content.graph import run


def _main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rubric")
    ap.add_argument("--niche")
    args = ap.parse_args()
    if not os.environ.get("KIE_API_KEY"):
        print("KIE_API_KEY не задан в окружении — генерация медиа упадёт (graceful).")
    trigger = "manual" if args.rubric and args.niche else "auto"
    out = asyncio.run(run(
        trigger=trigger, forced_rubric=args.rubric, forced_niche=args.niche))
    print(f"draft_id={out['draft_id']} rubric={out['rubric']} niche={out['niche']}")
    print(f"text:\n{out['post_text']}")
    print(f"image={out['image_path']} video={out['video_path']} ({out['video_status']})")
    if out["errors"]:
        print(f"errors: {out['errors']}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
