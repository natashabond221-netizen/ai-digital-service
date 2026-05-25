"""Парсинг batch'а UniSender Go events. Чистая функция, без БД."""
from __future__ import annotations

from backend.api.webhooks import _parse_unisender_batch


def test_parse_unisender_batch_one_opened() -> None:
    payload = {
        "events_by_user": [{
            "user_id": 12345,
            "events": [{
                "event_id": "uns_evt_001",
                "event_name": "opened",
                "event_data": {
                    "metadata": {"inn": "5904370029"},
                    "job_id": "job_xyz",
                    "email": "prm@asoik.com",
                    "delivery_info": {
                        "delivery_subevent_timestamp": 1717012345,
                        "user_agent": "Mozilla/5.0",
                    },
                },
            }],
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert len(parsed) == 1
    ev = parsed[0]
    assert ev["event_id"] == "uns_evt_001"
    assert ev["inn"] == "5904370029"
    assert ev["event_type"] == "opened"
    assert ev["provider_message_id"] == "job_xyz"
    assert ev["event_at"].tzinfo is not None  # TZ-aware


def test_parse_unisender_batch_orphan_no_inn() -> None:
    """Событие без metadata.inn — пропускаем, не падаем."""
    payload = {
        "events_by_user": [{
            "events": [{
                "event_id": "uns_evt_orphan",
                "event_name": "opened",
                "event_data": {"job_id": "job_xyz"},  # нет metadata.inn
            }]
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert parsed == []


def test_parse_unisender_batch_unknown_event_type_skipped() -> None:
    """Незнакомый event_name — пропускаем, не падаем (CHECK в БД защитит)."""
    payload = {
        "events_by_user": [{
            "events": [{
                "event_id": "uns_evt_weird",
                "event_name": "some_future_unisender_event",
                "event_data": {"metadata": {"inn": "5904370029"}, "job_id": "j"},
            }]
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert parsed == []


def test_parse_unisender_batch_multiple_events() -> None:
    payload = {
        "events_by_user": [{
            "events": [
                {
                    "event_id": "e1",
                    "event_name": "delivered",
                    "event_data": {
                        "metadata": {"inn": "1111111111"},
                        "delivery_info": {"delivery_subevent_timestamp": 1717012300},
                    },
                },
                {
                    "event_id": "e2",
                    "event_name": "opened",
                    "event_data": {
                        "metadata": {"inn": "1111111111"},
                        "delivery_info": {"delivery_subevent_timestamp": 1717012400},
                    },
                },
                {
                    "event_id": "e3",
                    "event_name": "hard_bounced",
                    "event_data": {
                        "metadata": {"inn": "2222222222"},
                        "delivery_info": {"delivery_subevent_timestamp": 1717012500},
                    },
                },
            ]
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert [e["event_id"] for e in parsed] == ["e1", "e2", "e3"]
    assert [e["event_type"] for e in parsed] == ["delivered", "opened", "hard_bounced"]


def test_parse_unisender_batch_empty_payload() -> None:
    assert _parse_unisender_batch({}) == []
    assert _parse_unisender_batch({"events_by_user": []}) == []
    assert _parse_unisender_batch({"events_by_user": [{"events": []}]}) == []


def test_verify_unisender_signature_match() -> None:
    import hashlib
    import hmac as _hmac
    from backend.api.webhooks import _verify_unisender_signature

    body = b'{"events_by_user":[]}'
    secret = "test_secret_abc"
    sig = _hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert _verify_unisender_signature(body, sig, secret) is True


def test_verify_unisender_signature_mismatch() -> None:
    from backend.api.webhooks import _verify_unisender_signature
    assert _verify_unisender_signature(b"body", "wrong_sig", "secret") is False


def test_verify_unisender_signature_empty_header() -> None:
    from backend.api.webhooks import _verify_unisender_signature
    assert _verify_unisender_signature(b"body", None, "secret") is False
    assert _verify_unisender_signature(b"body", "", "secret") is False


def test_verify_unisender_signature_no_secret() -> None:
    """Без секрета — всегда False (запрещаем работу webhook'а без HMAC-секрета)."""
    from backend.api.webhooks import _verify_unisender_signature
    assert _verify_unisender_signature(b"body", "anysig", None) is False
    assert _verify_unisender_signature(b"body", "anysig", "") is False
