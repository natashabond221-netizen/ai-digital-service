"""Тесты check_domain_health() — страховка от бана домена.

Покрытие:
- Чистая статистика (1 sent, 0 bounce) → ok=True
- Грязная статистика (3 bounce за 30д) → ok=False + reason
- Граничный случай (2 bounce, порог >=3) → ok=True
- Пустая БД → ok=True (нет данных = «нет повода блокировать»)
- Только permanent_failure без sent → ok=False (домен явно протух)
- run_pending уважает блокировку: при ok=False не идёт в БД за PITCHED

Тесты НЕ ходят в реальную БД — мокаем SessionLocal в backend.agents.outreach.runner.
Это юнит-тесты на логику порогов и интеграцию с run_pending.
"""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from backend.agents.outreach import runner
from backend.agents.outreach.runner import (
    DOMAIN_HEALTH_MAX_BOUNCES,
    DOMAIN_HEALTH_MAX_SPAM,
    DOMAIN_HEALTH_WINDOW_DAYS,
    DomainHealth,
    check_domain_health,
    run_pending,
)


def _mock_session(
    attempt_rows: list[tuple[str, int]],
    event_rows: list[tuple[str, int]] | None = None,
) -> MagicMock:
    """Фабрика mock-сессии для check_domain_health.

    check_domain_health делает ДВА execute(...) подряд:
      1) GROUP BY status на outreach_attempts → attempt_rows
      2) GROUP BY event_type на email_events → event_rows

    Поэтому возвращаем разные `.all()` через side_effect — первый вызов
    отдаёт attempt_rows, второй event_rows.
    """
    if event_rows is None:
        event_rows = []

    mock_session = MagicMock()
    # Каждый execute(...) возвращает свой Result-mock с правильным .all().
    attempt_result = MagicMock()
    attempt_result.all.return_value = attempt_rows
    event_result = MagicMock()
    event_result.all.return_value = event_rows

    mock_session.__enter__.return_value.execute.side_effect = [
        attempt_result,
        event_result,
    ]
    return mock_session


def _mock_session_with_rows(rows: list[tuple[str, int]]) -> MagicMock:
    """Совместимость со старыми тестами: только attempt_rows, email_events=пусто."""
    return _mock_session(attempt_rows=rows)


def test_clean_statistics_returns_ok():
    """1 успешная отправка, 0 ошибок — батч можно запускать."""
    with patch.object(runner, "SessionLocal", return_value=_mock_session_with_rows([("sent", 1)])):
        health = check_domain_health()
    assert health.ok is True
    assert health.reason is None
    assert health.sent == 1
    assert health.bounces == 0
    assert health.spam_complaints == 0
    assert health.window_days == DOMAIN_HEALTH_WINDOW_DAYS


def test_three_bounces_blocks_sending():
    """Достижение порога bounce — блок батча с пояснением в reason."""
    rows = [("sent", 50), ("permanent_failure", DOMAIN_HEALTH_MAX_BOUNCES)]
    with patch.object(runner, "SessionLocal", return_value=_mock_session_with_rows(rows)):
        health = check_domain_health()
    assert health.ok is False
    assert health.bounces == DOMAIN_HEALTH_MAX_BOUNCES
    assert health.reason is not None
    assert f"bounces={DOMAIN_HEALTH_MAX_BOUNCES}" in health.reason


def test_borderline_two_bounces_still_ok():
    """Порог >= 3 (не >2). При двух bounce продолжаем работать —
    защищает от случайного 1 опечатанного адреса при малых объёмах."""
    rows = [("sent", 30), ("permanent_failure", DOMAIN_HEALTH_MAX_BOUNCES - 1)]
    with patch.object(runner, "SessionLocal", return_value=_mock_session_with_rows(rows)):
        health = check_domain_health()
    assert health.ok is True
    assert health.bounces == DOMAIN_HEALTH_MAX_BOUNCES - 1


def test_empty_database_returns_ok():
    """Свежий деплой / пустая выборка — не блокировать."""
    with patch.object(runner, "SessionLocal", return_value=_mock_session_with_rows([])):
        health = check_domain_health()
    assert health.ok is True
    assert health.sent == 0
    assert health.bounces == 0


def test_only_failures_blocks_sending():
    """Странная ситуация: ни одного sent, только permanent_failure.
    Домен явно недееспособен (DNS слетел, тариф понижен) — блок."""
    rows = [("permanent_failure", 5)]
    with patch.object(runner, "SessionLocal", return_value=_mock_session_with_rows(rows)):
        health = check_domain_health()
    assert health.ok is False
    assert health.sent == 0
    assert health.bounces == 5


