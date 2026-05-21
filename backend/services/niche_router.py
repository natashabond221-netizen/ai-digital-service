"""Детерминированный routing ОКВЭД + название компании -> внутренний пакет.

Вынесено из `backend.agents.pain_mapper.prompts` в Sprint 10
(см. docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md):
функция нужна не только промптам, и `prompts.py` уже распух.

Публичный API:
- `_classify(okved, name) -> NicheClassification` - pure, для тестов.
- `okved_to_package(okved, name=None, inn=None) -> str` - обертка с
  записью решения в БД. Возвращает имя пакета. Ошибки записи в БД
  не валят функцию (best-effort telemetry).
"""
from __future__ import annotations
