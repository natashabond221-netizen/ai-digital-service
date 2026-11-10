"""Цены на главной сайта студии — та же лестница, что в письмах, КП и на Авито."""
from __future__ import annotations

from pathlib import Path

INDEX = Path(__file__).resolve().parents[1] / "frontend/site/index.html"


def test_на_главной_нет_пакетов_кворка():
    html = INDEX.read_text(encoding="utf-8")
    for word in ("Эконом", "Стандарт 50", "Бизнес 80"):
        assert word not in html