def test_spam_threshold_constant_is_one():
    """Защита от случайного снижения порога: 1 жалоба = блок."""
    assert DOMAIN_HEALTH_MAX_SPAM == 1


def test_single_spam_complaint_blocks_sending():
    """Один spam_complaint из email_events — мгновенный блок.
    Жалоба на спам с любого почтового сервера — это сигнал ESP'у
    «отправитель токсичен», нельзя продолжать."""
    with patch.object(
        runner, "SessionLocal",
        return_value=_mock_session(
            attempt_rows=[("sent", 100)],
            event_rows=[("spam_complaint", 1)],
        ),
    ):
        health = check_domain_health()
    assert health.ok is False
    assert health.spam_complaints == 1
    assert "spam_complaints=1" in health.reason


def test_email_events_bounces_summed_with_attempts():
    """bounces из email_events складываются с permanent_failure
    из outreach_attempts. Если суммарно >=3 — блок."""
    with patch.object(
        runner, "SessionLocal",
        return_value=_mock_session(
            attempt_rows=[("sent", 50), ("permanent_failure", 1)],
            event_rows=[("bounced", 1), ("hard_bounced", 1)],
        ),
    ):
        health = check_domain_health()
    assert health.bounces == 3
    assert health.ok is False


def test_unsubscribed_event_does_not_count_as_bounce():
    """unsubscribed — не «грязно», это нормальный отказ. Не блокирует."""
    with patch.object(
        runner, "SessionLocal",
        return_value=_mock_session(
            attempt_rows=[("sent", 50)],
            event_rows=[("unsubscribed", 10), ("opened", 30)],
        ),
    ):
        health = check_domain_health()
    assert health.ok is True
    assert health.bounces == 0
    assert health.spam_complaints == 0


def test_soft_bounce_counts_as_bounce():
    """soft_bounced (временная ошибка — full mailbox и т.п.) тоже
    считается. Три soft подряд = тот же сигнал «адрес битый»."""
    with patch.object(
        runner, "SessionLocal",
        return_value=_mock_session(
            attempt_rows=[("sent", 50)],
            event_rows=[("soft_bounced", 3)],
        ),
    ):
        health = check_domain_health()
    assert health.ok is False
    assert health.bounces == 3


def test_run_pending_blocks_when_health_bad():
    """run_pending не должен идти в БД за PITCHED-лидами,
    если домен «грязный». Возвращает пустой OutreachStats."""
    bad = DomainHealth(
        ok=False,
        reason=f"bounces={DOMAIN_HEALTH_MAX_BOUNCES} >= {DOMAIN_HEALTH_MAX_BOUNCES} за 30д",
        sent=50,
        bounces=DOMAIN_HEALTH_MAX_BOUNCES,
        spam_complaints=0,
        window_days=DOMAIN_HEALTH_WINDOW_DAYS,
    )
    with patch.object(runner, "check_domain_health", return_value=bad):
        # SessionLocal не должен быть тронут — если тронут, тест упадёт
        # на MagicMock, который не умеет в реальные запросы.
        with patch.object(runner, "SessionLocal") as mock_session_local:
            stats = asyncio.run(run_pending(limit=10))
            mock_session_local.assert_not_called()
    assert stats.processed == 0
    assert stats.sent == 0


def test_run_pending_proceeds_when_health_ok():
    """Контр-проверка: при ok=True батч идёт дальше, до селекта PITCHED.
    Не запускаем реальную отправку — мокаем select на пустой результат."""
    good = DomainHealth(
        ok=True, reason=None,
        sent=1, bounces=0, spam_complaints=0,
        window_days=DOMAIN_HEALTH_WINDOW_DAYS,
    )

    mock_session = MagicMock()
    # session.execute(...).scalars().all() → пустой список → ранний выход «нет PITCHED»
    mock_session.__enter__.return_value.execute.return_value.scalars.return_value.all.return_value = []

    with patch.object(runner, "check_domain_health", return_value=good):
        with patch.object(runner, "SessionLocal", return_value=mock_session) as mock_sl:
            stats = asyncio.run(run_pending(limit=10))
            mock_sl.assert_called()  # SessionLocal был использован — селект PITCHED состоялся
    assert stats.processed == 0  # PITCHED'ов не нашли — это нормально
