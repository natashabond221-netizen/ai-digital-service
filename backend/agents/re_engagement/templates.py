"""Шаблон follow-up'а для Re-engagement Agent.

Версионирование по аналогии с PAIN_MAPPER_VERSION. При изменении текста
ОБЯЗАТЕЛЬНО bump'нуть REENGAGEMENT_VERSION — это уйдёт в
enrichment.reengagement_log.version и template_version
outreach_attempts, чтобы при A/B-анализе сегментировать.
"""
from __future__ import annotations

REENGAGEMENT_VERSION = "v1"
