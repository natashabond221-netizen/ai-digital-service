"""
Scorer — чистая функция от features → ScoreResult с breakdown.

Принципы:
- features (dict[str, bool]) — сырые признаки лида, лежат в БД (JSONB)
- score = sum(weight для каждого True-признака)
- результат всегда содержит breakdown (применённые + пропущенные сигналы)
- compute_score не имеет побочных эффектов, его можно вызывать на лету
  при каждом запросе к Inbox-у — это микросекунды

Версионирование: каждый Lead в БД хранит `weights_version` —
версию конфига, по которой считался скор при сборе. Это позволяет
позже проводить A/B на новых весах без потери истории.
"""
from __future__ import annotations

from dataclasses import dataclass

from .scoring_config import (
    SIGNALS_V1,
    WEIGHTS_VERSION,
    Signal,
    max_possible_score,
    signals_for_version,
)


@dataclass(frozen=True)
class SignalContribution:
    """Вклад одного сигнала в итоговый скор."""
    signal: Signal
    applied: bool

    @property
    def contributed(self) -> int:
        return self.signal.weight if self.applied else 0

    def to_dict(self) -> dict:
        return {
            "key": self.signal.key,
            "label": self.signal.label_ru,
            "weight": self.signal.weight,
            "category": self.signal.category,
            "applied": self.applied,
            "contributed": self.contributed,
        }


@dataclass(frozen=True)
class ScoreResult:
    score: int
    weights_version: str
    contributions: tuple[SignalContribution, ...]

    @property
    def applied(self) -> list[SignalContribution]:
        return [c for c in self.contributions if c.applied]

    @property
    def missed(self) -> list[SignalContribution]:
        return [c for c in self.contributions if not c.applied]

    @property
    def max_possible(self) -> int:
        return sum(c.signal.weight for c in self.contributions)

    @property
    def missed_total(self) -> int:
        return sum(c.signal.weight for c in self.missed)

    def to_breakdown_dict(self) -> dict:
        """Сериализация для API `GET /leads/{inn}/score-breakdown`."""
        return {
            "score": self.score,
            "weights_version": self.weights_version,
            "max_possible": self.max_possible,
            "missed_total": self.missed_total,
            "applied": [c.to_dict() for c in self.applied],
            "missed": [c.to_dict() for c in self.missed],
            "by_category": self._by_category(),
        }

    def _by_category(self) -> dict[str, dict[str, int]]:
        """Сводка по категориям: actual / max — для калибровки."""
        result: dict[str, dict[str, int]] = {}
        for c in self.contributions:
            cat = c.signal.category
            bucket = result.setdefault(cat, {"actual": 0, "max": 0})
            bucket["max"] += c.signal.weight
            bucket["actual"] += c.contributed
        return result


def compute_score(
    features: dict[str, bool],
    signals: tuple[Signal, ...] | None = None,
    weights_version: str = WEIGHTS_VERSION,
) -> ScoreResult:
    """Вычислить score и полный breakdown.

    Сигнал считается «сработавшим», если его ключ присутствует в features
    и значение приводится к True. Отсутствующие ключи трактуются как False.

    Если `signals` не передан — выбирается по `weights_version` через
    `signals_for_version` (v1 → SIGNALS_V1, v2 → SIGNALS_V2). Это нужно,
    чтобы breakdown в Inbox для лидов разных эпох считался корректно.
    """
    if signals is None:
        signals = signals_for_version(weights_version)
    contributions = tuple(
        SignalContribution(signal=s, applied=bool(features.get(s.key)))
        for s in signals
    )
    score = sum(c.contributed for c in contributions)
    return ScoreResult(
        score=score,
        weights_version=weights_version,
        contributions=contributions,
    )


__all__ = [
    "SignalContribution",
    "ScoreResult",
    "compute_score",
    "max_possible_score",
]
